"""
app.py
======
Streamlit interface for the distributed Splunk sizing calculator.

PRESENTATION layer only: all business logic lives in sizing_engine.py
(storage) and topology_engine.py (architecture recommendation).

    streamlit run app.py

TWO MODES:
  - ASSISTANT mode (guided questionnaire): recommends an SVA topology and
    per-role compute from high-level requirements, then can pre-fill the
    expert mode for detailed storage sizing.
  - EXPERT mode (direct input): direct entry of all storage parameters
    (the original tool).
"""

from __future__ import annotations

import tempfile

import streamlit as st
import pandas as pd
import plotly.graph_objects as go

from sizing_engine import SizingInput, Factor, compute_sizing
from topology_engine import (
    ArchitectureRequirements, recommend_architecture,
)
from exporters import (
    export_json_str, export_pdf,
    export_architecture_json_str, export_architecture_pdf,
)
import references as R


# ---------------------------------------------------------------------------
st.set_page_config(page_title="Splunk Sizing Calculator", layout="wide",
                   page_icon="📊")


def gb_disp(gb: float) -> str:
    if gb >= 1024:
        return f"{gb / 1024:.2f} TB"
    return f"{gb:.1f} GB"


# Shared defaults (can be pre-filled by the assistant via st.session_state).
_DEFAULTS = {
    "daily_volume_gb": 1024.0,
    "retention_days": 365,
    "hotwarm_retention_days": 30,
    "num_sites": 1,
    "num_indexers": 4,
    "num_search_heads": 3,
    "rf_total": 3, "rf_origin": 2,
    "sf_total": 2, "sf_origin": 1,
    "num_accelerated_dm": 0,
    "concurrent_searches": 12,
    "use_es": False,
    "smartstore_cold": False,
}
for k, v in _DEFAULTS.items():
    st.session_state.setdefault(k, v)


# ===========================================================================
# HEADER & MODE SELECTOR
# ===========================================================================
st.title("📊 Distributed Splunk Sizing Calculator")
st.caption("Architecture recommendation (SVA) • compute by role • multisite "
           "RF/SF storage • tiering • data model acceleration • export")

mode = st.radio(
    "Mode",
    ["🧭 Assistant (guided questionnaire)", "🛠️ Expert (direct input)"],
    horizontal=True,
    help="The assistant recommends a topology and compute. The expert mode "
         "computes detailed storage.",
)


