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
