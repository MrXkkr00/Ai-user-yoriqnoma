"""Renderer (TZ FR-R): offline HTML with search, PDF via Playwright, DOCX via python-docx."""

from __future__ import annotations

import html as html_lib
import json
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape
from PIL import Image

from yoriqnoma_core.render.images import RenderedImage, render_step_image, trim_rows
from yoriqnoma_core.render.style import load_style, style_css
from yoriqnoma_core.writer.templates_uz import PATCHED_NOTE
from yoriqnoma_schemas import CaptureRun, Manual, State, load_json

TEMPLATES = Path(__file__).parent / "templates"
DEFAULT_FORMATS = {"html", "pdf", "docx", "pptx"}
FORMATS = DEFAULT_FORMATS | {"tour", "gif"}  # tour: Driver.js; gif: one per article
UZ_TZ = timezone(timedelta(hours=5), "UZT")  # Uzbekistan has no daylight saving time
PRINT_MAX_WIDTH = 1100
KIND_UZ = {
    "route": "Sahifalar",
    "form": "Formalar",
    "button": "Tugmalar",
    "action": "Amallar",
    "status": "Statuslar",
    "section": "Bo'limlar",
    "omitted": "Yo'riqnomaga kiritilmagan",
    "total": "Umumiy",
}


def format_percent(value: float) -> str:
    """94.4 -> «94,4», 100.0 -> «100» (Uzbek decimal comma)."""
    if float(value).is_integer():
        return str(int(value))
    return f"{value:.1f}".replace(".", ",")


def coverage_line(manual: Manual) -> str:
    """«100%» or «100% (tugmalar: 94,4%)»: the headline number does not hide a weak group."""
    percent = manual.coverage.percent
    total = percent.get("total", 0)
    line = f"{format_percent(total)}%"
    weak = [
        f"{KIND_UZ[k].lower()}: {format_percent(v)}%"
        for k, v in percent.items()
        if k in {"route", "form", "button", "action", "status"} and v < total
    ]
    return f"{line} ({', '.join(weak)})" if weak else line


@dataclass
class RenderResult:
    out_dir: Path
    files: dict[str, Path] = field(default_factory=dict)
    images: int = 0
    warnings: list[str] = field(default_factory=list)


SECTION_NUMBER = re.compile(r"^\d+\.\s*")
NOT_IN_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
DOCUMENTS = (".pdf", ".docx", ".pptx")


def site_name(base_url: str) -> str:
    """«https://www.kun.uz/news» -> «Kun.uz»: the site as people write it."""
    from urllib.parse import urlsplit

    host = (urlsplit(base_url).hostname or "").removeprefix("www.")
    return host[:1].upper() + host[1:]


def output_name(manual: Manual, base_url: str) -> str:
    """The file name says whom the manual is for: «Menejer uchun Kun.uz sayti yo'riqnomasi».

    Safe on Windows and Linux; it has no path separators or reserved characters.
    """
    role = manual.role_label.strip() or manual.role
    role = role[:1].upper() + role[1:]  # «talaba» typed in the form -> «Talaba uchun ...»
    site = site_name(base_url) or manual.project
    name = f"{role} uchun {site} sayti yo'riqnomasi"
    name = NOT_IN_FILENAME.sub(" ", name)
    name = re.sub(r"\s+", " ", name).strip(" .")[:100].rstrip(" .")
    return name or "yo'riqnoma"


