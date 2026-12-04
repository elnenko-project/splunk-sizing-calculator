"""
references.py
=============
Splunk reference constants used by the sizing engine.

TRANSPARENCY PRINCIPLE
----------------------
Every value is tagged with its SOURCE and confidence level:

    - OFFICIAL : value taken from official Splunk documentation
                 (Capacity Planning Manual, Reference Hardware, SVA,
                 ES Performance Reference). Verified June 2026.
    - FIELD    : widely accepted rule of thumb (Splunk Lantern,
                 Splunk Community, SplunkTrust, partners). Indicative only;
                 depends heavily on data type and search load.
                 Adjust to your context.

All values are overridable DEFAULTS exposed in the UI: nothing is
hard-coded opaquely in the calculation engine.

References consulted (June 2026):
  - Estimate your storage requirements (Splunk Enterprise 10.0 / latest)
  - Reference hardware (Splunk Enterprise 10.0 / latest)
  - Performance reference for Splunk Enterprise Security 7.x
  - Splunk Lantern - Platform capacity considerations
  - Splunk Community / SplunkTrust (volume-per-indexer rule of thumb)
"""

from dataclasses import dataclass, field
from typing import Dict


# ---------------------------------------------------------------------------
# Small container that records where a reference value comes from.
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Ref:
    """A reference value with its source and a short comment."""
    value: float
    source: str           # "OFFICIAL" or "FIELD"
    note: str             # short explanation / provenance


# ===========================================================================
# 1. COMPRESSION / STORAGE
# ===========================================================================
# OFFICIAL — Splunk: "rawdata ~15% of pre-indexed data, tsidx ~35%,
# ~50% in total". These two ratios are the canonical values used to
# estimate storage from the daily license volume.
COMPRESSION_RAWDATA = Ref(
    0.15, "OFFICIAL",
    "rawdata ~= 15% of pre-indexed data (Splunk Capacity Manual)",
)
COMPRESSION_TSIDX = Ref(
    0.35, "OFFICIAL",
    "tsidx ~= 35% of pre-indexed data (Splunk Capacity Manual)",
)
# => rawdata + tsidx ~= 50%: the official compression estimate.


# ===========================================================================
# 2. HEADROOM / DISK UTILISATION
# ===========================================================================
# FIELD — a volume is never filled to 100%. A 75-85% target fill is
# common practice to leave headroom (search working space, peaks, bucket
# rolling). Splunk stresses that indexers need temp/working space to
# serve searches.
TARGET_DISK_UTILISATION = Ref(
    0.80, "FIELD",
    "Target fill ~80% (headroom for working space, peaks, rolling)",
)


# ===========================================================================
# 3. VOLUME PER INDEXER (rule of thumb)
# ===========================================================================
# FIELD — "75 to 300 GB/day per indexer depending on load" (SplunkTrust).
# With a premium app such as ES/ITSI, aim for < 100 GB/day per indexer
# (Splunk Community). We expose a range plus an ES target.
VOLUME_PER_INDEXER_MIN = Ref(
    75.0, "FIELD",
    "Indicative min ~75 GB/day per indexer (SplunkTrust rule of thumb)",
)
VOLUME_PER_INDEXER_MAX = Ref(
    300.0, "FIELD",
    "Indicative max ~300 GB/day per indexer without premium apps",
)
VOLUME_PER_INDEXER_ES = Ref(
    100.0, "FIELD",
    "With ES/ITSI aim for < 100 GB/day per indexer (Splunk Community)",
)


# ===========================================================================
# 4. IOPS
# ===========================================================================
# OFFICIAL — "Splunk storage must provide at least 800 sustained IOPS".
# This is a FLOOR. Splunk benefits significantly from more.
IOPS_MIN = Ref(
    800.0, "OFFICIAL",
    "Absolute floor: 800 sustained IOPS (Reference Hardware)",
)
# FIELD — in practice, aim much higher for hot/warm (SSD/NVMe).
# 1200+ is commonly cited as "comfortable", and the docs mention roughly
# ~4000 IOPS per indexer for SSD-level performance on shared arrays.
IOPS_RECOMMENDED_HOTWARM = Ref(
    1200.0, "FIELD",
    "Comfortable hot/warm target >= 1200 IOPS (SSD/NVMe)",
)
IOPS_SSD_LEVEL_REFERENCE = Ref(
    4000.0, "OFFICIAL",
    "SSD-level order of magnitude ~4000 IOPS per indexer (Reference Hardware)",
)


# ===========================================================================
# 5. REFERENCE HARDWARE PER ROLE (vCPU / RAM)
# ===========================================================================
# OFFICIAL — Splunk Enterprise Reference Hardware + ES Performance Reference.
# Note: Splunk often expresses sizing in physical cores; we also give the
# vCPU equivalent (x2). For ES, the reference indexers used in performance
# tests have 16 cores / 32 GB.
#
# Indexer profiles:
#   base   : 12 cores / 24 vCPU, 32 GB  (standard reference)
#   mid    : 24 cores / 48 vCPU, 32 GB+ (search concurrency overhead)
#   high   : 48 cores / 96 vCPU         (premium apps / sustained throughput)
#
# ES recommends at least the 16 cores / 32 GB profile for indexers.

@dataclass(frozen=True)
class RoleSpec:
    """Indicative hardware spec for a Splunk role."""
    role: str
    vcpu: int
    ram_gb: int
    source: str
    note: str
    disk_note: str = ""


