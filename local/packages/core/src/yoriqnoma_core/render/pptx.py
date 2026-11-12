"""PowerPoint slides of the manual: one function a slide, its picture and its description.

16:9 slides. A cover, a title slide for each section that has functions, then a slide a
function: the title in a band at the top, the picture as large as the slide allows on the
left, what the function is for and its steps in a panel on the right. Pictures go in as
JPEG (a deck of PNG screenshots would be several times larger). Developer details (model,
coverage, failed checks) are not on the slides: the coverage report has them.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

from yoriqnoma_schemas import Manual


def _rgb(hex_code: str) -> RGBColor:
    return RGBColor.from_string(hex_code)  # type: ignore[no-untyped-call,no-any-return]


NAVY = _rgb("1B2A41")
ACCENT = _rgb("2E86DE")
PANEL = _rgb("F1F5FA")
TEXT = _rgb("1C1F24")
MUTED = _rgb("667085")
WHITE = _rgb("FFFFFF")
WIDTH, HEIGHT = Inches(13.333), Inches(7.5)
MAX_SLIDES = 100
PICTURE_WIDTH_PX = 1600
MAX_STEPS = 6
MAX_PURPOSE = 420


def _box(slide: Any, x: int, y: int, w: int, h: int, fill: RGBColor, rounded: bool = False) -> Any:
    shape = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE if rounded else MSO_SHAPE.RECTANGLE, x, y, w, h
    )
    shape.fill.solid()
    shape.fill.fore_color.rgb = fill
    shape.line.fill.background()
    shape.shadow.inherit = False
    if rounded:
        shape.adjustments[0] = 0.04
    return shape


def _text(
    slide: Any,
    x: int,
    y: int,
    w: int,
    h: int,
    text: str,
    size: float,
    color: RGBColor = TEXT,
    bold: bool = False,
    align: Any = PP_ALIGN.LEFT,
    anchor: Any = MSO_ANCHOR.TOP,
) -> Any:
    box = slide.shapes.add_textbox(x, y, w, h)
    frame = box.text_frame
    frame.word_wrap = True
    frame.vertical_anchor = anchor
    frame.margin_left = frame.margin_right = Inches(0.08)
    paragraph = frame.paragraphs[0]
    paragraph.alignment = align
    run = paragraph.add_run()
    run.text = text
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = color
    run.font.name = "Calibri"
    return frame


def _short(text: str, limit: int) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].rstrip(",;:")
    return cut + "…"


def _picture(slide: Any, path: Path, x: int, y: int, w: int, h: int) -> None:
    """The picture as large as the box allows, centered, as a JPEG."""
    with Image.open(path) as opened:
        picture = opened.convert("RGB")
    if picture.width > PICTURE_WIDTH_PX:
        height = round(picture.height * PICTURE_WIDTH_PX / picture.width)
        picture = picture.resize((PICTURE_WIDTH_PX, height), Image.Resampling.LANCZOS)
    data = io.BytesIO()
    picture.save(data, "JPEG", quality=82, optimize=True)
    data.seek(0)
    scale = min(w / picture.width, h / picture.height)
    pw, ph = int(picture.width * scale), int(picture.height * scale)
    shape = slide.shapes.add_picture(data, x + (w - pw) // 2, y + (h - ph) // 2, pw, ph)
    shape.line.color.rgb = _rgb("D0D5DD")
    shape.line.width = Pt(0.75)


def _footer(slide: Any, left: str, number: int, total: int) -> None:
    _text(slide, Inches(0.4), Inches(7.08), Inches(9), Inches(0.35), left, 11, MUTED)
    _text(
        slide,
        Inches(10.9),
        Inches(7.08),
        Inches(2.05),
        Inches(0.35),
        f"{number} / {total}",
        11,
        MUTED,
        align=PP_ALIGN.RIGHT,
    )


def _cover(prs: Any, manual: Manual, date: str, functions: int) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _box(slide, 0, 0, WIDTH, HEIGHT, NAVY)
    _box(slide, Inches(5.67), Inches(4.25), Inches(2), Inches(0.06), ACCENT)
    _text(
        slide,
        Inches(0.8),
        Inches(1.6),
        Inches(11.73),
        Inches(1.6),
        manual.project,
        48,
        WHITE,
        bold=True,
        align=PP_ALIGN.CENTER,
        anchor=MSO_ANCHOR.BOTTOM,
    )
    _text(
        slide,
        Inches(0.8),
        Inches(3.3),
        Inches(11.73),
        Inches(0.8),
        f"«{manual.role_label}» uchun foydalanuvchi yo'riqnomasi",
        26,
        WHITE,
        align=PP_ALIGN.CENTER,
    )
    _text(
        slide,
        Inches(0.8),
        Inches(4.6),
        Inches(11.73),
        Inches(1.2),
        f"{manual.role_granted_by}\n{functions} ta asosiy funksiya · {date}",
        16,
        _rgb("C8D3E3"),
        align=PP_ALIGN.CENTER,
    )


def _section(prs: Any, title: str, intro: str, count: int, number: int, total: int) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _box(slide, 0, 0, Inches(0.35), HEIGHT, ACCENT)
    _text(
        slide,
        Inches(1.2),
        Inches(2.0),
        Inches(10.9),
        Inches(1.4),
        title,
        40,
        NAVY,
        bold=True,
        align=PP_ALIGN.CENTER,
        anchor=MSO_ANCHOR.BOTTOM,
    )
    _text(
        slide,
        Inches(1.6),
        Inches(3.6),
        Inches(10.1),
        Inches(2.2),
        f"{_short(intro, 360)}\n\n{count} ta funksiya",
        18,
        MUTED,
        align=PP_ALIGN.CENTER,
    )
    _footer(slide, "", number, total)


def _function(
    prs: Any, article: dict[str, Any], section: str, index: int, number: int, total: int
) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _box(slide, 0, 0, WIDTH, Inches(0.95), NAVY)
    _box(slide, Inches(0.3), Inches(0.2), Inches(0.75), Inches(0.55), ACCENT, rounded=True)
    _text(
        slide,
        Inches(0.3),
        Inches(0.2),
        Inches(0.75),
        Inches(0.55),
        str(index),
        18,
        WHITE,
        bold=True,
        align=PP_ALIGN.CENTER,
        anchor=MSO_ANCHOR.MIDDLE,
    )
    _text(
        slide,
        Inches(1.2),
        Inches(0.05),
        Inches(10.93),
        Inches(0.85),
        _short(article["title"], 90),
        28,
        WHITE,
        bold=True,
        align=PP_ALIGN.CENTER,
        anchor=MSO_ANCHOR.MIDDLE,
    )
    image = next((st["img"] for st in article["steps"] if st.get("img")), None)
    top, height = Inches(1.15), Inches(5.8)
    if image and Path(image["path"]).is_file():
        _picture(slide, Path(image["path"]), Inches(0.35), top, Inches(8.45), height)
        panel_x, panel_w = Inches(9.0), Inches(4.0)
    else:
        panel_x, panel_w = Inches(0.35), Inches(12.65)
    _box(slide, panel_x, top, panel_w, height, PANEL, rounded=True)
    frame = _text(
        slide,
        panel_x + Inches(0.15),
        top + Inches(0.15),
        panel_w - Inches(0.3),
        height - Inches(0.3),
        "Vazifasi",
        15,
        ACCENT,
        bold=True,
    )
    purpose = frame.add_paragraph()
    run = purpose.add_run()
    run.text = _short(article["purpose"], MAX_PURPOSE)
    run.font.size, run.font.color.rgb, run.font.name = Pt(16), TEXT, "Calibri"
    purpose.space_after = Pt(10)
    steps = [st["text"] for st in article["steps"]][:MAX_STEPS]
    if steps:
        head = frame.add_paragraph()
        run = head.add_run()
        run.text = "Qanday bajariladi"
        run.font.size, run.font.bold, run.font.name = Pt(15), True, "Calibri"
        run.font.color.rgb = ACCENT
        for n, text in enumerate(steps, 1):
            line = frame.add_paragraph()
            run = line.add_run()
            run.text = f"{n}. {_short(text, 160)}"
            run.font.size, run.font.color.rgb, run.font.name = Pt(14), TEXT, "Calibri"
            line.space_after = Pt(4)
    if article["notes"]:
        note = frame.add_paragraph()
        note.space_before = Pt(8)
        run = note.add_run()
        run.text = f"Eslatma: {_short(article['notes'][0], 200)}"
        run.font.size, run.font.italic, run.font.name = Pt(13), True, "Calibri"
        run.font.color.rgb = MUTED
    _footer(slide, section, number, total)


def build_pptx(manual: Manual, ctx: dict[str, Any], out: Path) -> Path:
    """``out`` (.pptx) from the render context (the same sections as the HTML)."""
    sections = [s for s in ctx["sections"] if s["articles"]]
    room = MAX_SLIDES - 1 - len(sections)  # the cover and a title slide for each section
    kept: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    for section in sections:
        articles = section["articles"][: max(room, 0)]
        room -= len(articles)
        if articles:
            kept.append((section, articles))
    total = 1 + len(kept) + sum(len(a) for _, a in kept)
    prs = Presentation()
    prs.slide_width, prs.slide_height = WIDTH, HEIGHT
    functions = sum(len(a) for _, a in kept)
    _cover(prs, manual, str(ctx.get("generated", ""))[:10], functions)
    number, index = 1, 0
    for section, articles in kept:
        number += 1
        _section(prs, section["title"], section["intro"], len(articles), number, total)
        for article in articles:
            number += 1
            index += 1
            _function(prs, article, section["title"], index, number, total)
    out.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(out))
    return out
