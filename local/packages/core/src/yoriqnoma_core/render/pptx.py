"""PowerPoint slides of the manual: one function a slide, its picture and its description.

16:9 slides, the same parts as the PDF: a cover, a title slide for each section the role
can do something in (a section the site has nothing for is left out), a slide a function —
the title in a band at the top, what the function is for and its steps in a panel on the
left, the picture as large as the slide allows on the right — then the A–Z reference as
tables and the FAQ. Text is sized to fill its box: no slide is left half empty. Pictures go in as
JPEG (a deck of PNG screenshots would be several times larger). Developer details (model,
coverage, failed checks) are not on the slides: the coverage report has them.
"""

from __future__ import annotations

import io
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt

from yoriqnoma_schemas import Manual

# a site path in a step («Saytda /#/problem/m1 sahifasini oching.»), shown as a link
SITE_PATH = re.compile(r"(?:(?<=\s)|^)/[^\s«»]*")


def _rgb(hex_code: str) -> RGBColor:
    return RGBColor.from_string(hex_code)  # type: ignore[no-untyped-call,no-any-return]


DEFAULT_NAVY = "1B2A41"
NAVY = _rgb(DEFAULT_NAVY)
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
AREA_TOP = Inches(1.15)  # content starts under the title band...
AREA_HEIGHT = 5.8  # ...and ends above the footer (inches)
HEADER_HEIGHT = 0.45  # the reference table's header row
REF_WIDTHS = (3.7, 8.93)  # page name, what it is for
REF_SIZE = 14
FAQ_SIZE = 18  # a slide of questions is planned at this size, then the size fills it
SPACE_AFTER = 0.35  # space after a paragraph, as a share of its font size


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
        _short(intro, 360) + (f"\n\n{count} ta funksiya" if count else ""),
        18,
        MUTED,
        align=PP_ALIGN.CENTER,
    )
    _footer(slide, "", number, total)


def _band(slide: Any, title: str) -> None:
    """The navy title band at the top of a content slide."""
    _box(slide, 0, 0, WIDTH, Inches(0.95), NAVY)
    _text(
        slide,
        Inches(0.6),
        Inches(0.05),
        Inches(12.13),
        Inches(0.85),
        _short(title, 90),
        28,
        WHITE,
        bold=True,
        align=PP_ALIGN.CENTER,
        anchor=MSO_ANCHOR.MIDDLE,
    )


def _cell(cell: Any, text: str, size: float, fill: RGBColor, color: RGBColor, bold: bool) -> None:
    cell.fill.solid()
    cell.fill.fore_color.rgb = fill
    cell.margin_left = cell.margin_right = Inches(0.1)
    cell.margin_top = cell.margin_bottom = Inches(0.04)
    frame = cell.text_frame
    frame.word_wrap = True
    paragraph = frame.paragraphs[0]
    run = paragraph.add_run()
    run.text = text
    run.font.size, run.font.bold, run.font.name = Pt(size), bold, "Calibri"
    run.font.color.rgb = color


