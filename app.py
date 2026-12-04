"""
app.py
======
Streamlit interface for the distributed Splunk sizing calculator.

PRESENTATION layer only: all business logic lives in sizing_engine.py.
Run with:

    streamlit run app.py

The UI collects the parameters, displays the results (tables + charts),
warnings, recommendations and assumptions, and offers JSON / PDF export.
"""

from __future__ import annotations

import io
import tempfile

import streamlit as st
import pandas as pd
import plotly.graph_objects as go

from sizing_engine import SizingInput, Factor, compute_sizing
from exporters import export_json_str, result_to_dict, export_pdf
import references as R


# ---------------------------------------------------------------------------
st.set_page_config(page_title="Splunk Sizing Calculator", layout="wide",
                   page_icon="📊")


def gb_disp(gb: float) -> str:
    if gb >= 1024:
        return f"{gb / 1024:.2f} TB"
    return f"{gb:.1f} GB"


# ===========================================================================
# SIDEBAR — input parameters
# ===========================================================================
st.sidebar.title("Input parameters")

with st.sidebar:
    st.subheader("Volume & retention")
    vol_unit = st.radio("Volume unit", ["GB/day", "TB/day"],
                        horizontal=True)
    vol_raw = st.number_input(
        f"Ingestion volume ({vol_unit})",
        min_value=0.0, value=1.0 if vol_unit == "TB/day" else 1024.0,
        step=0.1 if vol_unit == "TB/day" else 50.0)
    daily_volume_gb = vol_raw * 1024 if vol_unit == "TB/day" else vol_raw

    retention_days = st.number_input("Total retention (days)",
                                     min_value=1, value=365, step=30)
    hotwarm_retention_days = st.number_input(
        "Hot/warm retention (days)", min_value=1, value=30, step=5,
        help="The rest of the retention rolls to cold.")

    st.subheader("Topology")
    num_sites = st.number_input("Number of sites", min_value=1, value=2, step=1)
    num_indexers = st.number_input("Number of indexers (total)",
                                   min_value=1, value=4, step=1)
    num_search_heads = st.number_input("Number of search heads",
                                       min_value=1, value=3, step=1)

    st.subheader("Replication / Search Factor")
    multisite_factors = num_sites >= 2
    if multisite_factors:
        st.caption("Multisite mode (origin / total)")
        c1, c2 = st.columns(2)
        rf_origin = c1.number_input("RF origin", min_value=1, value=2, step=1)
        rf_total = c2.number_input("RF total", min_value=1, value=3, step=1)
        c3, c4 = st.columns(2)
        sf_origin = c3.number_input("SF origin", min_value=1, value=1, step=1)
        sf_total = c4.number_input("SF total", min_value=1, value=2, step=1)
        rf = Factor(total=int(rf_total), origin=int(rf_origin))
        sf = Factor(total=int(sf_total), origin=int(sf_origin))
    else:
        st.caption("Single-site mode")
        rf_total = st.number_input("Replication Factor (RF)",
                                   min_value=1, value=3, step=1)
        sf_total = st.number_input("Search Factor (SF)",
                                   min_value=1, value=2, step=1)
        rf = Factor(total=int(rf_total))
        sf = Factor(total=int(sf_total))

    st.subheader("Compression & headroom")
    compression_rawdata = st.slider("Rawdata compression", 0.05, 0.50, 0.15,
                                    0.01, help="Splunk default: 15%")
    compression_tsidx = st.slider("tsidx compression", 0.10, 0.60, 0.35,
                                  0.01, help="Splunk default: 35%")
    target_disk_utilisation = st.slider("Target disk utilisation", 0.50, 0.95,
                                        0.80, 0.05)

    st.subheader("Data model acceleration")
    num_accelerated_dm = st.number_input("Accelerated DMs",
                                         min_value=0, value=5, step=1)
    dm_accel_retention_days = st.number_input(
        "Acceleration retention (days)", min_value=1, value=7, step=1)
    dm_accel_factor = st.slider(
        "DM tsidx overhead factor (estimate)", 0.005, 0.10,
        R.DM_ACCEL_FACTOR.value, 0.005,
        help="ESTIMATE (FIELD) — no universal official ratio. "
             "Fraction of daily volume per DM per acceleration day.")

    st.subheader("Load & options")
    concurrent_searches = st.number_input("Estimated concurrent searches",
                                          min_value=1, value=12, step=1)
    use_es = st.checkbox("ES premium app (Enterprise Security)", value=True)
    smartstore_cold = st.checkbox("Cold on SmartStore (S3)", value=False)


