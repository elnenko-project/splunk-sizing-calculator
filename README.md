# Splunk Sizing Calculator

[![License: Apache 2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](https://opensource.org/licenses/Apache-2.0)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/)

Sizing calculator for **distributed, multisite Splunk** deployments:
indexer storage, hot/warm/cold tiering, data model acceleration, CPU/RAM by role,
configuration warnings, and JSON/PDF export.

## Code layout

| File | Role |
|---|---|
| `references.py` | Splunk constants **tagged by source** (OFFICIAL vs FIELD). Every value can be overridden. |
| `sizing_engine.py` | **Pure calculation engine** (no UI dependency). `SizingInput -> SizingResult`. All formulas are documented at the top of the file. |
| `exporters.py` | **JSON** export (lossless) and **PDF** export (formatted report, reportlab). |
| `app.py` | **Streamlit UI** (presentation only). |
| `test_sizing_engine.py` | Unit tests (pytest). |

The engine and the presentation layer are strictly separated: `sizing_engine.py` can be
reused as-is behind a FastAPI service or a CLI without rewriting anything.

## Install & run

```bash
pip install -r requirements.txt
streamlit run app.py
```

The app opens at http://localhost:8501. Enter the parameters in the sidebar; results
update in real time (Storage, Tiers, CPU/RAM, Architecture, Formulas and Export tabs).

### Tests

```bash
pytest -v
```

### Quick CLI demo (no UI)

```bash
python3 sizing_engine.py
```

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

Every value is annotated in `references.py` and shown in the **Formulas** tab of the
UI. The DM acceleration factor in particular is a clearly flagged **estimate**:
calibrate it against your own summaries (`| datamodel ... | tstats` + actual HPAS size).

## Known limitations

- Indexers are assumed to be evenly spread across sites (a real imbalance must be handled manually).
- There is no official ratio for accelerated data model tsidx overhead: the default
  factor is indicative only.
- Specs for management components (CM, deployer, MC, DS) are FIELD starting points;
  Splunk recommends starting from the single-instance spec and adjusting with scale.

## Roadmap

- [x] Splunk Enterprise (single-site & multisite, RF/SF origin·total)
- [ ] Support for other SIEMs (generic engine architecture coming)
- [ ] Per-source data profiles (actual compression per sourcetype)
- [ ] License / cost estimation
- [ ] Excel export

## Contributing

Contributions are welcome. Please open an issue to discuss an addition
(new SIEM, formula, reference value) before submitting a pull request. The calculation
engine (`sizing_engine.py`) is decoupled from the UI: any new sizing logic must stay
there and be independently testable (see `test_sizing_engine.py`).

## License

Distributed under the **Apache-2.0** license. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
