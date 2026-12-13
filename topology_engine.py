"""
topology_engine.py
==================
Splunk ARCHITECTURE RECOMMENDATION engine (SVA topology + compute).

PURE code (no UI dependency). From a high-level requirements questionnaire
(volume, users, HA/DR, sites, premium apps...), it:

  1. Recommends a Splunk Validated Architecture (SVA) TOPOLOGY:
     S1 (single instance) -> D* (distributed) -> C* (clustered) ->
     M* (multisite). See _choose_topology().

  2. Cross-checks TWO approaches for the number of SH / indexers:
       - LOOKUP: a "volume x users" reference table (course 9.x / SVA),
         bounded at 3 TB / 48 users.
       - PARAMETRIC: rule-based calculation (volume/indexer, 1 core/search,
         RF/RF+1, 2 peers/site...).
     Both are exposed; DISCREPANCIES are flagged. (User choice.)

  3. Sizes the COMPUTE (vCPU/RAM/IOPS) of each role, with sources.

  4. Produces the full COMPONENT list (indexers, SH, CM, deployer,
     license manager, MC, deployment server) with counts and specs.

------------------------------------------------------------------------------
SVA TOPOLOGIES (simplified nomenclature, aligned with the public Splunk
Validated Architectures categories)
------------------------------------------------------------------------------
  S1  : Single instance (all-in-one). Small volume, few users, no HA.
  D1  : Distributed non-clustered: 1+ dedicated SH + N independent indexers.
        Volume/load beyond a single instance, but no data HA needed.
  C1  : Single-site indexer cluster (+ SH or SHC). HA/DR on one site:
        bucket replication (RF/SF), 1 Cluster Manager.
  C3  : Single-site with Search Head Cluster (SHC >= 3). Heavy search load /
        search-side HA needed.
  M*  : Multisite indexer cluster. Multi-site DR, search affinity.

The choice uses a decision tree (see _choose_topology).

SOURCES: the rules come from the public Splunk documentation (Capacity
Planning, Reference Hardware, Managing Indexers and Clusters, Splunk
Validated Architectures) and annotated field rules. Values live in
references.py, tagged OFFICIAL / FIELD / COURSE-9X.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Dict, Tuple
import math

import references as R


# ===========================================================================
# INPUT: requirements questionnaire
# ===========================================================================
@dataclass
class ArchitectureRequirements:
    """Answers to the architecture questionnaire.

    Volume is in GB/day internally (the UI converts TB<->GB).
    """
    # --- Volume & load ---
    daily_volume_gb: float = 500.0
    total_users: int = 10              # total users (not concurrent)
    concurrent_searches: int = 8       # estimated simultaneous searches
    scheduled_searches: int = 20       # scheduled searches

    # --- HA / DR ---
    needs_ha_indexing: bool = True     # data HA/redundancy (cluster)
    needs_ha_search: bool = False      # search-side HA (SHC)
    needs_dr_multisite: bool = False   # multi-site disaster recovery

    # --- Sites ---
    num_sites: int = 1

    # --- Premium apps / usage ---
    use_es: bool = False               # Enterprise Security
    use_itsi: bool = False             # IT Service Intelligence
    num_accelerated_dm: int = 0

    # --- Infra constraints ---
    virtualized: bool = False          # virtualised deployment
    smartstore: bool = False           # SmartStore for cold

    # --- Sizing preference ---
    # "lookup" = prefer the table; "parametric" = prefer the calculation;
    # "both" = show both (default).
    sizing_mode: str = "both"


# ===========================================================================
# OUTPUT
# ===========================================================================
@dataclass
class TopologyChoice:
    code: str                 # "S1", "D1", "C1", "C3", "M1"...
    name: str                 # human-readable label
    rationale: List[str]      # why this topology
    clustered_indexers: bool
    search_head_cluster: bool
    multisite: bool


@dataclass
class ComponentSpec:
    role: str
    count: int
    vcpu_each: int
    ram_gb_each: int
    source: str
    rationale: str
    disk_note: str = ""


@dataclass
class SizingComparison:
    """Lookup (table) vs parametric comparison for SH/indexers."""
    lookup_sh: Optional[int]
    lookup_idx: Optional[int]
    lookup_in_bounds: bool
    param_sh: int
    param_idx: int
    # Chosen value (per sizing_mode)
    chosen_sh: int
    chosen_idx: int
    chosen_method: str        # "lookup", "parametric", "max(both)"
    discrepancy_note: Optional[str]


@dataclass
class NetworkConstraints:
    min_bandwidth_gbps: float
    max_latency_sh_sh_ms: float
    max_latency_idx_idx_ms: float
    notes: List[str]


@dataclass
class ArchitectureResult:
    req: ArchitectureRequirements
    topology: TopologyChoice
    sizing: SizingComparison
    components: List[ComponentSpec]
    network: NetworkConstraints
    warnings: List[str]
    notes: List[str]
    # Suggested RF/SF (to feed the storage engine)
    suggested_rf: int
    suggested_sf: int
    suggested_rf_origin: Optional[int]
    suggested_sf_origin: Optional[int]


# ===========================================================================
# 1. Topology choice (decision tree)
# ===========================================================================
def _choose_topology(req: ArchitectureRequirements) -> TopologyChoice:
    rationale: List[str] = []
    vol = req.daily_volume_gb
    premium = req.use_es or req.use_itsi

    # Multisite: explicit (DR) or several declared sites
    multisite = req.needs_dr_multisite or req.num_sites >= 2
    # Indexer cluster: data HA requested, or multisite (implies cluster)
    clustered = req.needs_ha_indexing or multisite
    # SHC: search HA requested, ES/ITSI, or high concurrency
    shc = (req.needs_ha_search or premium
           or req.concurrent_searches > R.SEARCH_HEAD.vcpu)

    # S1 case: small volume, no HA, few users
    single_instance_ok = (
        not clustered and not shc
        and vol <= R.INDEXER_INGEST_REFERENCE_GB_DAY.value
        and req.total_users <= 8
        and not premium
    )

    if single_instance_ok:
        rationale.append(
            f"Volume {vol:.0f} GB/day <= one reference instance capacity "
            f"(~{R.INDEXER_INGEST_REFERENCE_GB_DAY.value:.0f} GB/day), "
            f"{req.total_users} users, no HA/DR requested."
        )
        return TopologyChoice(
            "S1", "Single instance (all-in-one)", rationale,
            clustered_indexers=False, search_head_cluster=False,
            multisite=False,
        )

    if multisite:
        rationale.append(
            "Multi-site DR requested or several sites: multisite indexer "
            "cluster (search affinity + standby copies per site)."
        )
        if shc:
            rationale.append(
                "Search HA / premium app: search head cluster per site."
            )
        return TopologyChoice(
            "M1", "Multisite indexer cluster"
            + (" + SHC" if shc else ""),
            rationale,
            clustered_indexers=True, search_head_cluster=shc, multisite=True,
        )

    if clustered:
        rationale.append(
            "Data HA / redundancy requested: single-site indexer cluster "
            "(bucket replication, 1 Cluster Manager)."
        )
        if shc:
            rationale.append(
                "Heavy search load or premium app (ES/ITSI): search head "
                "cluster (>= 3 members)."
            )
            if premium:
                rationale.append(
                    "ES/ITSI: aim for < 100 GB/day per indexer for search."
                )
            return TopologyChoice(
                "C3", "Single-site indexer cluster + Search Head Cluster",
                rationale,
                clustered_indexers=True, search_head_cluster=True,
                multisite=False,
            )
        return TopologyChoice(
            "C1", "Single-site indexer cluster + Search Head(s)",
            rationale,
            clustered_indexers=True, search_head_cluster=False,
            multisite=False,
        )

    # Distributed non-clustered: volume/load > 1 instance, but no data HA
    rationale.append(
        "Volume/load beyond a single instance, no data HA requested: "
        "distributed deployment (dedicated SH(s) + independent indexers)."
    )
    return TopologyChoice(
        "D1", "Distributed (non-clustered)", rationale,
        clustered_indexers=False,
        search_head_cluster=shc, multisite=False,
    )


# ===========================================================================
# 2. SH / indexer sizing: lookup vs parametric
# ===========================================================================
def _parametric_indexers(req: ArchitectureRequirements) -> int:
    """Indexer count by calculation: volume/indexer + cluster constraints."""
    premium = req.use_es or req.use_itsi
    vol_per_idx = (R.VOLUME_PER_INDEXER_ES.value if premium
                   else R.VOLUME_PER_INDEXER_MAX.value)
    by_volume = math.ceil(req.daily_volume_gb / max(vol_per_idx, 1))
    n = max(by_volume, 1)

    # Cluster constraints
    multisite = req.needs_dr_multisite or req.num_sites >= 2
    if multisite:
        # min 2 peers/site -> at least 2 x num_sites
        n = max(n, 2 * req.num_sites)
    elif req.needs_ha_indexing:
        # single-site: best practice RF+1 (RF suggested below, default 3)
        rf = _suggest_rf(req)[0]
        n = max(n, rf + 1)
    return n


def _parametric_search_heads(req: ArchitectureRequirements) -> int:
    """SH count by calculation: concurrent search load."""
    premium = req.use_es or req.use_itsi
    # 1 active search ~ 1 core; capacity ~ vcpu of a reference SH
    per_sh = R.SEARCH_HEAD.vcpu
    by_load = math.ceil(req.concurrent_searches / max(per_sh, 1))
    n = max(by_load, 1)

    needs_shc = (req.needs_ha_search or premium
                 or req.concurrent_searches > per_sh)
    if needs_shc:
        n = max(n, int(R.SHC_MIN_MEMBERS.value))  # min 3 members
        if n % 2 == 0:                            # prefer odd
            n += 1
    return n


def _size_sh_idx(req: ArchitectureRequirements,
                 topo: TopologyChoice) -> SizingComparison:
    # Lookup
    lk_sh, lk_idx, in_bounds = R.lookup_architecture_table(
        req.daily_volume_gb, req.total_users)

    # Parametric
    p_idx = _parametric_indexers(req)
    p_sh = _parametric_search_heads(req) if topo.code != "S1" else 0

    # Normalise: for S1, no dedicated SH
    if topo.code == "S1":
        p_sh = 0

    # Choice per mode
    mode = req.sizing_mode
    discrepancy = None

    if not in_bounds:
        # Out of table bounds -> parametric mandatory
        chosen_sh, chosen_idx = p_sh, p_idx
        method = "parametric (out of table bounds)"
    elif mode == "lookup":
        chosen_sh, chosen_idx = (lk_sh or 0), (lk_idx or 0)
        method = "lookup"
    elif mode == "parametric":
        chosen_sh, chosen_idx = p_sh, p_idx
        method = "parametric"
    else:  # both -> keep the max (most conservative) and flag the gap
        chosen_idx = max(lk_idx or 0, p_idx)
        chosen_sh = max(lk_sh or 0, p_sh)
        method = "max(lookup, parametric)"

    # Combined instance (S1): no dedicated SH whatever the mode.
    if topo.code == "S1":
        chosen_sh = 0

    # Flag the gap if the two diverge noticeably
    if in_bounds and lk_idx is not None:
        if abs((lk_idx or 0) - p_idx) >= 2 or abs((lk_sh or 0) - p_sh) >= 1:
            discrepancy = (
                f"Lookup vs parametric gap: table = {lk_sh} SH / "
                f"{lk_idx} indexers; calculation = {p_sh} SH / {p_idx} "
                "indexers. The table (course 9.x/SVA) and the calculation "
                "(volume/load rules) do not match exactly: check the context "
                "(data type, actual search load)."
            )

    # Minimum guardrails
    if topo.clustered_indexers and chosen_idx < 2:
        chosen_idx = 2
    if topo.search_head_cluster and chosen_sh < int(R.SHC_MIN_MEMBERS.value):
        chosen_sh = int(R.SHC_MIN_MEMBERS.value)

    return SizingComparison(
        lookup_sh=lk_sh, lookup_idx=lk_idx, lookup_in_bounds=in_bounds,
        param_sh=p_sh, param_idx=p_idx,
        chosen_sh=chosen_sh, chosen_idx=chosen_idx,
        chosen_method=method, discrepancy_note=discrepancy,
    )


# ===========================================================================
# 3. Suggested RF / SF
# ===========================================================================
def _suggest_rf(req: ArchitectureRequirements) -> Tuple[int, Optional[int]]:
    """Suggested total RF + origin."""
    multisite = req.needs_dr_multisite or req.num_sites >= 2
    if not (req.needs_ha_indexing or multisite):
        return 1, None  # no cluster
    if multisite:
        # Reasonable default: origin 2, total = max(3, num_sites+1)
        total = max(3, req.num_sites + 1)
        return total, 2
    return 3, None  # single-site: classic RF=3


def _suggest_sf(req: ArchitectureRequirements, rf_total: int,
                rf_origin: Optional[int]) -> Tuple[int, Optional[int]]:
    multisite = req.needs_dr_multisite or req.num_sites >= 2
    if rf_total <= 1:
        return 1, None
    if multisite:
        return min(2, rf_total), 1
    return min(2, rf_total), None


# ===========================================================================
# 4. Compute per role (vCPU / RAM / IOPS)
# ===========================================================================
def _pick_indexer_profile(req: ArchitectureRequirements) -> R.RoleSpec:
    vol_per_idx = req.daily_volume_gb / max(_parametric_indexers(req), 1)
    if vol_per_idx > 200:
        return R.INDEXER_HIGH
    if vol_per_idx > 100:
        return R.INDEXER_MID
    if req.use_es or req.use_itsi:
        return R.INDEXER_ES
    return R.INDEXER_BASE


def _build_components(req: ArchitectureRequirements, topo: TopologyChoice,
                      sizing: SizingComparison) -> List[ComponentSpec]:
    comps: List[ComponentSpec] = []

    # --- Indexers ---
    idx = _pick_indexer_profile(req)
    idx_rationale = idx.note
    if req.virtualized:
        idx_rationale += (
            f" | Virtualised: expect ~{R.VIRT_INDEXER_PERF_PENALTY.value:.0%}"
            " lower indexing performance (add headroom)."
        )
    comps.append(ComponentSpec(
        role="Indexer" + (" (peer node)" if topo.clustered_indexers else ""),
        count=sizing.chosen_idx,
        vcpu_each=idx.vcpu, ram_gb_each=idx.ram_gb,
        source=idx.source, rationale=idx_rationale,
        disk_note=idx.disk_note or "Hot/warm SSD/NVMe, >= 800 IOPS",
    ))

    # --- Search heads ---
    if topo.code == "S1":
        # combined instance: no separate SH (already in the indexer)
        pass
    else:
        sh = R.SEARCH_HEAD
        sh_role = ("Search Head"
                   + (" (SHC member)" if topo.search_head_cluster else ""))
        sh_rationale = sh.note
        if topo.search_head_cluster:
            sh_rationale += (
                f" | SHC: minimum {int(R.SHC_MIN_MEMBERS.value)} members, "
                "odd number recommended (quorum/captain)."
            )
        comps.append(ComponentSpec(
            role=sh_role, count=max(sizing.chosen_sh, 1),
            vcpu_each=sh.vcpu, ram_gb_each=sh.ram_gb,
            source=sh.source, rationale=sh_rationale,
            disk_note=sh.disk_note,
        ))

    # --- Management components ---
    if topo.clustered_indexers:
        cm = R.CLUSTER_MANAGER
        cm_ram = cm.ram_gb
        if sizing.chosen_idx > 10 or req.daily_volume_gb > 1024:
            cm_ram = max(cm_ram, 32)
        cm_note = cm.note + " | Only one active CM."
        if topo.multisite:
            cm_note += " Multisite: provide a standby CM (active/standby)."
        else:
            cm_note += " Provide an offline standby for CM HA."
        comps.append(ComponentSpec(
            role="Cluster Manager", count=1,
            vcpu_each=cm.vcpu, ram_gb_each=cm_ram,
            source=cm.source, rationale=cm_note, disk_note=cm.disk_note,
        ))

    if topo.search_head_cluster:
        dp = R.DEPLOYER
        comps.append(ComponentSpec(
            role="SHC Deployer", count=1,
            vcpu_each=dp.vcpu, ram_gb_each=dp.ram_gb,
            source=dp.source, rationale=dp.note,
        ))

    # License Manager (as soon as distributed)
    if topo.code != "S1":
        lm = R.LICENSE_MANAGER
        lm_note = lm.note + (
            " | Contacted by all peers (indexers, SH, CM, deployers)."
        )
        comps.append(ComponentSpec(
            role="License Manager", count=1,
            vcpu_each=lm.vcpu, ram_gb_each=lm.ram_gb,
            source=lm.source, rationale=lm_note,
        ))

        mc = R.MONITORING_CONSOLE
        comps.append(ComponentSpec(
            role="Monitoring Console", count=1,
            vcpu_each=mc.vcpu, ram_gb_each=mc.ram_gb,
            source=mc.source, rationale=mc.note
            + " | Dedicated host, do not co-locate on a production SH.",
        ))

        ds = R.DEPLOYMENT_SERVER
        comps.append(ComponentSpec(
            role="Deployment Server", count=1,
            vcpu_each=ds.vcpu, ram_gb_each=ds.ram_gb,
            source=ds.source, rationale=ds.note,
        ))

    return comps


# ===========================================================================
# 5. Network constraints
# ===========================================================================
def _network(req: ArchitectureRequirements,
             topo: TopologyChoice) -> NetworkConstraints:
    notes = [
        f"Minimum {R.NET_MIN_BANDWIDTH_GBPS.value:.0f} Gbps bandwidth "
        "between components.",
    ]
    if topo.search_head_cluster:
        notes.append(
            f"SHC: search head to search head latency < "
            f"{R.NET_LATENCY_SH_TO_SH_MS.value:.0f} ms."
        )
    if topo.clustered_indexers:
        notes.append(
            f"Cluster: indexer to indexer latency < "
            f"{R.NET_LATENCY_IDX_TO_IDX_MS.value:.0f} ms (replication)."
        )
    if topo.multisite:
        notes.append(
            "Multisite: inter-site latency impacts replication; search "
            "affinity limits WAN traffic during searches."
        )
    return NetworkConstraints(
        min_bandwidth_gbps=R.NET_MIN_BANDWIDTH_GBPS.value,
        max_latency_sh_sh_ms=R.NET_LATENCY_SH_TO_SH_MS.value,
        max_latency_idx_idx_ms=R.NET_LATENCY_IDX_TO_IDX_MS.value,
        notes=notes,
    )


# ===========================================================================
# 6. Warnings
# ===========================================================================
def _warnings(req: ArchitectureRequirements, topo: TopologyChoice,
              sizing: SizingComparison, rf_total: int) -> List[str]:
    w: List[str] = []

    if req.daily_volume_gb <= 0:
        w.append("Daily volume <= 0: enter a value > 0.")
    if req.num_sites >= 2 and not req.needs_dr_multisite:
        w.append(
            f"{req.num_sites} sites declared: the multisite topology is "
            "selected (implicit DR)."
        )

    # Peers per site in multisite
    if topo.multisite:
        per_site = sizing.chosen_idx // max(req.num_sites, 1)
        if per_site < R.CLUSTER_MIN_PEERS_PER_SITE_MULTISITE.value:
            w.append(
                f"~{per_site} indexer(s)/site < minimum "
                f"{int(R.CLUSTER_MIN_PEERS_PER_SITE_MULTISITE.value)} "
                "peers/site required for multisite: increase the indexer "
                "count."
            )

    # Single-site: RF+1
    if topo.clustered_indexers and not topo.multisite:
        if sizing.chosen_idx < rf_total + 1:
            w.append(
                f"{sizing.chosen_idx} indexers for RF={rf_total}: below the "
                f"RF+1 best practice ({rf_total + 1}). The absolute minimum "
                f"is RF={rf_total} peers, but RF+1 is recommended to tolerate "
                "a failure."
            )

    # Even SHC
    if topo.search_head_cluster and sizing.chosen_sh % 2 == 0:
        w.append(
            f"{sizing.chosen_sh} SHC members (even): prefer an odd number to "
            "avoid vote ties."
        )

    # Volume per indexer vs threshold
    vol_per_idx = req.daily_volume_gb / max(sizing.chosen_idx, 1)
    premium = req.use_es or req.use_itsi
    threshold = (R.VOLUME_PER_INDEXER_ES.value if premium
                 else R.VOLUME_PER_INDEXER_MAX.value)
    if vol_per_idx > threshold:
        w.append(
            f"Volume per indexer ~{vol_per_idx:.0f} GB/day > indicative "
            f"threshold {threshold:.0f} GB/day{' (ES/ITSI)' if premium else ''}"
            ": search may slow down, consider more indexers."
        )

    if sizing.discrepancy_note:
        w.append(sizing.discrepancy_note)

    return w


# ===========================================================================
# Main entry point
# ===========================================================================
def recommend_architecture(
        req: ArchitectureRequirements) -> ArchitectureResult:
    topo = _choose_topology(req)
    sizing = _size_sh_idx(req, topo)
    rf_total, rf_origin = _suggest_rf(req)
    sf_total, sf_origin = _suggest_sf(req, rf_total, rf_origin)
    components = _build_components(req, topo, sizing)
    network = _network(req, topo)
    warnings = _warnings(req, topo, sizing, rf_total)

    notes: List[str] = []
    notes.append(f"Recommended topology: {topo.code} - {topo.name}.")
    if topo.clustered_indexers:
        notes.append(
            f"Suggested RF/SF: RF={rf_total}"
            + (f" (origin {rf_origin})" if rf_origin else "")
            + f", SF={sf_total}"
            + (f" (origin {sf_origin})" if sf_origin else "")
            + ". Confirm in the storage engine."
        )
    if req.smartstore:
        notes.append(
            "SmartStore enabled: size the local cache (hot/warm) rather than "
            "the full cold capacity; not suited to frequent long lookback "
            "searches."
        )
    notes.append("SH/indexer sizing method: " + sizing.chosen_method + ".")

    return ArchitectureResult(
        req=req, topology=topo, sizing=sizing, components=components,
        network=network, warnings=warnings, notes=notes,
        suggested_rf=rf_total, suggested_sf=sf_total,
        suggested_rf_origin=rf_origin, suggested_sf_origin=sf_origin,
    )


# ===========================================================================
# CLI demo
# ===========================================================================
if __name__ == "__main__":
    scenarios = [
        ("Small single-site", ArchitectureRequirements(
            daily_volume_gb=150, total_users=5, concurrent_searches=3,
            needs_ha_indexing=False, needs_ha_search=False, num_sites=1)),
        ("Medium single-site cluster, ES", ArchitectureRequirements(
            daily_volume_gb=800, total_users=20, concurrent_searches=12,
            needs_ha_indexing=True, needs_ha_search=True, use_es=True,
            num_sites=1)),
        ("Large multisite", ArchitectureRequirements(
            daily_volume_gb=3000, total_users=40, concurrent_searches=30,
            needs_ha_indexing=True, needs_ha_search=True,
            needs_dr_multisite=True, num_sites=2, use_es=True)),
    ]
    for label, req in scenarios:
        print(f"\n{'='*70}\n{label}\n{'='*70}")
        res = recommend_architecture(req)
        print(f"Topology: {res.topology.code} - {res.topology.name}")
        for r in res.topology.rationale:
            print(f"  . {r}")
        s = res.sizing
        print(f"Sizing : lookup={s.lookup_sh}SH/{s.lookup_idx}IDX "
              f"(bounds={s.lookup_in_bounds}) | param={s.param_sh}SH/"
              f"{s.param_idx}IDX | CHOSEN={s.chosen_sh}SH/{s.chosen_idx}IDX "
              f"[{s.chosen_method}]")
        print("Components:")
        for c in res.components:
            print(f"  - {c.count}x {c.role}: {c.vcpu_each} vCPU / "
                  f"{c.ram_gb_each} GB [{c.source}]")
        if res.warnings:
            print("Warnings:")
            for ww in res.warnings:
                print(f"  ! {ww}")