def anchor(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug or "a"


class ImageCache:
    def __init__(self, capture_dir: Path, states: dict[str, State], out_dir: Path) -> None:
        self.capture_dir = capture_dir
        self.states = states
        self.out_dir = out_dir
        self.done: dict[tuple[str, tuple[int, ...]], RenderedImage] = {}

    def get(
        self, state_id: str | None, image: str | None, markers: list[int], patched: bool = False
    ) -> dict[str, Any] | None:
        if not image:
            return None
        state = self.states.get(state_id or "") or next(
            (s for s in self.states.values() if image in s.images.values()), None
        )
        source = self.capture_dir / image
        if state is None or not source.is_file():
            return None
        key = (state.id, tuple(markers))
        if key not in self.done:
            name = f"{state.id}" + ("_" + "-".join(map(str, markers)) if markers else "")
            label = "Namuna ko'rinish" if patched or state.patched else None
            self.done[key] = render_step_image(source, state, markers, self.out_dir / name, label)
        img = self.done[key]
        return {
            "png": f"images/{img.png.name}",
            "webp": f"images/{img.webp.name}",
            "width": min(round(img.width / img.scale), 860),
            "path": img.png,
        }


def build_context(
    manual: Manual, capture: CaptureRun, capture_dir: Path, html_dir: Path
) -> tuple[dict[str, Any], ImageCache]:
    images = ImageCache(capture_dir, {s.id: s for s in capture.states}, html_dir / "images")
    sections: list[dict[str, Any]] = []
    for s in manual.sections:
        if s.stage == "unverified":
            # failed checks are for the developer: the coverage report lists them, the
            # manual a person reads does not
            continue
        if not s.articles and not (
            (s.stage == "reference" and manual.reference) or (s.stage == "faq" and manual.faq)
        ):
            # only what the role can do: a section the site has nothing for is left out
            # (manual.json keeps all nine; the coverage report says which were empty)
            continue
        articles = []
        for a in s.articles:
            steps = [
                {"n": st.n, "text": st.text, "img": images.get(st.state_id, st.image, st.markers)}
                for st in a.steps
            ]
            statuses = []
            for row in a.statuses:
                state = next(
                    (x for x in capture.states if x.images.get("clean") == row.image), None
                )
                statuses.append(
                    {
                        **row.model_dump(),
                        "img": images.get(
                            state.id if state else None, row.image, [], row.patched_image
                        ),
                    }
                )
            notes = list(a.notes)
            if any(r["patched_image"] for r in statuses) and PATCHED_NOTE not in notes:
                notes.append(PATCHED_NOTE)
            articles.append(
                {
                    **a.model_dump(),
                    "anchor": anchor(a.flow_id),
                    "steps": steps,
                    "statuses": statuses,
                    "notes": notes,
                }
            )
        # the sections left are numbered again: 1, 2, 3... without gaps
        name = SECTION_NUMBER.sub("", s.title)
        sections.append(
            {**s.model_dump(), "title": f"{len(sections) + 1}. {name}", "articles": articles}
        )
    ctx = {
        "manual": manual,
        "sections": sections,
        "reference": manual.reference,
        "faq": manual.faq,
        "generated": manual.generated_at.astimezone(UZ_TZ).strftime("%Y-%m-%d %H:%M"),
        "coverage_total": coverage_line(manual),
        "style": load_style(capture_dir.parent),
        "style_css": style_css(load_style(capture_dir.parent)),
    }
    return ctx, images


def search_index(ctx: dict[str, Any]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for s in ctx["sections"]:
        out.append({"id": s["id"], "title": s["title"], "text": s["intro"]})
        for a in s["articles"]:
            text = " ".join([a["purpose"], *[st["text"] for st in a["steps"]], *a["notes"]])
            out.append({"id": a["anchor"], "title": a["title"], "text": text})
    return out


def _env() -> Environment:
    return Environment(
        loader=FileSystemLoader(str(TEMPLATES)), autoescape=select_autoescape(["html", "j2"])
    )


def _print_ctx(ctx: dict[str, Any], html_dir: Path) -> dict[str, Any]:
    """A copy of ``ctx`` whose images are small JPEGs, for the PDF only.

    Chromium keeps a JPEG as it is inside a PDF but stores a PNG almost uncompressed:
    the same manual is ~19 MB with PNG and a few MB with JPEG. The offline HTML keeps PNG/WebP.
    """
    print_dir = html_dir / "images" / "print"
    print_dir.mkdir(parents=True, exist_ok=True)
    done: dict[str, str] = {}

    def small(img: dict[str, Any] | None) -> dict[str, Any] | None:
        if not img:
            return img
        source = Path(img["path"])
        rel = done.get(source.name)
        if rel is None:
            with Image.open(source) as opened:
                picture = opened.convert("RGB")
            # two functions a page: a little of the emptiest top/bottom goes, so the picture
            # prints wider instead of smaller
            picture = trim_rows(picture)
            if picture.width > PRINT_MAX_WIDTH:
                height = round(picture.height * PRINT_MAX_WIDTH / picture.width)
                picture = picture.resize((PRINT_MAX_WIDTH, height), Image.Resampling.LANCZOS)
            target = print_dir / f"{source.stem}.jpg"
            picture.save(target, "JPEG", quality=82, optimize=True)
            rel = done[source.name] = f"images/print/{target.name}"
        return {**img, "png": rel, "webp": rel}

    sections = []
    for section in ctx["sections"]:
        articles = [
            {
                **article,
                "steps": [{**st, "img": small(st["img"])} for st in article["steps"]],
                "statuses": [{**row, "img": small(row["img"])} for row in article["statuses"]],
            }
            for article in section["articles"]
        ]
        sections.append({**section, "articles": articles})
    return {**ctx, "sections": sections}


def render_html(
    manual: Manual, capture: CaptureRun, capture_dir: Path, out_dir: Path
) -> tuple[Path, dict[str, Any], ImageCache]:
    html_dir = out_dir / "html"
    if html_dir.exists():
        shutil.rmtree(html_dir)
    (html_dir / "assets").mkdir(parents=True)
    ctx, images = build_context(manual, capture, capture_dir, html_dir)
    index = html_dir / "index.html"
    index.write_text(_env().get_template("manual.html.j2").render(**ctx), encoding="utf-8")
    shutil.copy(TEMPLATES / "style.css", html_dir / "assets" / "style.css")
    shutil.copy(TEMPLATES / "search.js", html_dir / "assets" / "search.js")
    entries = search_index(ctx)
    (html_dir / "assets" / "search_index.json").write_text(
        json.dumps(entries, ensure_ascii=False), encoding="utf-8"
    )
    (html_dir / "assets" / "search_index.js").write_text(
        "window.SEARCH_INDEX = " + json.dumps(entries, ensure_ascii=False) + ";\n", encoding="utf-8"
    )
    return index, ctx, images


def render_coverage(manual: Manual, out_dir: Path) -> Path:
    rows = "".join(
        f"<tr class='{'ok' if i.covered else 'no'}'>"
        f"<td>{html_lib.escape(KIND_UZ.get(i.kind, i.kind))}</td>"
        f"<td>{html_lib.escape(i.key)}</td><td>{'ha' if i.covered else 'yo‘q'}</td>"
        f"<td>{html_lib.escape(i.reason or '')}</td></tr>"
        for i in sorted(manual.coverage.items, key=lambda x: (x.covered, x.kind, x.key))
    )
    percent = "".join(
        f"<li>{html_lib.escape(KIND_UZ.get(k, k))}: <b>{format_percent(v)}%</b></li>"
        for k, v in manual.coverage.percent.items()
    )
    note = ""
    if manual.source_mode in {"B", "A+B"}:
        # mode B learns the site without its code (TZ 8, FR-SV5)
        note = (
            "<p class='note'><b>Diqqat:</b> bu yo'riqnoma "
            + ("qisman " if manual.source_mode == "A+B" else "")
            + "faqat sayt orqali topilgan imkoniyatlar asosida yozildi (kodsiz razvedka). "
            "Mehmonga va berilgan akkauntlarga ko'rinmaydigan funksiyalar qamralmagan "
            "bo'lishi mumkin.</p>"
        )
    page = (
        "<!doctype html><html lang='uz'><meta charset='utf-8'>"
        f"<title>Qamrov hisoboti — {html_lib.escape(manual.project)}</title>"
        "<style>body{font:15px/1.5 system-ui,sans-serif;margin:2rem;max-width:980px}"
        "table{border-collapse:collapse;width:100%}td,th{border:1px solid #ddd;padding:4px 8px}"
        ".no{background:#fff1f0}.note{background:#fff8e1;padding:.5rem .75rem}</style>"
        f"<h1>Qamrov hisoboti: {html_lib.escape(manual.role_label)}</h1>{note}<ul>{percent}</ul>"
        "<table><tr><th>Turi</th><th>Kalit</th><th>Qamralgan</th><th>Sabab</th></tr>"
        f"{rows}</table><p><a href='html/index.html'>Yo'riqnomaga qaytish</a></p></html>"
    )
    path = out_dir / "coverage_report.html"
    path.write_text(page, encoding="utf-8")
    (out_dir / "html" / "coverage_report.html").write_text(
        page.replace("href='html/index.html'", "href='index.html'"), encoding="utf-8"
    )
    return path


def _gifs(manual: Manual, images: ImageCache, gif_dir: Path) -> int:
    """A GIF per article from the screen of each step.

    The manual shows one picture a function (two functions a printed page); the GIF still
    walks through every step, so its frames come from the steps' own screens.
    """
    from yoriqnoma_core.render.gif import build_gif, gif_name

    if gif_dir.exists():
        shutil.rmtree(gif_dir)
    made = 0
    for section in manual.sections:
        if section.stage in {"reference", "faq", "unverified"}:
            continue
        for article in section.articles:
            frames: list[tuple[int, Path]] = []
            last: tuple[str, tuple[int, ...]] | None = None
            for st in article.steps:
                state = images.states.get(st.state_id or "")
                if state is None or (state.id, tuple(st.markers)) == last:
                    continue
                last = (state.id, tuple(st.markers))
                img = images.get(state.id, st.image or state.images.get("clean"), st.markers)
                if img:
                    frames.append((st.n, img["path"]))
            if build_gif(frames, gif_dir / gif_name(article.flow_id)) is not None:
                made += 1
    return made


def build(run_dir: Path, formats: set[str] | None = None) -> RenderResult:
    """Render dist/ for a run folder that has manual.json and capture/."""
    wanted = (formats or DEFAULT_FORMATS) & FORMATS
    manual = load_json(run_dir / "manual.json", Manual)
    capture = load_json(run_dir / "capture" / "capture.json", CaptureRun)
    out_dir = run_dir / "dist"
    out_dir.mkdir(parents=True, exist_ok=True)
    result = RenderResult(out_dir)
    index, ctx, images = render_html(manual, capture, run_dir / "capture", out_dir)
    result.files["html"] = index
    result.files["coverage"] = render_coverage(manual, out_dir)
    result.images = len(images.done)
    name = output_name(manual, str(capture.base_url))
    for old in out_dir.iterdir():  # an earlier render may have named them differently
        if old.is_file() and old.suffix in DOCUMENTS and old.suffix[1:] in wanted:
            old.unlink()
    if "pdf" in wanted:
        from yoriqnoma_core.render.pdf import html_to_pdf

        print_index = index.with_name("index_print.html")
        print_index.write_text(
            _env().get_template("manual.html.j2").render(**_print_ctx(ctx, index.parent)),
            encoding="utf-8",
        )
        try:
            result.files["pdf"] = html_to_pdf(print_index, out_dir / f"{name}.pdf", manual)
        finally:
            print_index.unlink(missing_ok=True)
            shutil.rmtree(index.parent / "images" / "print", ignore_errors=True)
    if "docx" in wanted:
        from yoriqnoma_core.render.docx import build_docx

        result.files["docx"] = build_docx(manual, ctx, out_dir / f"{name}.docx")
    if "pptx" in wanted:
        from yoriqnoma_core.render.pptx import build_pptx

        result.files["pptx"] = build_pptx(
            manual, ctx, out_dir / f"{name}.pptx", str(capture.base_url)
        )
    if "tour" in wanted:
        from yoriqnoma_core.render.tour import build_tours

        result.files["tour"] = build_tours(manual, capture, out_dir)
    if "gif" in wanted:
        made = _gifs(manual, images, out_dir / "gif")
        if made:
            result.files["gif"] = out_dir / "gif"
    changelog = run_dir / "changelog.md"
    if changelog.is_file():  # incremental update (T30)
        result.files["changelog"] = Path(shutil.copy(changelog, out_dir / "changelog.md"))
    (out_dir / "render_info.json").write_text(
        json.dumps(
            {
                "rendered_at": datetime.now().isoformat(timespec="seconds"),
                "files": {k: v.name for k, v in result.files.items()},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return result
