"""
sizing_engine.py
================
Sizing engine for a distributed, multisite Splunk infrastructure.

PURE code (no UI/Streamlit dependency): takes a `SizingInput` object and
returns a `SizingResult` object. Testable and reusable (FastAPI, CLI...).

------------------------------------------------------------------------------
CALCULATION MODEL & FORMULAS (documented for transparency)
------------------------------------------------------------------------------

Notation:
    V_raw   = daily volume of pre-indexed data (GB/day)
    c_raw   = rawdata compression ratio (~0.15, OFFICIAL)
    c_tsidx = tsidx compression ratio   (~0.35, OFFICIAL)
    RF      = total Replication Factor (number of rawdata copies in the cluster)
    SF      = total Search Factor      (number of searchable copies -> tsidx)
    R       = retention (days)
    U       = target disk utilisation (~0.80)
    N       = number of indexers (whole cluster)

1) Footprint of ONE copy, per day:
       rawdata_1copy  = V_raw * c_raw
       tsidx_1copy    = V_raw * c_tsidx
   (sum ~= 50% of V_raw: the official compression estimate)

2) CLUSTER footprint per day, including replication:
   rawdata is replicated RF times; tsidx files exist on searchable
   copies, so SF times:
       rawdata_cluster_day = V_raw * c_raw   * RF
       tsidx_cluster_day   = V_raw * c_tsidx * SF
       total_cluster_day   = rawdata_cluster_day + tsidx_cluster_day

3) Over the retention period:
       total_cluster = total_cluster_day * R
   (retention can differ per tier: hot/warm and cold are computed
    separately and then added — see tiering below.)

4) Data Model Acceleration (HPAS) — data model tsidx overhead, separate
   from bucket tsidx:
       dm_cluster = V_raw * f_dm * n_dm * R_dm * SF
   where f_dm is an ESTIMATED FACTOR (FIELD, to calibrate), n_dm the
   number of accelerated DMs, R_dm the acceleration retention. It is
   multiplied by SF because summaries live with the searchable copies.

5) RAW capacity required (with headroom):
       raw_cluster = (total_cluster + dm_cluster) / U
       raw_per_indexer = raw_cluster / N

------------------------------------------------------------------------------
MULTISITE: origin / total logic
------------------------------------------------------------------------------
In multisite clusters, RF and SF are expressed as "origin:x, total:y":
    - origin = number of copies on the site where the data ORIGINATES
    - total  = TOTAL number of copies in the cluster (all sites)
Splunk constraints:
    - total >= origin
    - SF.total <= RF.total  and  SF.origin <= RF.origin
    - satisfying origin:k requires at least k peers on the origin site

For STORAGE, what matters is the TOTAL number of copies in the cluster,
so RF.total and SF.total drive the overall footprint. The origin setting
mainly drives placement / fault-tolerance WARNINGS (enough peers per site
to rebuild origin copies).

Per-site distribution assumes indexers are evenly spread across sites
(explicit assumption; a real imbalance must be handled manually).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Dict
import math

from references import (
    COMPRESSION_RAWDATA,
    COMPRESSION_TSIDX,
    TARGET_DISK_UTILISATION,
    VOLUME_PER_INDEXER_MIN,
    VOLUME_PER_INDEXER_MAX,
    VOLUME_PER_INDEXER_ES,
    IOPS_MIN,
    IOPS_RECOMMENDED_HOTWARM,
    CPU_CORES_PER_150GB_INDEXING,
    CPU_CORES_PER_CONCURRENT_SEARCH,
    SHC_MIN_MEMBERS,
    DM_ACCEL_FACTOR,
    INDEXER_BASE,
    INDEXER_ES,
    INDEXER_MID,
    INDEXER_HIGH,
    SEARCH_HEAD,
    CLUSTER_MANAGER,
    DEPLOYER,
    DEPLOYMENT_SERVER,
    MONITORING_CONSOLE,
    RoleSpec,
)


# ===========================================================================
# Factors / replication
# ===========================================================================
@dataclass
class Factor:
    """Replication or Search Factor, single-site or multisite.

    Single-site: only `total` is used (origin left as None).
    Multisite: both `origin` and `total` are set.
    """
    total: int
    origin: Optional[int] = None  # None => single-site

    def is_multisite(self) -> bool:
        return self.origin is not None

    def __str__(self) -> str:
        if self.is_multisite():
            return f"origin:{self.origin}, total:{self.total}"
        return str(self.total)


# ===========================================================================
# Inputs
# ===========================================================================
@dataclass
class SizingInput:
    """All sizing input parameters.

    Volumes are expressed in GB/day internally. The UI can convert
    TB <-> GB before calling the engine.
    """
    # --- Volume & retention ---
    daily_volume_gb: float                 # GB/day (license volume)
    retention_days: int                    # overall retention (days)
    # Tiering: hot/warm retention (SSD); the rest goes to cold.
    hotwarm_retention_days: int = 30       # hot/warm retention (default 30 d)

    # --- Replication / Search factors ---
    rf: Factor = field(default_factory=lambda: Factor(total=3))
    sf: Factor = field(default_factory=lambda: Factor(total=2))

    # --- Topology ---
    num_sites: int = 1
    num_indexers: int = 4                  # whole cluster
    num_search_heads: int = 3

    # --- Compression (overridable) ---
    compression_rawdata: float = COMPRESSION_RAWDATA.value
    compression_tsidx: float = COMPRESSION_TSIDX.value

    # --- Headroom ---
    target_disk_utilisation: float = TARGET_DISK_UTILISATION.value

    # --- Data model acceleration ---
    num_accelerated_dm: int = 0
    dm_accel_retention_days: int = 7       # typical summary range
    dm_accel_factor: float = DM_ACCEL_FACTOR.value

    # --- Search load ---
    concurrent_searches: int = 8           # estimated concurrent searches

    # --- Options ---
    use_es: bool = True                    # ES premium app -> ES thresholds
    smartstore_cold: bool = False          # cold on SmartStore (S3)?


# ===========================================================================
# Outputs — sub-structures
# ===========================================================================
@dataclass
class StoragePerDay:
    rawdata_one_copy_gb: float
    tsidx_one_copy_gb: float
    rawdata_cluster_gb: float
    tsidx_cluster_gb: float
    total_cluster_gb: float


@dataclass
class StorageResult:
    per_day: StoragePerDay
    # Footprint over retention (data only, no headroom)
    rawdata_cluster_gb: float
    tsidx_cluster_gb: float
    dm_accel_cluster_gb: float
    data_total_cluster_gb: float           # raw+tsidx+dm, no headroom
    # With headroom (raw capacity to provision)
    raw_capacity_cluster_gb: float
    raw_capacity_per_indexer_gb: float
    # Tiering
    hotwarm_cluster_gb: float
    cold_cluster_gb: float
    hotwarm_per_indexer_gb: float
    cold_per_indexer_gb: float


@dataclass
class TierRecommendation:
    name: str
    retention_days: int
    cluster_gb: float
    per_indexer_gb: float
    media: str
    iops_min: float
    iops_reco: float
    note: str


@dataclass
class CpuRamRecommendation:
    role: str
    count: int
    vcpu_each: int
    ram_gb_each: int
    source: str
    note: str
    disk_note: str = ""


@dataclass
class Warning:
    level: str          # "ERROR", "WARNING", "INFO"
    message: str


@dataclass
class SizingResult:
    inp: SizingInput
    storage: StorageResult
    tiers: List[TierRecommendation]
    hardware: List[CpuRamRecommendation]
    warnings: List[Warning]
    architecture_notes: List[str]
    assumptions: Dict[str, str]            # displayable formulas / assumptions


# ===========================================================================
# Helpers
# ===========================================================================
def _gb_to_tb(gb: float) -> float:
    return gb / 1024.0


def _indexers_per_site(num_indexers: int, num_sites: int) -> int:
    """Even distribution (assumption). Rounded down for the worst case."""
    if num_sites <= 0:
        return num_indexers
    return num_indexers // num_sites


# ===========================================================================
# Input validation -> warnings (no exception raised, except for absurd
# values that would make any calculation impossible).
# ===========================================================================
def _validate(inp: SizingInput) -> List[Warning]:
    w: List[Warning] = []

    # Blocking zero / negative values
    if inp.daily_volume_gb <= 0:
        w.append(Warning("ERROR", "Daily volume must be > 0 GB/day."))
    if inp.retention_days <= 0:
        w.append(Warning("ERROR", "Retention must be > 0 days."))
    if inp.num_indexers <= 0:
        w.append(Warning("ERROR", "Number of indexers must be >= 1."))
    if inp.num_sites <= 0:
        w.append(Warning("ERROR", "Number of sites must be >= 1."))

    # SF > RF: impossible (you cannot make more copies searchable than
    # exist).
    if inp.sf.total > inp.rf.total:
        w.append(Warning(
            "ERROR",
            f"SF.total ({inp.sf.total}) > RF.total ({inp.rf.total}): "
            "impossible. The Search Factor cannot exceed the Replication "
            "Factor (you cannot make more copies searchable than exist).",
        ))

    # Multisite origin/total consistency
    for name, fac in (("RF", inp.rf), ("SF", inp.sf)):
        if fac.is_multisite():
            if fac.origin is not None and fac.origin > fac.total:
                w.append(Warning(
                    "ERROR",
                    f"{name} origin ({fac.origin}) > total ({fac.total}): "
                    "inconsistent. origin must be <= total.",
                ))
    if inp.rf.is_multisite() and inp.sf.is_multisite():
        if inp.sf.origin is not None and inp.rf.origin is not None:
            if inp.sf.origin > inp.rf.origin:
                w.append(Warning(
                    "ERROR",
                    f"SF.origin ({inp.sf.origin}) > RF.origin "
                    f"({inp.rf.origin}): impossible.",
                ))

    # Multisite declared but single-site factors (or the reverse)
    if inp.num_sites >= 2 and not (inp.rf.is_multisite() or inp.sf.is_multisite()):
        w.append(Warning(
            "WARNING",
            f"{inp.num_sites} sites declared but RF/SF are single-site. "
            "In multisite clusters, use the origin:x,total:y notation to "
            "guarantee per-site copy placement.",
        ))
    if inp.num_sites == 1 and (inp.rf.is_multisite() or inp.sf.is_multisite()):
        w.append(Warning(
            "WARNING",
            "Multisite factors (origin:...) declared with a single site. "
            "The origin attribute only makes sense with 2+ sites.",
        ))

    # Enough peers per site to satisfy origin
    if inp.num_sites >= 2 and inp.rf.is_multisite() and inp.rf.origin:
        per_site = _indexers_per_site(inp.num_indexers, inp.num_sites)
        if per_site < inp.rf.origin:
            w.append(Warning(
                "WARNING",
                f"~{per_site} indexer(s)/site < RF.origin "
                f"({inp.rf.origin}). Not enough peers per site to "
                "satisfy origin copies: add indexers per site.",
            ))
        # Fault tolerance: to survive the loss of one peer while keeping
        # origin satisfied, you need origin+1 peers per site.
        if per_site < inp.rf.origin + 1:
            w.append(Warning(
                "INFO",
                f"To tolerate a peer failure while keeping origin:"
                f"{inp.rf.origin} satisfied, plan at least "
                f"{inp.rf.origin + 1} indexers per site (N+1).",
            ))

    # SHC quorum
    if inp.num_search_heads < SHC_MIN_MEMBERS.value and inp.num_search_heads > 1:
        w.append(Warning(
            "WARNING",
            f"{inp.num_search_heads} search heads: a Search Head Cluster "
            f"requires at least {SHC_MIN_MEMBERS.value} members for "
            "quorum / captain election.",
        ))
    if inp.num_search_heads >= SHC_MIN_MEMBERS.value and inp.num_search_heads % 2 == 0:
        w.append(Warning(
            "INFO",
            f"{inp.num_search_heads} SHC members (even): an ODD number "
            "is recommended to avoid tied votes (split-brain).",
        ))

    # Compression outside a reasonable range
    if not (0 < inp.compression_rawdata < 1):
        w.append(Warning("WARNING", "Rawdata compression outside ]0,1[: check it."))
    if not (0 < inp.compression_tsidx < 1):
        w.append(Warning("WARNING", "tsidx compression outside ]0,1[: check it."))

    # Disk utilisation
    if not (0 < inp.target_disk_utilisation <= 1):
        w.append(Warning("WARNING", "Target disk utilisation outside ]0,1]."))
    elif inp.target_disk_utilisation > 0.90:
        w.append(Warning(
            "INFO",
            f"Target utilisation {inp.target_disk_utilisation:.0%} is high: "
            "leave more headroom (~80%) for search working space.",
        ))

    # Consistent hot/warm retention
    if inp.hotwarm_retention_days > inp.retention_days:
        w.append(Warning(
            "WARNING",
            "Hot/warm retention > total retention: capped at the total "
            "retention (no cold tier in this case).",
        ))

    return w


# ===========================================================================
# Storage calculation
# ===========================================================================
def _compute_storage(inp: SizingInput) -> StorageResult:
    V = inp.daily_volume_gb
    c_raw = inp.compression_rawdata
    c_tsidx = inp.compression_tsidx
    RF = inp.rf.total
    SF = inp.sf.total
    U = inp.target_disk_utilisation if inp.target_disk_utilisation > 0 else 0.80
    N = max(inp.num_indexers, 1)

    # 1) One copy / day
    raw_1 = V * c_raw
    tsidx_1 = V * c_tsidx

    # 2) Cluster / day (replication)
    raw_cluster_day = raw_1 * RF
    tsidx_cluster_day = tsidx_1 * SF
    total_cluster_day = raw_cluster_day + tsidx_cluster_day

    per_day = StoragePerDay(
        rawdata_one_copy_gb=raw_1,
        tsidx_one_copy_gb=tsidx_1,
        rawdata_cluster_gb=raw_cluster_day,
        tsidx_cluster_gb=tsidx_cluster_day,
        total_cluster_gb=total_cluster_day,
    )

    # 3) Over retention
    R = inp.retention_days
    rawdata_cluster = raw_cluster_day * R
    tsidx_cluster = tsidx_cluster_day * R

    # 4) Data model acceleration (HPAS)
    dm_cluster = 0.0
    if inp.num_accelerated_dm > 0:
        dm_cluster = (
            V * inp.dm_accel_factor
            * inp.num_accelerated_dm
            * inp.dm_accel_retention_days
            * SF
        )

    data_total = rawdata_cluster + tsidx_cluster + dm_cluster

    # 5) Raw capacity (headroom)
    raw_capacity_cluster = data_total / U
    raw_capacity_per_indexer = raw_capacity_cluster / N

    # --- Hot/warm vs cold tiering ---
    hw_ret = min(inp.hotwarm_retention_days, R)
    cold_ret = max(R - hw_ret, 0)
    # Share of retention spent in hot/warm
    hw_frac = hw_ret / R if R > 0 else 0.0
    cold_frac = cold_ret / R if R > 0 else 0.0
    # DM acceleration overhead lives in hot/warm (recent acceleration).
    hotwarm_cluster = (rawdata_cluster + tsidx_cluster) * hw_frac + dm_cluster
    cold_cluster = (rawdata_cluster + tsidx_cluster) * cold_frac
    # With headroom, per indexer
    hotwarm_per_indexer = (hotwarm_cluster / U) / N
    cold_per_indexer = (cold_cluster / U) / N

    return StorageResult(
        per_day=per_day,
        rawdata_cluster_gb=rawdata_cluster,
        tsidx_cluster_gb=tsidx_cluster,
        dm_accel_cluster_gb=dm_cluster,
        data_total_cluster_gb=data_total,
        raw_capacity_cluster_gb=raw_capacity_cluster,
        raw_capacity_per_indexer_gb=raw_capacity_per_indexer,
        hotwarm_cluster_gb=hotwarm_cluster,
        cold_cluster_gb=cold_cluster,
        hotwarm_per_indexer_gb=hotwarm_per_indexer,
        cold_per_indexer_gb=cold_per_indexer,
    )


# ===========================================================================
# Tier recommendations
# ===========================================================================
def _compute_tiers(inp: SizingInput, st: StorageResult) -> List[TierRecommendation]:
    tiers: List[TierRecommendation] = []
    hw_ret = min(inp.hotwarm_retention_days, inp.retention_days)
    cold_ret = max(inp.retention_days - hw_ret, 0)

    tiers.append(TierRecommendation(
        name="Hot / Warm",
        retention_days=hw_ret,
        cluster_gb=st.hotwarm_cluster_gb,
        per_indexer_gb=st.hotwarm_per_indexer_gb,
        media="SSD / NVMe",
        iops_min=IOPS_MIN.value,
        iops_reco=IOPS_RECOMMENDED_HOTWARM.value,
        note="Intensive searches on recent data. Index volume separate from "
             "the OS. Includes the tsidx overhead of accelerated data models.",
    ))

    if cold_ret > 0:
        if inp.smartstore_cold:
            tiers.append(TierRecommendation(
                name="Cold (SmartStore)",
                retention_days=cold_ret,
                cluster_gb=st.cold_cluster_gb,
                per_indexer_gb=st.cold_per_indexer_gb,
                media="S3 object store (+ local cache)",
                iops_min=IOPS_MIN.value,
                iops_reco=IOPS_MIN.value,
                note="SmartStore: data offloaded to object storage, local "
                     "cache for recently used buckets. Size the cache rather "
                     "than the full cold capacity. Decouples storage and "
                     "compute.",
            ))
        else:
            tiers.append(TierRecommendation(
                name="Cold (local/SAN)",
                retention_days=cold_ret,
                cluster_gb=st.cold_cluster_gb,
                per_indexer_gb=st.cold_per_indexer_gb,
                media="HDD / SAN / NAS",
                iops_min=IOPS_MIN.value,
                iops_reco=IOPS_MIN.value,
                note="Older, rarely searched data. HDD is acceptable. "
                     "Searches on network volumes are slower.",
            ))

    return tiers


# ===========================================================================
# CPU / RAM recommendations
# ===========================================================================
def _pick_indexer_profile(inp: SizingInput) -> RoleSpec:
    """Pick the indexer profile from volume per indexer and ES usage."""
    vol_per_idx = inp.daily_volume_gb / max(inp.num_indexers, 1)
    if inp.use_es:
        base = INDEXER_ES
    else:
        base = INDEXER_BASE
    # If the load per indexer is high, move up a tier.
    if vol_per_idx > 200:
        return INDEXER_HIGH
    if vol_per_idx > 100:
        return INDEXER_MID
    return base


def _compute_hardware(inp: SizingInput) -> List[CpuRamRecommendation]:
    recs: List[CpuRamRecommendation] = []

    # --- Indexers ---
    idx = _pick_indexer_profile(inp)
    recs.append(CpuRamRecommendation(
        role=idx.role, count=inp.num_indexers,
        vcpu_each=idx.vcpu, ram_gb_each=idx.ram_gb,
        source=idx.source, note=idx.note, disk_note=idx.disk_note,
    ))

    # --- Search heads ---
    # Base SH: 32 vCPU. Check headroom against search concurrency
    # (1 core per active search). If concurrency exceeds SHC capacity,
    # flag it in the note (the SHC spreads load across members).
    sh = SEARCH_HEAD
    per_sh_capacity = sh.vcpu  # ~1 search per vCPU
    total_capacity = per_sh_capacity * inp.num_search_heads
    sh_note = sh.note
    if inp.concurrent_searches > total_capacity:
        sh_note += (
            f" | Estimated load of {inp.concurrent_searches} concurrent "
            f"searches > SHC capacity (~{total_capacity} cores across "
            f"{inp.num_search_heads} SHs): add members or cores."
        )
    recs.append(CpuRamRecommendation(
        role=sh.role, count=inp.num_search_heads,
        vcpu_each=sh.vcpu, ram_gb_each=sh.ram_gb,
        source=sh.source, note=sh_note, disk_note=sh.disk_note,
    ))

    # --- Management components ---
    cm = CLUSTER_MANAGER
    # CM: increase RAM with cluster size (bucket count ~ volume).
    cm_ram = cm.ram_gb
    if inp.num_indexers > 10 or inp.daily_volume_gb > 1024:
        cm_ram = max(cm_ram, 32)
    recs.append(CpuRamRecommendation(
        role=cm.role, count=1,
        vcpu_each=cm.vcpu, ram_gb_each=cm_ram,
        source=cm.source,
        note=cm.note + (
            " | The CM manages the whole cluster (a single CM, even in "
            "multisite). Plan a standby CM for high availability."
        ),
        disk_note=cm.disk_note,
    ))

    if inp.num_search_heads >= SHC_MIN_MEMBERS.value:
        dp = DEPLOYER
        recs.append(CpuRamRecommendation(
            role=dp.role, count=1, vcpu_each=dp.vcpu, ram_gb_each=dp.ram_gb,
            source=dp.source, note=dp.note,
        ))

    mc = MONITORING_CONSOLE
    recs.append(CpuRamRecommendation(
        role=mc.role, count=1, vcpu_each=mc.vcpu, ram_gb_each=mc.ram_gb,
        source=mc.source, note=mc.note,
    ))

    ds = DEPLOYMENT_SERVER
    recs.append(CpuRamRecommendation(
        role=ds.role, count=1, vcpu_each=ds.vcpu, ram_gb_each=ds.ram_gb,
        source=ds.source, note=ds.note,
    ))

    return recs


# ===========================================================================
# Text architecture notes
# ===========================================================================
def _architecture_notes(inp: SizingInput, st: StorageResult) -> List[str]:
    notes: List[str] = []
    vol_per_idx = inp.daily_volume_gb / max(inp.num_indexers, 1)

    # Volume per indexer vs rule of thumb
    threshold = VOLUME_PER_INDEXER_ES.value if inp.use_es else VOLUME_PER_INDEXER_MAX.value
    if vol_per_idx > threshold:
        notes.append(
            f"Volume per indexer ~{vol_per_idx:.0f} GB/day, above the "
            f"indicative threshold ({threshold:.0f} GB/day"
            f"{' with ES' if inp.use_es else ''}, FIELD). "
            "Search performance is likely to suffer: consider adding "
            "indexers."
        )
    else:
        notes.append(
            f"Volume per indexer ~{vol_per_idx:.0f} GB/day, within the "
            f"indicative range ({VOLUME_PER_INDEXER_MIN.value:.0f}"
            f"-{threshold:.0f} GB/day, FIELD)."
        )

    # Multisite fault tolerance
    if inp.num_sites >= 2:
        per_site = _indexers_per_site(inp.num_indexers, inp.num_sites)
        origin = inp.rf.origin if inp.rf.is_multisite() else None
        if origin:
            notes.append(
                f"Multisite with {inp.num_sites} sites, ~{per_site} indexer(s)/site. "
                f"To tolerate a peer failure while keeping origin:{origin} "
                f"satisfied, plan {origin + 1} indexers/site (N+1 rule). "
                f"Recommended target: {origin + 1} x {inp.num_sites} "
                f"= {(origin + 1) * inp.num_sites} indexers minimum."
            )
        notes.append(
            "In multisite clusters, a single Cluster Manager drives the "
            "cluster; plan a standby CM for high availability of the role."
        )

    # SmartStore
    if inp.smartstore_cold:
        notes.append(
            "SmartStore enabled for cold: size the local cache "
            "(hot/warm + recently searched buckets) rather than the full "
            "cold capacity. Object storage absorbs long retention and "
            "decouples capacity from compute."
        )
    elif st.cold_cluster_gb > 0:
        notes.append(
            "Cold on local/SAN storage: SmartStore (S3 object store) is a "
            "good alternative if long retention dominates the sizing, and "
            "to decouple storage from compute."
        )

    # Replication / searchability
    notes.append(
        f"RF={inp.rf} / SF={inp.sf}: rawdata is kept in {inp.rf.total} "
        f"copies (fault tolerance), {inp.sf.total} of which are searchable "
        "(tsidx present). SF<RF = graceful degradation: some copies remain "
        "recoverable without being immediately searchable."
    )

    return notes


# ===========================================================================
# Displayable assumptions / formulas (UI transparency)
# ===========================================================================
def _assumptions(inp: SizingInput) -> Dict[str, str]:
    return {
        "Rawdata compression":
            f"{inp.compression_rawdata:.0%} of volume (OFFICIAL Splunk)",
        "tsidx compression":
            f"{inp.compression_tsidx:.0%} of volume (OFFICIAL Splunk)",
        "Rawdata cluster footprint/day":
            "V x compression_rawdata x RF.total",
        "tsidx cluster footprint/day":
            "V x compression_tsidx x SF.total",
        "Total over retention":
            "(rawdata_day + tsidx_day) x retention",
        "DM accel overhead":
            "V x DM_factor x num_DM x accel_retention x SF.total "
            f"(estimated factor {inp.dm_accel_factor:.1%}/DM/day, FIELD)",
        "Raw capacity":
            "(data + DM) / target_utilisation",
        "Per indexer":
            "raw_cluster_capacity / num_indexers (even distribution)",
        "Multisite":
            "Storage = RF.total/SF.total (total copies). origin drives "
            "per-site placement and fault tolerance (N+1 per site).",
        "Search CPU":
            "1 active search ~= 1 core on the SH and on each indexer "
            "(OFFICIAL).",
    }


# ===========================================================================
# Main entry point
# ===========================================================================
def compute_sizing(inp: SizingInput) -> SizingResult:
    """Compute the full sizing from the inputs.

    Does not raise on questionable inputs: returns Warning objects instead.
    Numeric calculation is blocked only when an ERROR makes the formulas
    undefined (volume/indexers/retention <= 0).
    """
    warnings = _validate(inp)

    blocking = any(w.level == "ERROR" and (
        inp.daily_volume_gb <= 0 or inp.retention_days <= 0
        or inp.num_indexers <= 0 or inp.num_sites <= 0
    ) for w in warnings)

    # Still compute when SF>RF (logical error) to show the impact,
    # but block on values that make the formulas undefined.
    if blocking:
        empty_day = StoragePerDay(0, 0, 0, 0, 0)
        empty_storage = StorageResult(
            per_day=empty_day, rawdata_cluster_gb=0, tsidx_cluster_gb=0,
            dm_accel_cluster_gb=0, data_total_cluster_gb=0,
            raw_capacity_cluster_gb=0, raw_capacity_per_indexer_gb=0,
            hotwarm_cluster_gb=0, cold_cluster_gb=0,
            hotwarm_per_indexer_gb=0, cold_per_indexer_gb=0,
        )
        return SizingResult(
            inp=inp, storage=empty_storage, tiers=[], hardware=[],
            warnings=warnings, architecture_notes=[
                "Calculation impossible: fix the errors (values <= 0)."
            ],
            assumptions=_assumptions(inp),
        )

    storage = _compute_storage(inp)
    tiers = _compute_tiers(inp, storage)
    hardware = _compute_hardware(inp)
    notes = _architecture_notes(inp, storage)
    assumptions = _assumptions(inp)

    return SizingResult(
        inp=inp, storage=storage, tiers=tiers, hardware=hardware,
        warnings=warnings, architecture_notes=notes, assumptions=assumptions,
    )


# ===========================================================================
# Quick CLI demo (realistic example values)
# ===========================================================================
if __name__ == "__main__":
    example = SizingInput(
        daily_volume_gb=1024,                # 1 TB/day
        retention_days=365,
        hotwarm_retention_days=30,
        rf=Factor(total=3, origin=2),        # origin:2, total:3
        sf=Factor(total=2, origin=1),        # origin:1, total:2
        num_sites=2,
        num_indexers=4,
        num_search_heads=3,
        num_accelerated_dm=5,
        dm_accel_retention_days=7,
        concurrent_searches=12,
        use_es=True,
        smartstore_cold=False,
    )
    res = compute_sizing(example)
    s = res.storage
    print("=== STORAGE ===")
    print(f"  rawdata cluster (retention): {_gb_to_tb(s.rawdata_cluster_gb):.1f} TB")
    print(f"  tsidx cluster   (retention): {_gb_to_tb(s.tsidx_cluster_gb):.1f} TB")
    print(f"  DM accel cluster           : {_gb_to_tb(s.dm_accel_cluster_gb):.1f} TB")
    print(f"  Raw capacity cluster       : {_gb_to_tb(s.raw_capacity_cluster_gb):.1f} TB")
    print(f"  Raw capacity / indexer     : {_gb_to_tb(s.raw_capacity_per_indexer_gb):.1f} TB")
    print(f"  Hot/warm / indexer         : {_gb_to_tb(s.hotwarm_per_indexer_gb):.1f} TB")
    print(f"  Cold / indexer             : {_gb_to_tb(s.cold_per_indexer_gb):.1f} TB")
    print("\n=== WARNINGS ===")
    for w in res.warnings:
        print(f"  [{w.level}] {w.message}")
    print("\n=== ARCHITECTURE NOTES ===")
    for n in res.architecture_notes:
        print(f"  - {n}")