# ===========================================================================
# CALCULATION
# ===========================================================================
inp = SizingInput(
    daily_volume_gb=daily_volume_gb,
    retention_days=int(retention_days),
    hotwarm_retention_days=int(hotwarm_retention_days),
    rf=rf, sf=sf,
    num_sites=int(num_sites),
    num_indexers=int(num_indexers),
    num_search_heads=int(num_search_heads),
    compression_rawdata=compression_rawdata,
    compression_tsidx=compression_tsidx,
    target_disk_utilisation=target_disk_utilisation,
    num_accelerated_dm=int(num_accelerated_dm),
    dm_accel_retention_days=int(dm_accel_retention_days),
    dm_accel_factor=dm_accel_factor,
    concurrent_searches=int(concurrent_searches),
    use_es=use_es,
    smartstore_cold=smartstore_cold,
)
res = compute_sizing(inp)
st_res = res.storage


# ===========================================================================
# HEADER & WARNINGS
# ===========================================================================
st.title("📊 Distributed Splunk Sizing Calculator")
st.caption("Multisite • RF/SF origin·total • tiering hot/warm/cold • "
           "data model acceleration • CPU/RAM by role")

errors = [w for w in res.warnings if w.level == "ERROR"]
alerts = [w for w in res.warnings if w.level == "WARNING"]
infos = [w for w in res.warnings if w.level == "INFO"]

if errors:
    for w in errors:
        st.error(f"**[ERROR]** {w.message}")
if alerts:
    for w in alerts:
        st.warning(f"**[WARNING]** {w.message}")
if infos:
    with st.expander(f"ℹ️ {len(infos)} info / recommendation(s)"):
        for w in infos:
            st.info(w.message)


# ===========================================================================
# KPIs
# ===========================================================================
k1, k2, k3, k4 = st.columns(4)
k1.metric("Raw cluster capacity", gb_disp(st_res.raw_capacity_cluster_gb))
k2.metric("Raw / indexer", gb_disp(st_res.raw_capacity_per_indexer_gb))
k3.metric("Hot/warm / indexer", gb_disp(st_res.hotwarm_per_indexer_gb))
k4.metric("Cold / indexer", gb_disp(st_res.cold_per_indexer_gb))


# ===========================================================================
# TABS
# ===========================================================================
tab_stock, tab_tier, tab_hw, tab_archi, tab_form, tab_export = st.tabs(
    ["Storage", "Tiers", "CPU / RAM", "Architecture", "Formulas", "Export"])


