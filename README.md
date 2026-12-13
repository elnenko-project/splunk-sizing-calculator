# Splunk Sizing Calculator

[![License: Apache 2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](https://opensource.org/licenses/Apache-2.0)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/)

Sizing calculator for **distributed, multisite Splunk** deployments:
**architecture recommendation (SVA topology + per-role compute)** through a guided
questionnaire, and **detailed storage sizing** (hot/warm/cold tiering, data model
acceleration, multisite RF/SF), with configuration warnings and JSON/PDF export.

## Two modes

- **Assistant mode (guided questionnaire)**: from high-level requirements (volume,
  users, HA/DR, sites, premium apps), the tool recommends a **Splunk Validated
  Architecture topology** (S1 → D1 → C1/C3 → M1), lists every **component** (indexers,
  search heads, Cluster Manager, deployer, license manager, monitoring console,
  deployment server) with its **vCPU/RAM/IOPS sizing**, and can carry it all into the
  expert mode.
- **Expert mode (direct input)**: detailed storage calculation, every parameter
  overridable.

## Code layout

| File | Role |
|---|---|
| `references.py` | Splunk constants **tagged by source** (OFFICIAL / FIELD / COURSE-9X). Architecture recommendation table (volume × users). Every value can be overridden. |
| `topology_engine.py` | **Pure architecture recommendation engine** (no UI dependency). `ArchitectureRequirements -> ArchitectureResult`: SVA topology choice, SH/indexer counts (table + parametric), per-role compute, network constraints. |
| `sizing_engine.py` | **Pure storage calculation engine**. `SizingInput -> SizingResult`. All formulas documented at the top of the file. |
| `exporters.py` | **JSON** and **PDF** export (reportlab) for both storage AND the architecture recommendation. |
| `app.py` | **Streamlit UI** (presentation only, 2 modes). |
| `test_topology_engine.py`, `test_sizing_engine.py` | Unit tests (pytest, 32 tests). |

The engines and the presentation layer are strictly separated: both engines can be
reused as-is behind a FastAPI service or a CLI without rewriting anything.

## Install & run

```bash
pip install -r requirements.txt
streamlit run app.py
```

The app opens at http://localhost:8501. Pick the mode at the top (Assistant or Expert);
results update in real time.

### Tests

```bash
pytest -v
```

### Quick CLI demo (no UI)

```bash
python3 sizing_engine.py      # storage sizing
python3 topology_engine.py    # architecture recommendation on 3 scenarios
```

## Architecture recommendation (assistant mode)

Topology selection follows a decision tree aligned with the **Splunk Validated
Architectures**:

| Code | Topology | When |
|---|---|---|
| **S1** | Single instance (all-in-one) | Small volume (≤ ~300 GB/day), ≤ 8 users, no HA |
| **D1** | Distributed non-clustered | Load beyond one instance, no data HA |
| **C1** | Single-site cluster + SH | Data HA/redundancy requested |
| **C3** | Single-site cluster + SHC | + search HA or premium app (ES/ITSI) |
| **M1** | Multisite cluster (+ SHC) | Multi-site DR, search affinity |

The number of search heads / indexers is computed by **two cross-checked approaches**:
a **reference table** (volume × users, course 9.x / SVA, bounded at 3 TB / 48 users) and
a **parametric calculation** (volume/indexer, 1 core/search, RF+1, 2 peers/site…). Both
are shown and any **discrepancy** is flagged.

## Realistic example values (pre-filled in the UI)

| Parameter | Value |
|---|---|
| Volume | 1 TB/day |
| Retention | 365 days (hot/warm 30 days) |
| RF | origin:2, total:3 |
| SF | origin:1, total:2 |
| Sites | 2 |
| Indexers | 4 |
| Search heads | 3 |
| Accelerated DMs | 5 |
| Concurrent searches | 12 |

## Calculation model (summary)

```
rawdata_cluster/day = V x rawdata_compression x RF.total
tsidx_cluster/day   = V x tsidx_compression   x SF.total
total over retention = (rawdata/day + tsidx/day) x retention
DM accel overhead   = V x DM_factor x num_DM x accel_retention x SF.total
raw capacity        = (data + DM) / target_utilisation
per indexer         = raw_cluster_capacity / num_indexers
```

**Multisite:** storage depends on `RF.total` / `SF.total` (total copies in the
cluster). The `origin` attribute drives per-site placement and fault-tolerance
warnings (N+1 rule per site).

## Where the reference values come from (verified June 2026)

- **OFFICIAL**: 15% rawdata / 35% tsidx compression, reference hardware (indexer
  12 cores / 24 vCPU / 32 GB, search head 16 cores / 32 vCPU / 32 GB), 800 IOPS floor,
  ES Performance Reference (indexers 16 cores / 32 GB), 1 active search ~ 1 core,
  SHC minimum of 3 members. (Splunk Capacity Manual, Reference Hardware, SVA, ES docs.)
- **FIELD**: 75-300 GB/day per indexer (< 100 with ES), ~4 cores per 150 GB/day
  of indexing, comfortable hot/warm IOPS >= 1200, tsidx overhead factor for
  accelerated data models (an estimate to calibrate — there is no universal official ratio).

- **COURSE-9X**: values from the *Architecting Splunk Enterprise Deployments 9.x*
  training material, **reworded** and aligned with the public Splunk docs / SVA (never
  copied verbatim). Covers the architecture recommendation table (volume × users) and
  the reference RAM discrepancy (the course states 12 GB, the current public docs state
  32 GB — **32 GB is the default**, 12 GB kept as an annotation).

Every value is annotated in `references.py` and shown in the **Formulas** tab of the
UI. The DM acceleration factor in particular is a clearly flagged **estimate**:
calibrate it against your own summaries (`| datamodel ... | tstats` + actual HPAS size).

> **Licensing note**: Splunk training material is copyrighted and marked "do not
> distribute". This project reproduces none of it verbatim: the technical rules are
> reworded and attributed to the public Splunk documentation and the Splunk Validated
> Architectures, where the same values appear.

## Known limitations

- Indexers are assumed to be evenly spread across sites (a real imbalance must be handled manually).
- There is no official ratio for accelerated data model tsidx overhead: the default
  factor is indicative only.
- Specs for management components (CM, deployer, MC, DS) are FIELD starting points;
  Splunk recommends starting from the single-instance spec and adjusting with scale.

## Roadmap

- [x] Splunk Enterprise (single-site & multisite, RF/SF origin·total)
- [x] Architecture recommendation (SVA topology + per-role compute) via questionnaire
- [ ] Support for other SIEMs (generic engine architecture coming)
- [ ] Per-source data profiles (actual compression per sourcetype)
- [ ] License / cost estimation
- [ ] Auto-generated topology diagram
- [ ] Excel export

## Contributing

Contributions are welcome. Please open an issue to discuss an addition
(new SIEM, formula, reference value) before submitting a pull request. The calculation
engine (`sizing_engine.py`) is decoupled from the UI: any new sizing logic must stay
there and be independently testable (see `test_sizing_engine.py`).

## License

Distributed under the **Apache-2.0** license. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
