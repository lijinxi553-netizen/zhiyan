"""报告导出：Markdown → Word(.docx) / PDF。纯本地生成，无外部依赖。"""
from __future__ import annotations

import re
from pathlib import Path

from ..config import EXPORT_DIR

CJK_FONT = "微软雅黑"


# --------------------------------------------------------------------------- Markdown 解析


def parse_md(md: str) -> list[tuple]:
    blocks: list[tuple] = []
    lines = md.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].rstrip()
        if not line.strip():
            i += 1
            continue
        if line.startswith("```"):
            i += 1
            code = []
            while i < len(lines) and not lines[i].startswith("```"):
                code.append(lines[i])
                i += 1
            blocks.append(("code", "\n".join(code)))
            i += 1
            continue
        if line.startswith("# "):
            blocks.append(("h1", line[2:].strip()))
        elif line.startswith("## "):
            blocks.append(("h2", line[3:].strip()))
        elif line.startswith("### "):
            blocks.append(("h3", line[4:].strip()))
        elif line.startswith("#### "):
            blocks.append(("h4", line[5:].strip()))
        elif re.match(r"^[-*]\s+", line):
            indent = 1 if line.startswith("  ") else 0
            blocks.append(("li", (indent, re.sub(r"^[-*]\s+", "", line.strip()))))
        elif re.match(r"^\d+\.\s+", line.strip()):
            indent = 1 if line.startswith("  ") else 0
            blocks.append(("oli", (indent, re.sub(r"^\d+\.\s+", "", line.strip()))))
        elif line.startswith(">"):
            blocks.append(("quote", line.lstrip("> ").strip()))
        elif line.strip() in ("---", "***", "___"):
            blocks.append(("hr", ""))
        elif line.strip().startswith("|") and i + 1 < len(lines) and re.match(r"^\s*\|[\s:|-]+\|\s*$", lines[i + 1]):
            rows = []
            header = [c.strip() for c in line.strip().strip("|").split("|")]
            rows.append(header)
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            blocks.append(("table", rows))
            continue
        else:
            blocks.append(("p", line.strip()))
        i += 1
    return blocks


def _plain(text: str) -> str:
    """去掉 markdown 行内标记。"""
    t = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    t = re.sub(r"\*(.+?)\*", r"\1", t)
    t = re.sub(r"`(.+?)`", r"\1", t)
    t = re.sub(r"\[(.+?)\]\((.+?)\)", r"\1", t)
    return t


def _safe_name(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|\s]+', "_", name)[:80]


# --------------------------------------------------------------------------- Word


def export_docx(md: str, title: str, filename: str | None = None) -> Path:
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = CJK_FONT
    style.font.size = Pt(10.5)
    style.element.rPr.rFonts.set(qn("w:eastAsia"), CJK_FONT)
    blocks = parse_md(md)

    for kind, payload in blocks:
        if kind == "h1":
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run = p.add_run(_plain(payload))
            run.bold = True
            run.font.size = Pt(20)
            run.font.color.rgb = RGBColor(0x1E, 0x29, 0x3B)
            run.font.name = CJK_FONT
            run._element.rPr.rFonts.set(qn("w:eastAsia"), CJK_FONT)
        elif kind == "h2":
            p = doc.add_paragraph()
            run = p.add_run(_plain(payload))
            run.bold = True
            run.font.size = Pt(14)
            run.font.color.rgb = RGBColor(0x3B, 0x47, 0xC4)
            run.font.name = CJK_FONT
            run._element.rPr.rFonts.set(qn("w:eastAsia"), CJK_FONT)
            p.paragraph_format.space_before = Pt(10)
        elif kind in ("h3", "h4"):
            p = doc.add_paragraph()
            run = p.add_run(_plain(payload))
            run.bold = True
            run.font.size = Pt(12 if kind == "h3" else 11)
            run.font.color.rgb = RGBColor(0x11, 0x18, 0x27)
            run.font.name = CJK_FONT
            run._element.rPr.rFonts.set(qn("w:eastAsia"), CJK_FONT)
        elif kind == "li":
            indent, text = payload
            p = doc.add_paragraph(style="List Bullet")
            p.paragraph_format.left_indent = Pt(18 * (indent + 1))
            _add_runs(p, text)
        elif kind == "oli":
            indent, text = payload
            p = doc.add_paragraph(style="List Number")
            p.paragraph_format.left_indent = Pt(18 * (indent + 1))
            _add_runs(p, text)
        elif kind == "quote":
            p = doc.add_paragraph()
            run = p.add_run(_plain(payload))
            run.italic = True
            run.font.size = Pt(9.5)
            run.font.color.rgb = RGBColor(0x64, 0x74, 0x8B)
            run.font.name = CJK_FONT
            run._element.rPr.rFonts.set(qn("w:eastAsia"), CJK_FONT)
            p.paragraph_format.left_indent = Pt(14)
        elif kind == "hr":
            doc.add_paragraph("─" * 40)
        elif kind == "table":
            rows = payload
            cols = max(len(r) for r in rows)
            table = doc.add_table(rows=0, cols=cols)
            table.style = "Table Grid"
            table.alignment = WD_TABLE_ALIGNMENT.CENTER
            for ri, row in enumerate(rows):
                cells = table.add_row().cells
                for ci in range(cols):
                    text = _plain(row[ci]) if ci < len(row) else ""
                    cells[ci].text = ""
                    para = cells[ci].paragraphs[0]
                    run = para.add_run(text)
                    run.font.size = Pt(9)
                    run.bold = ri == 0
                    run.font.name = CJK_FONT
                    run._element.rPr.rFonts.set(qn("w:eastAsia"), CJK_FONT)
            doc.add_paragraph()
        elif kind == "code":
            p = doc.add_paragraph()
            run = p.add_run(payload)
            run.font.name = "Consolas"
            run.font.size = Pt(9)
        else:
            p = doc.add_paragraph()
            _add_runs(p, payload)
            p.paragraph_format.space_after = Pt(4)

    name = filename or f"{_safe_name(title)}.docx"
    path = EXPORT_DIR / name
    doc.save(str(path))
    return path