# ===========================================================================
# ===========================  ASSISTANT MODE  ==============================
# ===========================================================================
def render_assistant():
    st.subheader("Requirements questionnaire")
    st.caption("Based on Splunk planning criteria (volume, load, HA/DR, "
               "sites, premium apps). Reworded from the Splunk Validated "
               "Architectures principles.")

    c1, c2, c3 = st.columns(3)
    with c1:
        st.markdown("**Volume & load**")
        vol_unit = st.radio("Unit", ["GB/day", "TB/day"], horizontal=True,
                            key="aw_unit")
        vol_raw = st.number_input(
            f"Ingestion volume ({vol_unit})", min_value=0.0,
            value=0.5 if vol_unit == "TB/day" else 500.0,
            step=0.1 if vol_unit == "TB/day" else 50.0, key="aw_vol")
        daily_volume_gb = vol_raw * 1024 if vol_unit == "TB/day" else vol_raw
        total_users = st.number_input("Total users", min_value=1,
                                      value=10, step=1, key="aw_users")
        concurrent_searches = st.number_input(
            "Estimated concurrent searches", min_value=1, value=8, step=1,
            key="aw_conc")
        scheduled_searches = st.number_input(
            "Scheduled searches", min_value=0, value=20, step=5,
            key="aw_sched")

    with c2:
        st.markdown("**High availability / DR**")
        needs_ha_indexing = st.checkbox(
            "Data HA / redundancy (indexer cluster)", value=True,
            key="aw_hai",
            help="Bucket replication (RF/SF), Cluster Manager.")
        needs_ha_search = st.checkbox(
            "Search-side HA (Search Head Cluster)", value=False,
            key="aw_has")
        needs_dr_multisite = st.checkbox(
            "Multi-site DR (multisite cluster)", value=False, key="aw_dr")
        num_sites = st.number_input("Number of sites", min_value=1, value=1,
                                    step=1, key="aw_sites")

    with c3:
        st.markdown("**Usage & infra**")
        use_es = st.checkbox("Enterprise Security (ES)", value=False,
                            key="aw_es")
        use_itsi = st.checkbox("IT Service Intelligence (ITSI)", value=False,
                              key="aw_itsi")
        num_accelerated_dm = st.number_input(
            "Accelerated data models", min_value=0, value=0, step=1,
            key="aw_dm")
        virtualized = st.checkbox("Virtualised deployment", value=False,
                                 key="aw_virt")
        smartstore = st.checkbox("SmartStore (cold on S3)", value=False,
                                key="aw_ss")

    st.markdown("**SH / indexer sizing method**")
    sizing_mode_label = st.radio(
        "How to compute the number of SH and indexers?",
        ["Both (table + calculation, most conservative)",
         "Reference table (course 9.x / SVA)",
         "Parametric calculation (volume/load rules)"],
        key="aw_szmode",
        help="The table is bounded at 3 TB / 48 users; beyond that, the "
             "parametric calculation automatically takes over.")
    sizing_mode = {
        "Both (table + calculation, most conservative)": "both",
        "Reference table (course 9.x / SVA)": "lookup",
        "Parametric calculation (volume/load rules)": "parametric",
    }[sizing_mode_label]

    req = ArchitectureRequirements(
        daily_volume_gb=daily_volume_gb,
        total_users=int(total_users),
        concurrent_searches=int(concurrent_searches),
        scheduled_searches=int(scheduled_searches),
        needs_ha_indexing=needs_ha_indexing,
        needs_ha_search=needs_ha_search,
        needs_dr_multisite=needs_dr_multisite,
        num_sites=int(num_sites),
        use_es=use_es, use_itsi=use_itsi,
        num_accelerated_dm=int(num_accelerated_dm),
        virtualized=virtualized, smartstore=smartstore,
        sizing_mode=sizing_mode,
    )
    arch = recommend_architecture(req)

    st.divider()

    # --- Result: topology ---
    topo = arch.topology
    st.subheader(f"Recommended topology: {topo.code} — {topo.name}")
    for r in topo.rationale:
        st.markdown(f"- {r}")

    # Key badges
    b1, b2, b3, b4 = st.columns(4)
    b1.metric("Indexers", arch.sizing.chosen_idx)
    b2.metric("Search heads",
              arch.sizing.chosen_sh if arch.sizing.chosen_sh else "— (combined)")
    b3.metric("Suggested RF / SF",
              f"{arch.suggested_rf} / {arch.suggested_sf}")
    b4.metric("Sites", req.num_sites)

    # --- Lookup vs parametric comparison ---
    with st.expander("SH / indexer sizing: table vs calculation",
                     expanded=True):
        s = arch.sizing
        df_cmp = pd.DataFrame([
            ["Reference table (slide 64 / SVA)",
             "— (out of bounds)" if not s.lookup_in_bounds else s.lookup_sh,
             "— (out of bounds)" if not s.lookup_in_bounds else s.lookup_idx],
            ["Parametric calculation", s.param_sh, s.param_idx],
            ["CHOSEN", s.chosen_sh, s.chosen_idx],
        ], columns=["Method", "Search heads", "Indexers"])
        st.table(df_cmp)
        st.caption(f"Chosen method: {s.chosen_method}")
        if s.discrepancy_note:
            st.warning(s.discrepancy_note)

    # --- Components ---
    st.subheader("Components & compute sizing")
    df_comp = pd.DataFrame([{
        "Role": c.role, "Count": c.count,
        "vCPU (each)": c.vcpu_each, "RAM (each)": f"{c.ram_gb_each} GB",
        "Source": c.source,
    } for c in arch.components])
    st.dataframe(df_comp, width="stretch", hide_index=True)

    # Total compute
    tot_vcpu = sum(c.count * c.vcpu_each for c in arch.components)
    tot_ram = sum(c.count * c.ram_gb_each for c in arch.components)
    tot_hosts = sum(c.count for c in arch.components)
    m1, m2, m3 = st.columns(3)
    m1.metric("Total hosts", tot_hosts)
    m2.metric("Total vCPU", tot_vcpu)
    m3.metric("Total RAM", f"{tot_ram} GB")

    for c in arch.components:
        with st.expander(f"{c.count}x {c.role} — details"):
            st.write(c.rationale)
            if c.disk_note:
                st.write(f"**Disk:** {c.disk_note}")

    # vCPU-per-role bar chart
    fig = go.Figure(data=[go.Bar(
        x=[c.role for c in arch.components],
        y=[c.count * c.vcpu_each for c in arch.components],
        marker_color="#11688f",
        text=[f"{c.count}x" for c in arch.components],
        textposition="auto")])
    fig.update_layout(margin=dict(t=20, b=60), height=320,
                      yaxis_title="Total vCPU per role",
                      xaxis_tickangle=-30)
    st.plotly_chart(fig, width="stretch")

    # --- Network ---
    st.subheader("Network constraints")
    for n in arch.network.notes:
        st.markdown(f"- {n}")

    # --- Warnings ---
    if arch.warnings:
        st.subheader("Alerts & checks")
        for w in arch.warnings:
            st.warning(w)

    # --- Notes ---
    with st.expander("Recommendation notes"):
        for n in arch.notes:
            st.markdown(f"- {n}")

    # --- Architecture export ---
    st.divider()
    st.subheader("Export the recommendation")
    ec1, ec2 = st.columns(2)
    with ec1:
        st.download_button(
            "⬇️ Architecture JSON",
            data=export_architecture_json_str(arch),
            file_name="splunk_architecture.json", mime="application/json")
    with ec2:
        if st.button("Generate architecture PDF"):
            with tempfile.NamedTemporaryFile(suffix=".pdf",
                                             delete=False) as tmp:
                export_architecture_pdf(arch, tmp.name)
                tmp.flush()
                with open(tmp.name, "rb") as f:
                    pdf_bytes = f.read()
            st.download_button("⬇️ Download the PDF", data=pdf_bytes,
                               file_name="splunk_architecture.pdf",
                               mime="application/pdf")
            st.success("Architecture PDF generated.")

    # --- Bridge to expert mode (storage) ---
    st.divider()
    st.subheader("Next step: storage sizing")
    st.caption("Carry this architecture into the expert mode to compute "
               "detailed storage (tiering, retention, DM).")
    cc1, cc2 = st.columns([1, 2])
    with cc1:
        retention_days = st.number_input(
            "Total retention (days)", min_value=1, value=365, step=30,
            key="aw_ret")
        hotwarm_days = st.number_input(
            "Hot/warm retention (days)", min_value=1, value=30, step=5,
            key="aw_hw")
    with cc2:
        st.write("")
        st.write("")
        if st.button("➡️ Apply to storage sizing (expert mode)",
                     type="primary"):
            st.session_state["daily_volume_gb"] = daily_volume_gb
            st.session_state["retention_days"] = int(retention_days)
            st.session_state["hotwarm_retention_days"] = int(hotwarm_days)
            st.session_state["num_sites"] = req.num_sites
            st.session_state["num_indexers"] = arch.sizing.chosen_idx
            st.session_state["num_search_heads"] = max(arch.sizing.chosen_sh, 1)
            st.session_state["rf_total"] = arch.suggested_rf
            st.session_state["sf_total"] = arch.suggested_sf
            st.session_state["rf_origin"] = arch.suggested_rf_origin or 2
            st.session_state["sf_origin"] = arch.suggested_sf_origin or 1
            st.session_state["num_accelerated_dm"] = req.num_accelerated_dm
            st.session_state["concurrent_searches"] = req.concurrent_searches
            st.session_state["use_es"] = req.use_es
            st.session_state["smartstore_cold"] = req.smartstore
            st.success(
                "Architecture applied. Switch to Expert mode (top) to see "
                "the pre-filled storage sizing.")


