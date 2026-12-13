"""
exporters.py
============
Export of sizing results to JSON and PDF.

- JSON: complete, faithful serialisation of the SizingResult (machine-readable).
- PDF : formatted report (reportlab/Platypus) with tables and notes.

No Streamlit dependency: reusable from a CLI / API.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime
from typing import Any, Dict

from sizing_engine import SizingResult, SizingInput, Factor


# ===========================================================================
# JSON
# ===========================================================================
def _factor_to_dict(f: Factor) -> Dict[str, Any]:
    return {"total": f.total, "origin": f.origin, "repr": str(f)}


def result_to_dict(res: SizingResult) -> Dict[str, Any]:
    """Convert a SizingResult into a serialisable dict (Factor handled separately)."""
    inp = res.inp
    d = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "input": {
            **{k: v for k, v in asdict(inp).items() if k not in ("rf", "sf")},
            "rf": _factor_to_dict(inp.rf),
            "sf": _factor_to_dict(inp.sf),
        },
        "storage": asdict(res.storage),
        "tiers": [asdict(t) for t in res.tiers],
        "hardware": [asdict(h) for h in res.hardware],
        "warnings": [asdict(w) for w in res.warnings],
        "architecture_notes": res.architecture_notes,
        "assumptions": res.assumptions,
    }
    return d


def export_json(res: SizingResult, path: str) -> str:
    d = result_to_dict(res)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=2, ensure_ascii=False)
    return path


def export_json_str(res: SizingResult) -> str:
    return json.dumps(result_to_dict(res), indent=2, ensure_ascii=False)


# ===========================================================================
# PDF (reportlab / Platypus)
# ===========================================================================
def export_pdf(res: SizingResult, path: str) -> str:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import cm
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.platypus import (
        SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak,
    )

    def gb_tb(gb: float) -> str:
        """Display in TB if >= 1024 GB, otherwise in GB."""
        if gb >= 1024:
            return f"{gb / 1024:.2f} TB"
        return f"{gb:.1f} GB"

    def esc(s: str) -> str:
        """Escape XML special characters for reportlab Paragraph."""
        return (str(s).replace("&", "&amp;")
                .replace("<", "&lt;").replace(">", "&gt;"))

    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(
        "H1c", parent=styles["Heading1"], textColor=colors.HexColor("#0b3d59"),
        spaceAfter=6,
    ))
    styles.add(ParagraphStyle(
        "H2c", parent=styles["Heading2"], textColor=colors.HexColor("#11688f"),
        spaceBefore=10, spaceAfter=4,
    ))
    small = ParagraphStyle("small", parent=styles["Normal"], fontSize=8,
                           textColor=colors.HexColor("#555555"))
    note_style = ParagraphStyle("note", parent=styles["Normal"], fontSize=9,
                                leading=12)

    doc = SimpleDocTemplate(
        path, pagesize=A4,
        leftMargin=1.6 * cm, rightMargin=1.6 * cm,
        topMargin=1.6 * cm, bottomMargin=1.6 * cm,
        title="Splunk Sizing",
    )
    story = []
    inp = res.inp
    st = res.storage

    # --- Title ---
    story.append(Paragraph("Distributed Splunk Infrastructure Sizing", styles["H1c"]))
    story.append(Paragraph(
        f"Generated on {datetime.now().strftime('%Y-%m-%d at %H:%M')}", small))
    story.append(Spacer(1, 8))

    # --- Input parameters ---
    story.append(Paragraph("Input parameters", styles["H2c"]))
    site_mode = "Single-site" if inp.num_sites == 1 else f"Multisite ({inp.num_sites} sites)"
    in_rows = [
        ["Daily volume", gb_tb(inp.daily_volume_gb) + "/day"],
        ["Total retention", f"{inp.retention_days} days"],
        ["Hot/warm retention", f"{inp.hotwarm_retention_days} days"],
        ["Topology", site_mode],
        ["Replication Factor (RF)", str(inp.rf)],
        ["Search Factor (SF)", str(inp.sf)],
        ["Indexers", str(inp.num_indexers)],
        ["Search heads", str(inp.num_search_heads)],
        ["Compression rawdata / tsidx",
         f"{inp.compression_rawdata:.0%} / {inp.compression_tsidx:.0%}"],
        ["Target disk utilisation", f"{inp.target_disk_utilisation:.0%}"],
        ["Accelerated data models", str(inp.num_accelerated_dm)],
        ["Concurrent searches", str(inp.concurrent_searches)],
        ["ES premium app", "Yes" if inp.use_es else "No"],
        ["Cold on SmartStore", "Yes" if inp.smartstore_cold else "No"],
    ]
    t = Table(in_rows, colWidths=[6 * cm, 11 * cm])
    t.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("TEXTCOLOR", (0, 0), (0, -1), colors.HexColor("#0b3d59")),
        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
        ("ROWBACKGROUNDS", (0, 0), (-1, -1),
         [colors.white, colors.HexColor("#f2f7fa")]),
        ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#dddddd")),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
    ]))
    story.append(t)

    # --- Storage ---
    story.append(Paragraph("Storage", styles["H2c"]))
    stor_rows = [
        ["Item", "Cluster (over retention)"],
        ["Rawdata (x RF.total)", gb_tb(st.rawdata_cluster_gb)],
        ["tsidx (x SF.total)", gb_tb(st.tsidx_cluster_gb)],
        ["Data model accel (HPAS)", gb_tb(st.dm_accel_cluster_gb)],
        ["Total data (no headroom)", gb_tb(st.data_total_cluster_gb)],
        ["RAW cluster capacity (with headroom)", gb_tb(st.raw_capacity_cluster_gb)],
        ["RAW capacity / indexer", gb_tb(st.raw_capacity_per_indexer_gb)],
    ]
    t2 = Table(stor_rows, colWidths=[10 * cm, 7 * cm])
    t2.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#11688f")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTNAME", (0, 5), (-1, 6), "Helvetica-Bold"),
        ("BACKGROUND", (0, 5), (-1, 6), colors.HexColor("#eaf3f8")),
        ("ROWBACKGROUNDS", (0, 1), (-1, 4),
         [colors.white, colors.HexColor("#f2f7fa")]),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cccccc")),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.append(t2)

    # --- Tiering ---
    story.append(Paragraph("Breakdown by tier", styles["H2c"]))
    tier_rows = [["Tier", "Retention", "Cluster", "/Indexer", "Media", "IOPS min/reco"]]
    for tr in res.tiers:
        tier_rows.append([
            tr.name, f"{tr.retention_days} d",
            gb_tb(tr.cluster_gb), gb_tb(tr.per_indexer_gb),
            tr.media, f"{tr.iops_min:.0f} / {tr.iops_reco:.0f}",
        ])
    t3 = Table(tier_rows, colWidths=[3.2*cm, 2*cm, 3*cm, 3*cm, 3.3*cm, 2.5*cm])
    t3.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#11688f")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1),
         [colors.white, colors.HexColor("#f2f7fa")]),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cccccc")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.append(t3)

    # --- Hardware ---
    story.append(Paragraph("CPU / RAM sizing by role", styles["H2c"]))
    hw_rows = [["Role", "Count", "vCPU", "RAM", "Source"]]
    for h in res.hardware:
        hw_rows.append([h.role, str(h.count), str(h.vcpu_each),
                        f"{h.ram_gb_each} GB", h.source])
    t4 = Table(hw_rows, colWidths=[6*cm, 1.5*cm, 2*cm, 2.5*cm, 5*cm])
    t4.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#11688f")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1),
         [colors.white, colors.HexColor("#f2f7fa")]),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cccccc")),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.append(t4)
    story.append(Paragraph(
        "OFFICIAL source = Splunk docs (Reference Hardware / ES Performance). "
        "FIELD source = widely accepted rule of thumb, to calibrate.",
        small))

    story.append(PageBreak())

    # --- Warnings ---
    if res.warnings:
        story.append(Paragraph("Warnings & checks", styles["H2c"]))
        color_map = {"ERROR": "#b00020", "WARNING": "#c77700", "INFO": "#11688f"}
        for w in res.warnings:
            c = color_map.get(w.level, "#333333")
            story.append(Paragraph(
                f'<font color="{c}"><b>[{w.level}]</b></font> {esc(w.message)}',
                note_style))
            story.append(Spacer(1, 3))

    # --- Architecture notes ---
    story.append(Paragraph("Architecture recommendations", styles["H2c"]))
    for n in res.architecture_notes:
        story.append(Paragraph(f"&bull; {esc(n)}", note_style))
        story.append(Spacer(1, 3))

    # --- Assumptions / formulas ---
    story.append(Paragraph("Calculation assumptions & formulas", styles["H2c"]))
    for k, v in res.assumptions.items():
        story.append(Paragraph(f"<b>{esc(k)}</b> : {esc(v)}", small))
        story.append(Spacer(1, 2))

    doc.build(story)
    return path


# ===========================================================================
# ARCHITECTURE RECOMMENDATION EXPORT (topology_engine)
# ===========================================================================
def architecture_to_dict(arch) -> Dict[str, Any]:
    """Serialise an ArchitectureResult (topology_engine) to a JSON dict."""
    from dataclasses import asdict as _asdict
    req = arch.req
    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "requirements": _asdict(req),
        "topology": _asdict(arch.topology),
        "sizing": _asdict(arch.sizing),
        "components": [_asdict(c) for c in arch.components],
        "network": _asdict(arch.network),
        "warnings": arch.warnings,
        "notes": arch.notes,
        "suggested_rf": arch.suggested_rf,
        "suggested_sf": arch.suggested_sf,
        "suggested_rf_origin": arch.suggested_rf_origin,
        "suggested_sf_origin": arch.suggested_sf_origin,
    }


def export_architecture_json_str(arch) -> str:
    return json.dumps(architecture_to_dict(arch), indent=2, ensure_ascii=False)


def export_architecture_json(arch, path: str) -> str:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(architecture_to_dict(arch), f, indent=2, ensure_ascii=False)
    return path


def export_architecture_pdf(arch, path: str) -> str:
    """PDF report of the architecture recommendation."""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import cm
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.platypus import (
        SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak,
    )

    def esc(s: str) -> str:
        return (str(s).replace("&", "&amp;")
                .replace("<", "&lt;").replace(">", "&gt;"))

    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(
        "AH1", parent=styles["Heading1"],
        textColor=colors.HexColor("#0b3d59"), spaceAfter=6))
    styles.add(ParagraphStyle(
        "AH2", parent=styles["Heading2"],
        textColor=colors.HexColor("#11688f"), spaceBefore=10, spaceAfter=4))
    small = ParagraphStyle("asmall", parent=styles["Normal"], fontSize=8,
                           textColor=colors.HexColor("#555555"))
    note = ParagraphStyle("anote", parent=styles["Normal"], fontSize=9,
                          leading=12)

    doc = SimpleDocTemplate(path, pagesize=A4,
                            leftMargin=1.6*cm, rightMargin=1.6*cm,
                            topMargin=1.6*cm, bottomMargin=1.6*cm,
                            title="Splunk architecture recommendation")
    story = []
    req, topo, sz = arch.req, arch.topology, arch.sizing

    story.append(Paragraph("Splunk architecture recommendation", styles["AH1"]))
    story.append(Paragraph(
        f"Generated on {datetime.now().strftime('%Y-%m-%d at %H:%M')}", small))
    story.append(Spacer(1, 8))

    # Topology
    story.append(Paragraph(
        f"Recommended topology: {esc(topo.code)} - {esc(topo.name)}",
        styles["AH2"]))
    for r in topo.rationale:
        story.append(Paragraph(f"&bull; {esc(r)}", note))
        story.append(Spacer(1, 2))

    # Requirements
    story.append(Paragraph("Requirements", styles["AH2"]))
    vol = req.daily_volume_gb
    vol_disp = f"{vol/1024:.2f} TB/day" if vol >= 1024 else f"{vol:.0f} GB/day"
    req_rows = [
        ["Daily volume", vol_disp],
        ["Total users", str(req.total_users)],
        ["Concurrent searches", str(req.concurrent_searches)],
        ["Indexing HA", "Yes" if req.needs_ha_indexing else "No"],
        ["Search HA (SHC)", "Yes" if req.needs_ha_search else "No"],
        ["Multisite DR", "Yes" if req.needs_dr_multisite else "No"],
        ["Number of sites", str(req.num_sites)],
        ["Enterprise Security", "Yes" if req.use_es else "No"],
        ["ITSI", "Yes" if req.use_itsi else "No"],
        ["Virtualised", "Yes" if req.virtualized else "No"],
        ["SmartStore", "Yes" if req.smartstore else "No"],
    ]
    t = Table(req_rows, colWidths=[6*cm, 11*cm])
    t.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
        ("TEXTCOLOR", (0, 0), (0, -1), colors.HexColor("#0b3d59")),
        ("ROWBACKGROUNDS", (0, 0), (-1, -1),
         [colors.white, colors.HexColor("#f2f7fa")]),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
    ]))
    story.append(t)

    # Sizing comparison
    story.append(Paragraph("SH / indexer sizing", styles["AH2"]))
    lk_sh = "-" if not sz.lookup_in_bounds else sz.lookup_sh
    lk_idx = "-" if not sz.lookup_in_bounds else sz.lookup_idx
    sz_rows = [
        ["Method", "Search heads", "Indexers"],
        ["Reference table (SVA)", str(lk_sh), str(lk_idx)],
        ["Parametric calculation", str(sz.param_sh), str(sz.param_idx)],
        ["CHOSEN", str(sz.chosen_sh), str(sz.chosen_idx)],
    ]
    t2 = Table(sz_rows, colWidths=[9*cm, 4*cm, 4*cm])
    t2.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#11688f")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTNAME", (0, 3), (-1, 3), "Helvetica-Bold"),
        ("BACKGROUND", (0, 3), (-1, 3), colors.HexColor("#eaf3f8")),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cccccc")),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.append(t2)
    story.append(Paragraph(f"Chosen method: {esc(sz.chosen_method)}", small))

    # Components
    story.append(Paragraph("Components & compute", styles["AH2"]))
    comp_rows = [["Role", "Count", "vCPU", "RAM", "Source"]]
    for c in arch.components:
        comp_rows.append([c.role, str(c.count), str(c.vcpu_each),
                          f"{c.ram_gb_each} GB", c.source])
    t3 = Table(comp_rows, colWidths=[6*cm, 1.5*cm, 2*cm, 2.5*cm, 5*cm])
    t3.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#11688f")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1),
         [colors.white, colors.HexColor("#f2f7fa")]),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cccccc")),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.append(t3)
    tot_vcpu = sum(c.count * c.vcpu_each for c in arch.components)
    tot_ram = sum(c.count * c.ram_gb_each for c in arch.components)
    tot_hosts = sum(c.count for c in arch.components)
    story.append(Paragraph(
        f"Total: {tot_hosts} hosts, {tot_vcpu} vCPU, {tot_ram} GB RAM.", small))

    story.append(PageBreak())

    # Network
    story.append(Paragraph("Network constraints", styles["AH2"]))
    for n in arch.network.notes:
        story.append(Paragraph(f"&bull; {esc(n)}", note))
        story.append(Spacer(1, 2))

    # Warnings
    if arch.warnings:
        story.append(Paragraph("Alerts & checks", styles["AH2"]))
        for w in arch.warnings:
            story.append(Paragraph(
                f'<font color="#c77700"><b>[ALERT]</b></font> {esc(w)}', note))
            story.append(Spacer(1, 3))

    # Notes
    story.append(Paragraph("Notes", styles["AH2"]))
    for n in arch.notes:
        story.append(Paragraph(f"&bull; {esc(n)}", note))
        story.append(Spacer(1, 2))

    story.append(Spacer(1, 10))
    story.append(Paragraph(
        "Sources: public Splunk documentation (Capacity Planning, Reference "
        "Hardware, Managing Indexers and Clusters, Splunk Validated "
        "Architectures) and annotated field rules. Indicative values to be "
        "cross-checked against a test on real data.", small))

    doc.build(story)
    return path