# Indexers — profiles
INDEXER_BASE = RoleSpec(
    "Indexer (base)", 24, 32, "OFFICIAL",
    "Reference hardware: 12 physical cores / 24 vCPU, 32 GB RAM",
    disk_note="Hot/warm on SSD/NVMe, index volume separate from the OS",
)
INDEXER_ES = RoleSpec(
    "Indexer (ES)", 32, 32, "OFFICIAL",
    "ES Performance Reference: indexers with 16 cores / 32 vCPU, 32 GB",
    disk_note="ES increases search load: prefer SSD/NVMe",
)
INDEXER_MID = RoleSpec(
    "Indexer (mid-range)", 48, 64, "OFFICIAL",
    "Mid-range: 24 cores / 48 vCPU, more RAM for search concurrency",
)
INDEXER_HIGH = RoleSpec(
    "Indexer (high-perf)", 96, 128, "OFFICIAL",
    "High-perf: 48 cores / 96 vCPU for premium apps / sustained throughput",
)

# Search heads
SEARCH_HEAD = RoleSpec(
    "Search Head", 32, 32, "OFFICIAL",
    "Reference hardware SH: 16 physical cores / 32 vCPU, 32 GB RAM",
    disk_note="Min ~300 GB dedicated, SSD under heavy ad-hoc/scheduled load",
)

# Management components — FIELD: Splunk advises starting from the
# single-instance spec (12c/24 vCPU, 32 GB) and adjusting with scale.
# The values below are common indicative starting points.
CLUSTER_MANAGER = RoleSpec(
    "Cluster Manager", 16, 16, "FIELD",
    "Starting point; add RAM/CPU as bucket and peer counts grow",
    disk_note="No index storage; modest disk",
)
DEPLOYER = RoleSpec(
    "Deployer (SHC)", 8, 8, "FIELD",
    "Lightly loaded role; pushes configuration to the SHC",
)
DEPLOYMENT_SERVER = RoleSpec(
    "Deployment Server", 12, 16, "FIELD",
    "Size according to the number of managed forwarders/clients",
)
MONITORING_CONSOLE = RoleSpec(
    "Monitoring Console", 12, 16, "FIELD",
    "Can be co-located in small environments; dedicated for large clusters",
)
LICENSE_MANAGER = RoleSpec(
    "License Manager", 8, 8, "FIELD",
    "Often co-located with the CM in modest deployments",
)


# ===========================================================================
# 6. INDEXING CPU (rule of thumb)
# ===========================================================================
# FIELD — Splunk Lantern: "an indexer ingesting 150 GB/day uses ~4 CPU
# cores for indexing". We derive a CPU cost per GB/day to estimate the
# share of CPU consumed by indexing alone.
CPU_CORES_PER_150GB_INDEXING = Ref(
    4.0, "FIELD",
    "~4 cores per 150 GB/day of indexing (Splunk Lantern)",
)


# ===========================================================================
# 7. CONCURRENT SEARCH
# ===========================================================================
# OFFICIAL — "a search uses up to 1 CPU core while it runs, on the SH AND
# on each indexer". Used to size SH CPU and the concurrency headroom on
# indexers.
CPU_CORES_PER_CONCURRENT_SEARCH = Ref(
    1.0, "OFFICIAL",
    "1 active search = up to 1 CPU core (SH and each indexer)",
)


# ===========================================================================
# 8. SEARCH HEAD CLUSTER (quorum)
# ===========================================================================
# OFFICIAL — an SHC requires at least 3 members for captain election
# and quorum (majority). An odd number is recommended.
SHC_MIN_MEMBERS = Ref(
    3, "OFFICIAL",
    "Minimum 3 members for quorum / captain election (SHC)",
)


# ===========================================================================
# 9. DATA MODEL ACCELERATION (HPAS / data model tsidx)
# ===========================================================================
# FIELD — There is no universal official ratio for the size of
# accelerated data model tsidx (HPAS). It depends heavily on the DM, the
# number of accelerated fields and the summary_range. We expose a default
# ESTIMATED FACTOR (fraction of source volume covered, per acceleration
# day), clearly flagged as an estimate to calibrate.
DM_ACCEL_FACTOR = Ref(
    0.035, "FIELD",
    "ESTIMATE: ~3.5% of daily volume per accelerated DM per acceleration "
    "day (calibrate it; no universal official ratio)",
)


# ===========================================================================
# Aggregates used by the UI to display the assumptions table.
# ===========================================================================
def all_references() -> Dict[str, Ref]:
    """Return scalar Refs for the 'transparency' view in the UI."""
    return {
        "Rawdata compression": COMPRESSION_RAWDATA,
        "tsidx compression": COMPRESSION_TSIDX,
        "Target disk utilisation": TARGET_DISK_UTILISATION,
        "Volume/indexer min": VOLUME_PER_INDEXER_MIN,
        "Volume/indexer max": VOLUME_PER_INDEXER_MAX,
        "Volume/indexer ES": VOLUME_PER_INDEXER_ES,
        "IOPS floor": IOPS_MIN,
        "Recommended hot/warm IOPS": IOPS_RECOMMENDED_HOTWARM,
        "Indexing CPU per 150 GB": CPU_CORES_PER_150GB_INDEXING,
        "CPU per concurrent search": CPU_CORES_PER_CONCURRENT_SEARCH,
        "SHC min members": SHC_MIN_MEMBERS,
        "DM accel tsidx factor": DM_ACCEL_FACTOR,
    }


def all_role_specs() -> Dict[str, RoleSpec]:
    """Hardware specs per role, for display."""
    return {
        "indexer_base": INDEXER_BASE,
        "indexer_es": INDEXER_ES,
        "indexer_mid": INDEXER_MID,
        "indexer_high": INDEXER_HIGH,
        "search_head": SEARCH_HEAD,
        "cluster_manager": CLUSTER_MANAGER,
        "deployer": DEPLOYER,
        "deployment_server": DEPLOYMENT_SERVER,
        "monitoring_console": MONITORING_CONSOLE,
        "license_manager": LICENSE_MANAGER,
    }