# ===========================================================================
# ============================  EXPERT MODE  ================================
# ===========================================================================
def render_expert():
    st.sidebar.title("Storage parameters")
    ss = st.session_state

    with st.sidebar:
        st.subheader("Volume & retention")
        vol_unit = st.radio("Volume unit", ["GB/day", "TB/day"],
                            horizontal=True, key="ex_unit")
        _vol_default = (ss["daily_volume_gb"] / 1024 if vol_unit == "TB/day"
                        else ss["daily_volume_gb"])
        vol_raw = st.number_input(
            f"Ingestion volume ({vol_unit})", min_value=0.0,
            value=float(_vol_default),
            step=0.1 if vol_unit == "TB/day" else 50.0, key="ex_vol")
        daily_volume_gb = vol_raw * 1024 if vol_unit == "TB/day" else vol_raw

        retention_days = st.number_input(
            "Total retention (days)", min_value=1,
            value=int(ss["retention_days"]), step=30, key="ex_ret")
        hotwarm_retention_days = st.number_input(
            "Hot/warm retention (days)", min_value=1,
            value=int(ss["hotwarm_retention_days"]), step=5, key="ex_hw",
            help="The rest of the retention rolls to cold.")

        st.subheader("Topology")
        num_sites = st.number_input("Number of sites", min_value=1,
                                    value=int(ss["num_sites"]), step=1,
                                    key="ex_sites")
        num_indexers = st.number_input("Number of indexers (total)",
                                       min_value=1,
                                       value=int(ss["num_indexers"]), step=1,
                                       key="ex_idx")
        num_search_heads = st.number_input("Number of search heads",
                                           min_value=1,
                                           value=int(ss["num_search_heads"]),
                                           step=1, key="ex_sh")

        st.subheader("Replication / Search Factor")
        multisite_factors = num_sites >= 2
        if multisite_factors:
            st.caption("Multisite mode (origin / total)")
            c1, c2 = st.columns(2)
            rf_origin = c1.number_input("RF origin", min_value=1,
                                        value=int(ss["rf_origin"]), step=1,
                                        key="ex_rfo")
            rf_total = c2.number_input("RF total", min_value=1,
                                       value=int(ss["rf_total"]), step=1,
                                       key="ex_rft")
            c3, c4 = st.columns(2)
            sf_origin = c3.number_input("SF origin", min_value=1,
                                        value=int(ss["sf_origin"]), step=1,
                                        key="ex_sfo")
            sf_total = c4.number_input("SF total", min_value=1,
                                       value=int(ss["sf_total"]), step=1,
                                       key="ex_sft")
            rf = Factor(total=int(rf_total), origin=int(rf_origin))
            sf = Factor(total=int(sf_total), origin=int(sf_origin))
        else:
            st.caption("Single-site mode")
            rf_total = st.number_input("Replication Factor (RF)", min_value=1,
                                       value=int(ss["rf_total"]), step=1,
                                       key="ex_rf1")
            sf_total = st.number_input("Search Factor (SF)", min_value=1,
                                       value=int(ss["sf_total"]), step=1,
                                       key="ex_sf1")
            rf = Factor(total=int(rf_total))
            sf = Factor(total=int(sf_total))

        st.subheader("Compression & headroom")
        compression_rawdata = st.slider("Rawdata compression", 0.05, 0.50,
                                        0.15, 0.01, help="Splunk default: 15%",
                                        key="ex_craw")
        compression_tsidx = st.slider("tsidx compression", 0.10, 0.60, 0.35,
                                      0.01, help="Splunk default: 35%",
                                      key="ex_ctsidx")
        target_disk_utilisation = st.slider("Target disk utilisation", 0.50,
                                            0.95, 0.80, 0.05, key="ex_util")

        st.subheader("Data model acceleration")
        num_accelerated_dm = st.number_input(
            "Accelerated DMs", min_value=0,
            value=int(ss["num_accelerated_dm"]), step=1, key="ex_dm")
        dm_accel_retention_days = st.number_input(
            "Acceleration retention (days)", min_value=1, value=7, step=1,
            key="ex_dmret")
        dm_accel_factor = st.slider(
            "DM tsidx overhead factor (estimate)", 0.005, 0.10,
            R.DM_ACCEL_FACTOR.value, 0.005, key="ex_dmf",
            help="ESTIMATE (FIELD) — no universal official ratio.")

        st.subheader("Load & options")
        concurrent_searches = st.number_input(
            "Estimated concurrent searches", min_value=1,
            value=int(ss["concurrent_searches"]), step=1, key="ex_conc")
        use_es = st.checkbox("ES premium app (Enterprise Security)",
                            value=bool(ss["use_es"]), key="ex_es")
        smartstore_cold = st.checkbox("Cold on SmartStore (S3)",
                                     value=bool(ss["smartstore_cold"]),
                                     key="ex_ss")

    # --- Calculation ---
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
        use_es=use_es, smartstore_cold=smartstore_cold,
    )
    res = compute_sizing(inp)
    st_res = res.storage

    # --- Warnings ---
    errors = [w for w in res.warnings if w.level == "ERROR"]
    alerts = [w for w in res.warnings if w.level == "WARNING"]
    infos = [w for w in res.warnings if w.level == "INFO"]
    for w in errors:
        st.error(f"**[ERROR]** {w.message}")
    for w in alerts:
        st.warning(f"**[WARNING]** {w.message}")
    if infos:
        with st.expander(f"ℹ️ {len(infos)} info / recommendation(s)"):
            for w in infos:
                st.info(w.message)

    # --- KPIs ---
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Raw cluster capacity", gb_disp(st_res.raw_capacity_cluster_gb))
    k2.metric("Raw / indexer", gb_disp(st_res.raw_capacity_per_indexer_gb))
    k3.metric("Hot/warm / indexer", gb_disp(st_res.hotwarm_per_indexer_gb))
    k4.metric("Cold / indexer", gb_disp(st_res.cold_per_indexer_gb))

    # --- Tabs ---
    (tab_stock, tab_tier, tab_hw, tab_archi,
     tab_form, tab_export) = st.tabs(
        ["Storage", "Tiers", "CPU / RAM", "Architecture", "Formulas",
         "Export"])

    with tab_stock:
        cL, cR = st.columns([1.1, 1])
        with cL:
            st.subheader("Storage breakdown (cluster, over retention)")
            st.table(pd.DataFrame([
                ["Rawdata (x RF.total)", gb_disp(st_res.rawdata_cluster_gb)],
                ["tsidx (x SF.total)", gb_disp(st_res.tsidx_cluster_gb)],
                ["Data model accel (HPAS)",
                 gb_disp(st_res.dm_accel_cluster_gb)],
                ["Total data (no headroom)",
                 gb_disp(st_res.data_total_cluster_gb)],
                ["RAW capacity (with headroom)",
                 gb_disp(st_res.raw_capacity_cluster_gb)],
                ["RAW capacity / indexer",
                 gb_disp(st_res.raw_capacity_per_indexer_gb)],
            ], columns=["Item", "Value"]))

            st.subheader("Per day (cluster)")
            pd_ = st_res.per_day
            st.table(pd.DataFrame([
                ["Rawdata, 1 copy", gb_disp(pd_.rawdata_one_copy_gb)],
                ["tsidx, 1 copy", gb_disp(pd_.tsidx_one_copy_gb)],
                ["Rawdata cluster/day", gb_disp(pd_.rawdata_cluster_gb)],
                ["tsidx cluster/day", gb_disp(pd_.tsidx_cluster_gb)],
                ["Total cluster/day", gb_disp(pd_.total_cluster_gb)],
            ], columns=["Item", "Value"]))

        with cR:
            st.subheader("Storage distribution")
            fig = go.Figure(data=[go.Pie(
                labels=["Rawdata", "tsidx", "DM accel"],
                values=[st_res.rawdata_cluster_gb, st_res.tsidx_cluster_gb,
                        st_res.dm_accel_cluster_gb],
                hole=0.45,
                marker=dict(colors=["#11688f", "#5ab0d6", "#f0a202"]))])
            fig.update_layout(margin=dict(t=10, b=10, l=10, r=10), height=300)
            st.plotly_chart(fig, width="stretch")

            st.subheader("Capacity vs retention projection")
            days = list(range(0, int(retention_days) + 1,
                              max(1, int(retention_days) // 60)))
            per_day_brut = (st_res.data_total_cluster_gb
                            / max(retention_days, 1)
                            / max(target_disk_utilisation, 0.01))
            cum = [d * per_day_brut / 1024 for d in days]
            fig2 = go.Figure()
            fig2.add_trace(go.Scatter(x=days, y=cum, fill="tozeroy",
                                      line=dict(color="#11688f"),
                                      name="Raw capacity (TB)"))
            fig2.update_layout(margin=dict(t=10, b=10, l=10, r=10), height=260,
                               xaxis_title="Retention days",
                               yaxis_title="Cumulative raw capacity (TB)")
            st.plotly_chart(fig2, width="stretch")

    with tab_tier:
        st.subheader("Recommendations by tier")
        if res.tiers:
            st.dataframe(pd.DataFrame([{
                "Tier": t.name, "Retention (d)": t.retention_days,
                "Cluster": gb_disp(t.cluster_gb),
                "/ Indexer": gb_disp(t.per_indexer_gb),
                "Media": t.media, "IOPS min": int(t.iops_min),
                "IOPS reco": int(t.iops_reco),
            } for t in res.tiers]), width="stretch", hide_index=True)
            for t in res.tiers:
                st.markdown(f"**{t.name}** — {t.note}")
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

    with tab_hw:
        st.subheader("CPU / RAM sizing by role")
        st.dataframe(pd.DataFrame([{
            "Role": h.role, "Count": h.count, "vCPU (each)": h.vcpu_each,
            "RAM (each)": f"{h.ram_gb_each} GB", "Source": h.source,
        } for h in res.hardware]), width="stretch", hide_index=True)
        st.caption("OFFICIAL = Splunk docs. FIELD = rule of thumb, to "
                   "calibrate.")
        for h in res.hardware:
            with st.expander(f"{h.role} — details"):
                st.write(h.note)
                if h.disk_note:
                    st.write(f"**Disk:** {h.disk_note}")

    with tab_archi:
        st.subheader("Architecture recommendations")
        for n in res.architecture_notes:
            st.markdown(f"- {n}")

    with tab_form:
        st.subheader("Calculation formulas & assumptions")
        for k, v in res.assumptions.items():
            st.markdown(f"**{k}** — {v}")
        st.divider()
        st.subheader("Reference values used")
        st.dataframe(pd.DataFrame([{
            "Parameter": name, "Value": ref.value,
            "Source": ref.source, "Note": ref.note,
        } for name, ref in R.all_references().items()]),
            width="stretch", hide_index=True)

    with tab_export:
        st.subheader("Export results")
        json_str = export_json_str(res)
        st.download_button("⬇️ Download JSON", data=json_str,
                           file_name="splunk_sizing.json",
                           mime="application/json")
        if st.button("Generate PDF"):
            with tempfile.NamedTemporaryFile(suffix=".pdf",
                                             delete=False) as tmp:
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


# ===========================================================================
# ROUTING
# ===========================================================================
if mode.startswith("🧭"):
    render_assistant()
else:
    render_expert()