def text_height(paragraphs: list[tuple[str, float]], width_in: float) -> float:
    """Inches that paragraphs of (text, size in pt) take in a box ``width_in`` wide.

    An estimate for Calibri (a character is about half its size wide), with the line
    height and the space after each paragraph that the slides use.
    """
    total = 0.0
    for text, size in paragraphs:
        per_line = max(8, int(width_in * 72 / (size * 0.5)))
        lines = max(1, -(-len(text) // per_line))
        total += (lines * size * 1.2 + size * SPACE_AFTER) / 72
    return total


def fit_size(
    paragraphs: Callable[[float], list[tuple[str, float]]],
    width_in: float,
    height_in: float,
    largest: float = 24,
    smallest: float = 12,
) -> float:
    """The largest font size whose text still fits the box: the box is filled, not left
    half empty, and nothing runs over its edge."""
    size = largest
    while size > smallest and text_height(paragraphs(size), width_in) > height_in:
        size -= 0.5
    return size


def _row_height(row: tuple[str, str]) -> float:
    name, purpose = row
    return max(
        text_height([(name, REF_SIZE)], REF_WIDTHS[0] - 0.25),
        text_height([(purpose, REF_SIZE)], REF_WIDTHS[1] - 0.25),
    )


def _reference(prs: Any, title: str, rows: list[tuple[str, str]], number: int, total: int) -> None:
    """A part of the A–Z reference as a table that fills the slide down to the footer."""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _band(slide, title)
    shape = slide.shapes.add_table(
        len(rows) + 1, 2, Inches(0.35), AREA_TOP, Inches(sum(REF_WIDTHS)), Inches(AREA_HEIGHT)
    )
    table = shape.table
    table.columns[0].width, table.columns[1].width = (Inches(w) for w in REF_WIDTHS)
    table.rows[0].height = Inches(HEADER_HEIGHT)
    _cell(table.cell(0, 0), "Sahifa", REF_SIZE + 1, NAVY, WHITE, True)
    _cell(table.cell(0, 1), "Nima uchun", REF_SIZE + 1, NAVY, WHITE, True)
    heights = [_row_height(row) for row in rows]
    # the rows share the whole height in proportion to their text: no empty band below
    scale = (AREA_HEIGHT - HEADER_HEIGHT) / sum(heights) if heights else 1.0
    for i, ((name, purpose), h) in enumerate(zip(rows, heights, strict=True), 1):
        table.rows[i].height = Inches(h * scale)
        fill = PANEL if i % 2 else WHITE
        _cell(table.cell(i, 0), name, REF_SIZE, fill, TEXT, True)
        _cell(table.cell(i, 1), purpose, REF_SIZE, fill, TEXT, False)
    _footer(slide, title, number, total)


def _faq_paragraphs(items: list[tuple[str, str]]) -> Callable[[float], list[tuple[str, float]]]:
    return lambda size: [p for q, a in items for p in ((q, size * 1.1), (a, size))]


def _faq_height(item: tuple[str, str]) -> float:
    return text_height(_faq_paragraphs([item])(FAQ_SIZE), 11.9)


def _faq(prs: Any, title: str, items: list[tuple[str, str]], number: int, total: int) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _band(slide, title)
    width, height = 12.13, AREA_HEIGHT - 0.2
    size = fit_size(_faq_paragraphs(items), width - 0.2, height, largest=26)
    box = slide.shapes.add_textbox(
        Inches(0.6), AREA_TOP + Inches(0.1), Inches(width), Inches(height)
    )
    frame = box.text_frame
    frame.word_wrap = True
    first = True
    for q, a in items:
        for text, scale, bold, color in ((q, 1.1, True, NAVY), (a, 1.0, False, TEXT)):
            paragraph = frame.paragraphs[0] if first else frame.add_paragraph()
            first = False
            paragraph.space_after = Pt(size * scale * SPACE_AFTER)
            run = paragraph.add_run()
            run.text = text
            run.font.size, run.font.bold, run.font.name = Pt(size * scale), bold, "Calibri"
            run.font.color.rgb = color
    _footer(slide, title, number, total)


def _chunks(
    items: list[tuple[str, str]], height: Callable[[tuple[str, str]], float], capacity: float
) -> list[list[tuple[str, str]]]:
    """Items grouped so each group fills one slide (``capacity`` inches of text).

    The groups are then evened out: the same number of slides, but no last slide with a
    single row left over.
    """

    def split(limit: float) -> list[list[tuple[str, str]]]:
        out: list[list[tuple[str, str]]] = []
        current: list[tuple[str, str]] = []
        used = 0.0
        for item in items:
            size = height(item)
            if current and used + size > limit:
                out.append(current)
                current, used = [], 0.0
            current.append(item)
            used += size
        if current:
            out.append(current)
        return out

    groups = split(capacity)
    if len(groups) < 2:
        return groups
    limit = sum(height(item) for item in items) / len(groups)
    while limit <= capacity:
        even = split(limit)
        if len(even) == len(groups):
            return even
        limit += 0.05
    return groups


def _function(
    prs: Any,
    article: dict[str, Any],
    section: str,
    index: int,
    number: int,
    total: int,
    base_url: str | None = None,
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
        # the description on the left, the picture on the right
        _picture(slide, Path(image["path"]), Inches(4.55), top, Inches(8.45), height)
        panel_x, panel_w = Inches(0.35), Inches(4.0)
    else:
        panel_x, panel_w = Inches(0.35), Inches(12.65)
    _box(slide, panel_x, top, panel_w, height, PANEL, rounded=True)
    # (text, size factor, bold, italic, colour): the font size is chosen to fill the panel
    parts: list[tuple[str, float, bool, bool, RGBColor]] = [
        ("Vazifasi", 0.95, True, False, ACCENT),
        (_short(article["purpose"], MAX_PURPOSE), 1.0, False, False, TEXT),
    ]
    steps = [st["text"] for st in article["steps"]][:MAX_STEPS]
    if steps:
        parts.append(("Qanday bajariladi", 0.95, True, False, ACCENT))
        parts += [
            (f"{n}. {_short(t, 160)}", 0.92, False, False, TEXT) for n, t in enumerate(steps, 1)
        ]
    for note in article["notes"][:2]:
        parts.append((f"Eslatma: {_short(note, 200)}", 0.85, False, True, MUTED))
    inner_w = panel_w / 914400 - 0.5
    inner_h = height / 914400 - 0.45
    # a site path in a step or the purpose is written out in full and is a link to it
    shown = [
        (link_parts(text, base_url if color is TEXT else None), k, bold, italic, color)
        for text, k, bold, italic, color in parts
    ]
    size = fit_size(
        lambda s: [("".join(p for p, _ in pieces), s * k) for pieces, k, _, _, _ in shown],
        inner_w,
        inner_h,
        largest=22,
    )
    box = slide.shapes.add_textbox(
        panel_x + Inches(0.15), top + Inches(0.15), panel_w - Inches(0.3), height - Inches(0.3)
    )
    frame = box.text_frame
    frame.word_wrap = True
    frame.vertical_anchor = MSO_ANCHOR.MIDDLE
    for i, (pieces, k, bold, italic, color) in enumerate(shown):
        paragraph = frame.paragraphs[0] if i == 0 else frame.add_paragraph()
        paragraph.space_after = Pt(size * k * SPACE_AFTER)
        for piece, url in pieces:
            run = paragraph.add_run()
            run.text = piece
            run.font.size, run.font.name = Pt(size * k), "Calibri"
            run.font.bold, run.font.italic = bold, italic
            run.font.color.rgb = color
            if url:
                run.hyperlink.address = url
                run.font.underline = True
                _text_coloured_link(run)
    _footer(slide, section, number, total)


def _text_coloured_link(run: Any) -> None:
    """The link keeps the text's own colour (black), not the theme's blue link colour."""
    click = run._r.find(qn("a:rPr")).find(qn("a:hlinkClick"))
    ext_list = click.makeelement(qn("a:extLst"), {})
    ext = ext_list.makeelement(qn("a:ext"), {"uri": "{A12FA001-AC4F-418D-AE19-62706E023703}"})
    colour = ext.makeelement(
        "{http://schemas.microsoft.com/office/drawing/2018/hyperlinkcolor}hlinkClr",
        {"val": "tx"},
    )
    ext.append(colour)
    ext_list.append(ext)
    click.append(ext_list)


def link_parts(text: str, base_url: str | None) -> list[tuple[str, str | None]]:
    """``text`` cut into (piece, url) parts: a site path becomes its full address, a link."""
    if not base_url:
        return [(text, None)]
    parts: list[tuple[str, str | None]] = []
    at = 0
    for match in SITE_PATH.finditer(text):
        path = match.group().rstrip(".,;:!?)")
        if len(path) < 2:
            continue
        start = match.start()
        if start > at:
            parts.append((text[at:start], None))
        url = urljoin(base_url, path)
        parts.append((url, url))
        at = start + len(path)
    if at < len(text):
        parts.append((text[at:], None))
    return parts


def plan_slides(ctx: dict[str, Any]) -> list[tuple[Any, ...]]:
    """Every slide in order, as the PDF has it: each section with something the role can do,
    its functions, the A–Z reference as tables and the FAQ. At most ``MAX_SLIDES``: the writer
    picks few enough functions for that; should there still be too many, the last functions
    of the largest section give way."""
    plan: list[tuple[Any, ...]] = []
    for section in ctx["sections"]:
        title = section["title"]
        if section["stage"] == "reference":
            rows = [(r.page_title, r.purpose) for r in ctx["reference"]]
            parts = _chunks(rows, _row_height, AREA_HEIGHT - HEADER_HEIGHT)
            for i, part in enumerate(parts, 1):
                name = f"{title} ({i}/{len(parts)})" if len(parts) > 1 else title
                plan.append(("reference", name, part))
        elif section["stage"] == "faq":
            items = [(q.q, q.a) for q in ctx["faq"]]
            for part in _chunks(items, _faq_height, AREA_HEIGHT - 0.2):
                plan.append(("faq", title, part))
        else:
            plan.append(("section", title, section["intro"], len(section["articles"])))
            plan += [("function", a, title) for a in section["articles"]]
    while len(plan) + 1 > MAX_SLIDES:  # the cover is one more
        sizes: dict[str, int] = {}
        for item in plan:
            if item[0] == "function":
                sizes[item[2]] = sizes.get(item[2], 0) + 1
        largest = max(sizes, key=lambda k: sizes[k])
        last = max(i for i, item in enumerate(plan) if item[0] == "function" and item[2] == largest)
        del plan[last]
    return plan


def build_pptx(manual: Manual, ctx: dict[str, Any], out: Path, base_url: str | None = None) -> Path:
    """``out`` (.pptx) from the render context (the same sections as the HTML); with
    ``base_url`` the site paths in the steps are links to those pages."""
    global NAVY
    color = ctx["style"].color if "style" in ctx else ""  # chosen in the result's chat
    NAVY = _rgb(color[1:] if color else DEFAULT_NAVY)
    plan = plan_slides(ctx)
    total = 1 + len(plan)
    prs = Presentation()
    prs.slide_width, prs.slide_height = WIDTH, HEIGHT
    functions = sum(1 for item in plan if item[0] == "function")
    _cover(prs, manual, str(ctx.get("generated", ""))[:10], functions)
    index = 0
    for number, item in enumerate(plan, 2):
        kind = item[0]
        if kind == "section":
            _section(prs, item[1], item[2], item[3], number, total)
        elif kind == "function":
            index += 1
            _function(prs, item[1], item[2], index, number, total, base_url)
        elif kind == "reference":
            _reference(prs, item[1], item[2], number, total)
        else:
            _faq(prs, item[1], item[2], number, total)
    out.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(out))
    return out