def _add_runs(p, text: str):
    """支持 **加粗** 的简单行内渲染。"""
    from docx.oxml.ns import qn
    from docx.shared import Pt

    parts = re.split(r"(\*\*.+?\*\*)", text)
    for part in parts:
        if not part:
            continue
        bold = part.startswith("**") and part.endswith("**")
        content = _plain(part)
        run = p.add_run(content)
        run.bold = bold
        run.font.size = Pt(10.5)
        run.font.name = CJK_FONT
        try:
            run._element.rPr.rFonts.set(qn("w:eastAsia"), CJK_FONT)
        except Exception:  # pragma: no cover
            pass


# --------------------------------------------------------------------------- PDF


def export_pdf(md: str, title: str, filename: str | None = None) -> Path:
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.platypus import (
        HRFlowable,
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
    )

    font_name = "STSong-Light"
    try:
        pdfmetrics.registerFont(UnicodeCIDFont(font_name))
    except Exception:  # pragma: no cover
        font_name = "Helvetica"

    base = getSampleStyleSheet()
    styles = {
        "h1": ParagraphStyle("h1", parent=base["Title"], fontName=font_name, fontSize=18, leading=26,
                             alignment=TA_CENTER, textColor=colors.HexColor("#1e293b"), spaceAfter=8),
        "h2": ParagraphStyle("h2", parent=base["Heading2"], fontName=font_name, fontSize=13, leading=20,
                             textColor=colors.HexColor("#3b47c4"), spaceBefore=12, spaceAfter=6),
        "h3": ParagraphStyle("h3", parent=base["Heading3"], fontName=font_name, fontSize=11, leading=17,
                             textColor=colors.HexColor("#111827"), spaceBefore=8, spaceAfter=4),
        "p": ParagraphStyle("p", parent=base["BodyText"], fontName=font_name, fontSize=9.5, leading=15,
                            alignment=TA_LEFT, spaceAfter=3),
        "li": ParagraphStyle("li", parent=base["BodyText"], fontName=font_name, fontSize=9.5, leading=15,
                             leftIndent=14, bulletIndent=6, spaceAfter=2),
        "quote": ParagraphStyle("quote", parent=base["BodyText"], fontName=font_name, fontSize=8.5, leading=13,
                                textColor=colors.HexColor("#64748b"), leftIndent=12, spaceAfter=2),
        "cell": ParagraphStyle("cell", parent=base["BodyText"], fontName=font_name, fontSize=8.5, leading=12),
    }

    def esc(t: str) -> str:
        t = _plain(t)
        return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    story = []
    for kind, payload in parse_md(md):
        if kind == "h1":
            story.append(Paragraph(esc(payload), styles["h1"]))
        elif kind == "h2":
            story.append(Paragraph(esc(payload), styles["h2"]))
        elif kind in ("h3", "h4"):
            story.append(Paragraph(esc(payload), styles["h3"]))
        elif kind == "li":
            indent, text = payload
            story.append(Paragraph("• " + esc(text), styles["li"]))
        elif kind == "oli":
            indent, text = payload
            story.append(Paragraph("· " + esc(text), styles["li"]))
        elif kind == "quote":
            story.append(Paragraph(esc(payload), styles["quote"]))
        elif kind == "hr":
            story.append(Spacer(1, 4))
            story.append(HRFlowable(width="100%", color=colors.HexColor("#e2e8f0")))
            story.append(Spacer(1, 4))
        elif kind == "table":
            rows = payload
            cols = max(len(r) for r in rows)
            data = [[Paragraph(esc(c) if ci < len(r) else "", styles["cell"]) for ci, c in enumerate(r + [""] * (cols - len(r)))] for r in rows]
            table = Table(data, repeatRows=1, hAlign="LEFT")
            table.setStyle(
                TableStyle(
                    [
                        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#dbe1ea")),
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef1fe")),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("LEFTPADDING", (0, 0), (-1, -1), 4),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                        ("TOPPADDING", (0, 0), (-1, -1), 3),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                    ]
                )
            )
            story.append(table)
            story.append(Spacer(1, 6))
        elif kind == "code":
            story.append(Paragraph(esc(payload).replace("\n", "<br/>"), styles["p"]))
        else:
            story.append(Paragraph(esc(payload), styles["p"]))

    name = filename or f"{_safe_name(title)}.pdf"
    path = EXPORT_DIR / name
    doc = SimpleDocTemplate(
        str(path), pagesize=A4,
        leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm, bottomMargin=16 * mm,
        title=title, author="知言 Zhiyan",
    )

    def _footer(canvas, doc_):
        canvas.saveState()
        canvas.setFont(font_name, 8)
        canvas.setFillColor(colors.HexColor("#94a3b8"))
        canvas.drawString(18 * mm, 10 * mm, "知言 Zhiyan · AI 智能粉丝社群洞察与运营助手")
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"第 {canvas.getPageNumber()} 页")
        canvas.restoreState()

    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return path
