"""DOCX (TZ FR-R4): centered headings, numbered steps, one picture a function, TOC, tables."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from yoriqnoma_core.render.style import ManualStyle
from yoriqnoma_schemas import Manual


def _toc(document: Any) -> None:
    paragraph = document.add_paragraph()
    run = paragraph.add_run()
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = 'TOC \\o "1-2" \\h \\z \\u'
    separate = OxmlElement("w:fldChar")
    separate.set(qn("w:fldCharType"), "separate")
    text = OxmlElement("w:t")
    text.text = "Mundarijani yangilash uchun: o'ng tugma → «Maydonni yangilash» (F9)."
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    for el in (begin, instr, separate, text, end):
        run._r.append(el)


def _table(document: Any, headers: list[str], rows: list[list[str]]) -> None:
    table = document.add_table(rows=1, cols=len(headers))
    table.style = "Table Grid"
    for cell, text in zip(table.rows[0].cells, headers, strict=True):
        cell.text = text
        for r in cell.paragraphs[0].runs:
            r.bold = True
    for row in rows:
        cells = table.add_row().cells
        for cell, text in zip(cells, row, strict=True):
            cell.text = text


def build_docx(manual: Manual, ctx: dict[str, Any], out: Path) -> Path:
    document = Document()
    style = document.styles["Normal"]
    style.font.name = "Calibri"
    look = ctx.get("style") or ManualStyle()
    style.font.size = Pt(round(12.5 * look.font_scale * 2) / 2)
    if look.color:
        for level in ("Title", "Heading 1", "Heading 2"):
            document.styles[level].font.color.rgb = RGBColor.from_string(look.color[1:])
    center = WD_ALIGN_PARAGRAPH.CENTER
    document.add_heading(
        f"{manual.project}: foydalanuvchi yo'riqnomasi", level=0
    ).alignment = center
    lead = document.add_paragraph(f"Rol: «{manual.role_label}». {manual.role_granted_by}")
    lead.alignment = center
    document.add_heading("Mundarija", level=1).alignment = center
    _toc(document)
    # one function follows another: a page break only after the table of contents
    document.add_page_break()  # type: ignore[no-untyped-call]
    for section in ctx["sections"]:
        document.add_heading(section["title"], level=1).alignment = center
        document.add_paragraph(section["intro"])
        if section["stage"] == "reference":
            _table(
                document,
                ["Sahifa", "Nima uchun"],
                [[r.page_title, r.purpose] for r in ctx["reference"]],
            )
        if section["stage"] == "faq":
            for item in ctx["faq"]:
                p = document.add_paragraph()
                p.add_run(item.q).bold = True
                document.add_paragraph(item.a)
        for article in section["articles"]:
            document.add_heading(article["title"], level=2).alignment = center
            document.add_paragraph(article["purpose"])
            for step in article["steps"]:
                document.add_paragraph(step["text"], style="List Number")
                img = step.get("img")
                if img and Path(img["path"]).is_file():
                    # 12.5 cm wide: two functions with their pictures fit an A4 page
                    document.add_picture(str(img["path"]), width=Cm(12.5))
                    document.paragraphs[-1].alignment = center
            if article["statuses"]:
                _table(
                    document,
                    ["Status", "Ma'nosi", "Nima qilasiz"],
                    [
                        [r["status"], r["meaning"], r["what_you_can_do"]]
                        for r in article["statuses"]
                    ],
                )
            for note in article["notes"]:
                document.add_paragraph(note, style="Intense Quote")
    out.parent.mkdir(parents=True, exist_ok=True)
    document.save(str(out))
    return out