# --- STORAGE ---
with tab_stock:
    cL, cR = st.columns([1.1, 1])
    with cL:
        st.subheader("Storage breakdown (cluster, over retention)")
        df_stock = pd.DataFrame([
            ["Rawdata (x RF.total)", gb_disp(st_res.rawdata_cluster_gb)],
            ["tsidx (x SF.total)", gb_disp(st_res.tsidx_cluster_gb)],
            ["Data model accel (HPAS)", gb_disp(st_res.dm_accel_cluster_gb)],
            ["Total data (no headroom)", gb_disp(st_res.data_total_cluster_gb)],
            ["RAW capacity (with headroom)", gb_disp(st_res.raw_capacity_cluster_gb)],
            ["RAW capacity / indexer", gb_disp(st_res.raw_capacity_per_indexer_gb)],
        ], columns=["Item", "Value"])
        st.table(df_stock)

        st.subheader("Per day (cluster)")
        pd_ = st_res.per_day
        df_day = pd.DataFrame([
            ["Rawdata, 1 copy", gb_disp(pd_.rawdata_one_copy_gb)],
            ["tsidx, 1 copy", gb_disp(pd_.tsidx_one_copy_gb)],
            ["Rawdata cluster/day", gb_disp(pd_.rawdata_cluster_gb)],
            ["tsidx cluster/day", gb_disp(pd_.tsidx_cluster_gb)],
            ["Total cluster/day", gb_disp(pd_.total_cluster_gb)],
        ], columns=["Item", "Value"])
        st.table(df_day)

    with cR:
        st.subheader("Storage distribution")
        labels = ["Rawdata", "tsidx", "DM accel"]
        values = [st_res.rawdata_cluster_gb, st_res.tsidx_cluster_gb,
                  st_res.dm_accel_cluster_gb]
        fig = go.Figure(data=[go.Pie(
            labels=labels, values=values, hole=0.45,
            marker=dict(colors=["#11688f", "#5ab0d6", "#f0a202"]))])
        fig.update_layout(margin=dict(t=10, b=10, l=10, r=10), height=300)
        st.plotly_chart(fig, width="stretch")

        # Cumulative projection over retention
        st.subheader("Capacity vs retention projection")
        days = list(range(0, int(retention_days) + 1,
                          max(1, int(retention_days) // 60)))
        per_day_brut = (st_res.data_total_cluster_gb / max(retention_days, 1)
                        / max(target_disk_utilisation, 0.01))
        cum = [d * per_day_brut / 1024 for d in days]  # in TB
        fig2 = go.Figure()
        fig2.add_trace(go.Scatter(x=days, y=cum, fill="tozeroy",
                                  line=dict(color="#11688f"),
                                  name="Raw capacity (TB)"))
        fig2.update_layout(margin=dict(t=10, b=10, l=10, r=10), height=260,
                           xaxis_title="Retention days",
                           yaxis_title="Cumulative raw capacity (TB)")
        st.plotly_chart(fig2, width="stretch")


# --- TIERS ---
with tab_tier:
    st.subheader("Recommendations by tier")
    if res.tiers:
        df_tiers = pd.DataFrame([{
            "Tier": t.name,
            "Retention (d)": t.retention_days,
            "Cluster": gb_disp(t.cluster_gb),
            "/ Indexer": gb_disp(t.per_indexer_gb),
            "Media": t.media,
            "IOPS min": int(t.iops_min),
            "IOPS reco": int(t.iops_reco),
        } for t in res.tiers])
        st.dataframe(df_tiers, width="stretch", hide_index=True)
        for t in res.tiers:
            st.markdown(f"**{t.name}** — {t.note}")

        # Hot/warm vs cold bars per indexer
        fig = go.Figure(data=[go.Bar(
            x=[t.name for t in res.tiers],
            y=[t.per_indexer_gb / 1024 for t in res.tiers],
            marker_color=["#11688f", "#8fc3df"][:len(res.tiers)],
            text=[gb_disp(t.per_indexer_gb) for t in res.tiers],
            textposition="auto")])
        fig.update_layout(margin=dict(t=20, b=10), height=300,
                          yaxis_title="TB / indexer (with headroom)",
                          title="Capacity per tier and per indexer")
        st.plotly_chart(fig, width="stretch")


# --- HARDWARE ---
with tab_hw:
    st.subheader("CPU / RAM sizing by role")
    df_hw = pd.DataFrame([{
        "Role": h.role, "Count": h.count, "vCPU (each)": h.vcpu_each,
        "RAM (each)": f"{h.ram_gb_each} GB", "Source": h.source,
    } for h in res.hardware])
    st.dataframe(df_hw, width="stretch", hide_index=True)
    st.caption("OFFICIAL = Splunk docs (Reference Hardware / ES Performance). "
               "FIELD = rule of thumb, to calibrate.")
    for h in res.hardware:
        with st.expander(f"{h.role} — details"):
            st.write(h.note)
            if h.disk_note:
                st.write(f"**Disk:** {h.disk_note}")


# --- ARCHITECTURE ---
with tab_archi:
    st.subheader("Architecture recommendations")
    for n in res.architecture_notes:
        st.markdown(f"- {n}")


# --- FORMULAS / ASSUMPTIONS ---
with tab_form:
    st.subheader("Calculation formulas & assumptions")
    for k, v in res.assumptions.items():
        st.markdown(f"**{k}** — {v}")
    st.divider()
    st.subheader("Reference values used")
    refs = R.all_references()
    df_ref = pd.DataFrame([{
        "Parameter": name, "Value": ref.value,
        "Source": ref.source, "Note": ref.note,
    } for name, ref in refs.items()])
    st.dataframe(df_ref, width="stretch", hide_index=True)


# --- EXPORT ---
with tab_export:
    st.subheader("Export results")
    json_str = export_json_str(res)
    st.download_button("⬇️ Download JSON", data=json_str,
                       file_name="splunk_sizing.json", mime="application/json")

    if st.button("Generate PDF"):
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
            export_pdf(res, tmp.name)
            tmp.flush()
            with open(tmp.name, "rb") as f:
                pdf_bytes = f.read()
        st.download_button("⬇️ Download PDF", data=pdf_bytes,
                           file_name="splunk_sizing.pdf",
                           mime="application/pdf")
        st.success("PDF generated.")

    with st.expander("JSON preview"):
        st.code(json_str, language="json")
