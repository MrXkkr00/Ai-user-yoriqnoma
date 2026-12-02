"""Writer (FakeProvider) and renderer on a small synthetic run folder."""

from __future__ import annotations

import asyncio
import json
import shutil
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pytest
from markupsafe import escape
from PIL import Image, ImageDraw
from pydantic import HttpUrl

from yoriqnoma_core.explorer.datagen import DataGen
from yoriqnoma_core.render import build, coverage_line, format_percent
from yoriqnoma_core.text_uz import normalize_uz
from yoriqnoma_core.writer import write_manual
from yoriqnoma_core.writer.assemble import element_marker, page_heading
from yoriqnoma_core.writer.cache import LLMCache, cached_generate
from yoriqnoma_core.writer.changes import compare, write_changelog
from yoriqnoma_core.writer.providers import FakeProvider, LLMRequest
from yoriqnoma_core.writer.templates_uz import step_sentence
from yoriqnoma_core.writer.validate import check_text, known_set, name_matches
from yoriqnoma_schemas import (
    BBox,
    Blueprint,
    CaptureRun,
    Coverage,
    Element,
    Flow,
    FlowResult,
    Policy,
    RoleInfo,
    State,
    Step,
    Target,
    load_json,
    save_json,
)
from yoriqnoma_schemas.manual import Manual

NOW = datetime(2026, 11, 8, tzinfo=UTC)


def _image(path: Path, text: str) -> None:
    img = Image.new("RGB", (1280, 800), "white")
    draw = ImageDraw.Draw(img)
    draw.rectangle((400, 300, 700, 340), outline="black")
    draw.text((410, 310), text, fill="black")
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path)


def make_run(tmp: Path, guest_only: bool = False) -> Path:
    roles = [
        RoleInfo(id="guest", label="Mehmon", kind="guest", reason="r", source="s"),
        RoleInfo(
            id="customer", label="Mijoz", kind="role", reason="r", source="s", self_signup=True
        ),
    ]
    steps = [
        Step(action="goto", path="/register"),
        Step(action="fill", target=Target(label="Email"), data="fake:email"),
        Step(action="click", target=Target(role="button", name="Yuboriş")),
    ]
    flows = [
        Flow(
            id="guest.page.home",
            title="Bosh sahifa",
            stage="core",
            role="guest",
            source="s",
            steps=[Step(action="goto", path="/")],
        )
    ]
    if not guest_only:
        flows.append(
            Flow(
                id="customer.register",
                title="Ro'yxatdan o'tish",
                stage="start",
                role="customer",
                action="register",
                source="s",
                steps=steps,
            )
        )
    bp = Blueprint(
        project="t",
        base_url=HttpUrl("http://127.0.0.1:8800/"),
        source="code",
        generated_at=NOW,
        generator="test",
        policy=Policy(target_role="customer"),
        roles=roles,
        flows=flows,
        nav=[{"label": "Ro'yxat", "path": "/register"}],
    )
    run = tmp / "run"
    save_json(run / "blueprint.json", bp)
    els = [
        Element(
            marker=1,
            role="textbox",
            name="Email",
            bbox=BBox(x=400, y=300, w=300, h=40),
            selector=Target(label="Email"),
            kind="input",
        ),
        Element(
            marker=2,
            role="button",
            name="Yuboriş",
            bbox=BBox(x=400, y=400, w=120, h=40),
            selector=Target(role="button", name="Yuboriş"),
            kind="button",
        ),
    ]
    states = []
    for sid, idx in (("s001", 1), ("s002", 2), ("s003", 3), ("s004", 1)):
        _image(run / "capture" / "images" / f"{sid}_clean.png", sid)
        _image(run / "capture" / "images" / f"{sid}_som.png", sid)
        states.append(
            State(
                id=sid,
                hash=sid,
                url="http://127.0.0.1:8800/register",
                title="t",
                flow_id="guest.page.home" if sid == "s004" else "customer.register",
                step_index=idx,
                account="A",
                images={"clean": f"images/{sid}_clean.png", "som": f"images/{sid}_som.png"},
                elements=els,
            )
        )
    results = [FlowResult(flow_id="guest.page.home", status="verified", state_ids=["s004"])]
    if not guest_only:
        results.append(
            FlowResult(
                flow_id="customer.register", status="verified", state_ids=["s001", "s002", "s003"]
            )
        )
    else:
        states = [s for s in states if s.id == "s004"]
    cap = CaptureRun(
        run_id="r",
        blueprint_hash="h",
        role="customer",
        role_label="Mijoz",
        base_url=HttpUrl("http://127.0.0.1:8800/"),
        environment="staging",
        started_at=NOW,
        flows=results,
        states=states,
    )
    save_json(run / "capture" / "capture.json", cap)
    return run


def test_manual_has_nine_sections_and_renders(tmp_path: Path) -> None:
    run = make_run(tmp_path)
    manual, stats = asyncio.run(write_manual(run, FakeProvider()))

    assert [s.stage for s in manual.sections][:9] == [
        "start",
        "core",
        "manage",
        "social",
        "payment",
        "settings",
        "exit",
        "reference",
        "faq",
    ]
    start = manual.sections[0]
    assert "«Mijoz» roli uchun" in start.intro and "ro'yxatdan" in start.intro
    article = start.articles[0]
    assert article.steps[1].text == "«Email» maydoniga email manzilingizni kiriting ①."
    assert article.steps[2].markers == [2] and "«Yuboriş»" in article.steps[2].text
    assert stats.calls > 0 and manual.coverage.percent

    result = build(run, {"html", "docx"})
    html = result.files["html"].read_text(encoding="utf-8")
    # the reader sees only the sections the role can do something in, numbered 1, 2, 3...
    shown = [
        s
        for s in manual.sections
        if s.articles
        or (s.stage == "reference" and manual.reference)
        or (s.stage == "faq" and manual.faq)
    ]
    for n, section in enumerate(shown, 1):
        name = section.title.split(". ", 1)[1]
        assert str(escape(f"{n}. {name}")) in html
    assert "Hisobni o" not in html  # an empty section is left out
    assert (result.out_dir / "html" / "assets" / "search_index.json").is_file()
    with zipfile.ZipFile(result.files["docx"]) as zf:
        document = zf.read("word/document.xml").decode("utf-8")
    assert document.count('w:val="Heading1"') == len(shown) + 1  # + Mundarija


def test_guest_only_site_still_has_nine_sections(tmp_path: Path) -> None:
    run = make_run(tmp_path, guest_only=True)
    manual, _ = asyncio.run(write_manual(run, FakeProvider()))
    empty = [s for s in manual.sections if s.empty_reason]

    assert len([s for s in manual.sections if s.stage != "unverified"]) == 9
    assert {s.stage for s in empty} >= {"start", "manage", "social", "payment", "exit"}
    assert all("topilmadi" in s.intro for s in empty)
    reasons = [i.reason for i in manual.coverage.items if i.kind == "section" and not i.covered]
    assert reasons and all(reasons)


def test_validate_names_in_both_alphabets() -> None:
    known = known_set(["Yuboriş", "Özbekça", "Ro'yxatdan o'tish"])

    assert name_matches("Yuborish", known)
    assert name_matches("O'zbekcha", known)
    soft, hard = check_text("«Yuborish» tugmasini bosing, keyin «Mavjud emas».", known, [])
    assert soft == ["«Mavjud emas» nomi sahifada topilmadi"] and hard == []
    _, hard = check_text("Admin panelga kiring: ali@mail.uz", known, [])
    assert len(hard) == 2


def test_step_templates() -> None:
    fill = Step(
        action="fill", target=Target(label="Parol"), data="fake:password", rules="min:8|max:64"
    )
    phone = Step(action="fill", target=Target(label="Telefon raqami"), data="fake:phone_uz")
    confirm = Step(action="click", target=Target(role="button", name="Ha"), confirm=True)

    assert (
        step_sentence(fill, 3, None)
        == "«Parol» maydoniga parolingizni (kamida 8 ta belgi) kiriting ③."
    )
    assert "+998901234567" in (step_sentence(phone, None, None) or "")
    assert step_sentence(confirm, 1, None) == "Tasdiqlash oynasida «Ha» tugmasini bosing ①."
    assert step_sentence(Step(action="expect_url", path="/x"), None, None) is None


def test_marker_lookup_tolerates_alphabets() -> None:
    state = State(
        id="s",
        hash="h",
        url="u",
        title="t",
        account="A",
        images={"clean": "a", "som": "b"},
        elements=[
            Element(
                marker=4,
                role="button",
                name="Yuboriş",
                bbox=BBox(x=0, y=0, w=1, h=1),
                selector=Target(css="b"),
                kind="button",
            )
        ],
    )
    step = Step(action="click", target=Target(role="button", name="Yuboriş"))

    assert element_marker(state, step) == 4
    assert normalize_uz("Yuboriş") == "yuborish"


def test_cache_hit_skips_the_provider(tmp_path: Path) -> None:
    provider = FakeProvider()
    cache = LLMCache(tmp_path)
    req = LLMRequest(task="faq", system="s", prompt="p")
    from yoriqnoma_core.writer.answers import FAQAnswer

    first = asyncio.run(cached_generate(provider, cache, req, FAQAnswer, "1"))
    second = asyncio.run(cached_generate(provider, cache, req, FAQAnswer, "1"))

    assert not first.cached and second.cached
    assert len(provider.calls) == 1
    asyncio.run(cached_generate(provider, cache, req, FAQAnswer, "2"))
    assert len(provider.calls) == 2  # new prompt version -> new call


@pytest.mark.slow
def test_pdf_and_js_search_normalization(tmp_path: Path) -> None:
    from playwright.sync_api import sync_playwright

    run = make_run(tmp_path)
    asyncio.run(write_manual(run, FakeProvider()))
    result = build(run, {"html", "pdf"})
    assert result.files["pdf"].stat().st_size > 1000
    samples = ["Öçiriş", "O‘CHIRISH", "oʻchirish", "Yuboriş", "Tölaş", "  Ğalaba  ", "Şahar"]
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.goto(result.files["html"].resolve().as_uri())
        got = [page.evaluate("s => window.normalizeUz(s)", s) for s in samples]
        browser.close()
    assert got == [normalize_uz(s) for s in samples]


@pytest.mark.llm
def test_ollama_answers_in_schema() -> None:
    from yoriqnoma_core.writer.answers import FlowDescription
    from yoriqnoma_core.writer.providers import OllamaProvider

    provider = OllamaProvider()
    provider.check()
    req = LLMRequest(
        task="describe_flow",
        system="O'zbek tilida yozing.",
        prompt="Vazifa: «Ro'yxatdan o'tish». purpose va notes yozing.",
    )
    result = asyncio.run(provider.generate(req, FlowDescription))

    assert result.data.purpose


def test_manual_example_still_valid() -> None:
    path = (
        Path(__file__).resolve().parents[4]
        / "docs"
        / "schemas"
        / "examples"
        / "manual.example.json"
    )
    if path.exists():
        Manual.model_validate_json(path.read_text(encoding="utf-8"))


# --- T30: tours, GIF, changelog, stable fakes -----------------------------------

T30_KEY = b"k" * 32


def _with_css(run: Path) -> None:
    capture_path = run / "capture" / "capture.json"
    cap = load_json(capture_path, CaptureRun)
    for state in cap.states:
        state.elements = [
            e.model_copy(update={"css": "#email" if e.marker == 1 else "form > button"})
            for e in state.elements
        ]
        state.url = "http://127.0.0.1:8800/register/42"  # a record of the test account
    save_json(capture_path, cap)


def test_tour_and_gif_exports(tmp_path: Path) -> None:
    run = make_run(tmp_path)
    _with_css(run)
    asyncio.run(write_manual(run, FakeProvider()))

    result = build(run, {"html", "tour", "gif"})

    tours = json.loads(result.files["tour"].read_text(encoding="utf-8"))
    steps = tours["customer.register"]["steps"]
    assert steps[1]["path"] == "/register/:id" and steps[1]["element"] == "#email"
    assert steps[2]["element"] == "form > button"
    assert "«Yuboriş»" in steps[2]["popover"]["description"]
    assert "②" not in steps[2]["popover"]["description"]  # image markers are not in tours
    loader = (result.out_dir / "tour" / "tour.js").read_text(encoding="utf-8")
    assert "YoriqnomaTour" in loader and "customer.register" in loader
    steps_flow = "customer.register"
    gif = result.out_dir / "gif" / f"{steps_flow}.gif"
    manual = load_json(run / "manual.json", Manual)
    article = next(a for s in manual.sections for a in s.articles if a.flow_id == steps_flow)
    # the manual shows one picture a function; the GIF still walks through the steps' screens
    assert sum(1 for st in article.steps if st.image) == 1
    screens = {(st.state_id, tuple(st.markers)) for st in article.steps if st.state_id}
    with Image.open(gif) as img:
        frames = int(getattr(img, "n_frames", 1))
        assert 2 <= frames <= len(screens) and img.width == 960
    assert "pdf" not in result.files  # only what was asked


def test_changelog_against_previous_run(tmp_path: Path) -> None:
    old = make_run(tmp_path / "a")
    asyncio.run(write_manual(old, FakeProvider()))
    same = tmp_path / "b" / "run"
    shutil.copytree(old, same)
    assert compare(old, same).empty

    new = tmp_path / "c" / "run"
    shutil.copytree(old, new)
    cap = load_json(new / "capture" / "capture.json", CaptureRun)
    extra = Element(
        marker=3,
        role="link",
        name="Parolni unutdingizmi?",
        bbox=cap.states[0].elements[0].bbox,
        selector=Target(role="link", name="Parolni unutdingizmi?"),
        kind="link",
    )
    first: State = cap.states[0]
    cap.states[0] = first.model_copy(update={"elements": [*first.elements, extra]})
    cap.flows.append(FlowResult(flow_id="guest.page.about", status="verified", state_ids=[]))
    save_json(new / "capture" / "capture.json", cap)

    changes = compare(old, new)
    assert changes.changed_screens == ["customer.register"]
    assert changes.added_flows == ["guest.page.about"]
    assert changes.unchanged == 1
    path = write_changelog(old, new)
    assert path is not None
    text = path.read_text(encoding="utf-8")
    assert "Ekrani o'zgargan vazifalar" in text and "Yangi vazifalar" in text
    assert "Ro'yxatdan o'tish" in text


def test_fakes_stay_the_same_within_a_scope() -> None:
    first = DataGen("s", "run-1", T30_KEY)
    update = DataGen("s", "run-2", T30_KEY, scope="run-1")
    other = DataGen("s", "run-3", T30_KEY)

    real = "Dilnoza Karimova"
    assert first.substitute("name", real) == update.substitute("name", real)
    assert first.substitute("name", real) != other.substitute("name", real)
    assert (
        update.identity("customer", "A", "x.test").email
        != first.identity("customer", "A", "x.test").email
    )  # each run still signs up its own fresh test accounts


# --- T21: final review (Claude: Opus) -----------------------------------------------


def test_final_review_applies_only_clean_corrections(tmp_path: Path) -> None:
    from typing import Any

    from yoriqnoma_core.writer.providers import LLMResult
    from yoriqnoma_core.writer.review import Correction, ReviewAnswer

    class ReviewingFake(FakeProvider):
        def capabilities(self) -> set[str]:
            return {"vision", "json_schema", "final_review"}

        def model_for(self, task: str) -> str:
            return "reviewer" if task == "final_review" else self.model

        async def generate(self, req: LLMRequest, schema: Any) -> Any:
            if req.task != "final_review":
                return await super().generate(req, schema)
            fixes = [
                Correction(
                    flow_id="customer.register",
                    field="purpose",
                    text="Saytda yangi hisob ochish uchun.",
                ),
                Correction(flow_id="customer.register", field="note", index=9, text="Ortiqcha."),
                Correction(flow_id="nope", field="purpose", text="Yo'q maqola."),
            ]
            return LLMResult(data=ReviewAnswer(corrections=fixes), model="reviewer")

    run = make_run(tmp_path)
    manual, stats = asyncio.run(write_manual(run, ReviewingFake()))

    register = next(
        a for s in manual.sections for a in s.articles if a.flow_id == "customer.register"
    )
    assert register.purpose == "Saytda yangi hisob ochish uchun."
    assert stats.review_fixes == 1  # the bad note index and the unknown flow are skipped
    assert manual.models[-1] == "reviewer"
    saved = load_json(run / "manual.json", Manual)
    assert saved.sections[0].articles[0].purpose == register.purpose


def test_coverage_report_warns_for_mode_b(tmp_path: Path) -> None:
    """T27: a manual from mode B says it covers only what the site itself showed."""
    from yoriqnoma_core.render import render_coverage

    example = Path(__file__).resolve().parents[4] / "docs" / "schemas" / "examples"
    manual = Manual.model_validate_json((example / "manual.example.json").read_text("utf-8"))
    (tmp_path / "html").mkdir()
    for mode, warned in (("local", False), ("A", False), ("B", True), ("A+B", True)):
        page = render_coverage(manual.model_copy(update={"source_mode": mode}), tmp_path)
        assert ("faqat sayt orqali topilgan" in page.read_text("utf-8")) is warned, mode


# --- quality of the text (leaked markup, page names, coverage, dates) ---
LEAKED = (
    "Ushbu bo'lim fikr almashish haqida. </intro> <tasks> <task>Sharh yuboring.</task> </tasks>"
)
RUN_ON = (
    "Boshlash uchun: 1. Ro'yxatdan o'tish - tugmani bosing. 2. Tizimga kirish - kirishni bosing."
)


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        (LEAKED, "hard"),
        ("Natija **qalin** ko'rinadi.", "hard"),
        ("```json {}```", "hard"),
        (RUN_ON, "hard"),
        ("Bu bo'lim haqida." + chr(10) * 2 + "Ikkinchi abzas.", "hard"),
        ("Ushbu bo'limda buyurtma berasiz. 2. Asosiy ishlar Siz katalogni ko'rasiz.", "hard"),
        ("Siz #4 raqamli buyurtmani to'laysiz.", "soft"),
    ],
)
def test_format_problems_are_found(text: str, kind: str) -> None:
    soft, hard = check_text(text, set(), [])
    assert hard if kind == "hard" else soft, (text, soft, hard)


@pytest.mark.parametrize(
    "text",
    [
        "«Miqdor» maydoniga 1 dan 99 gacha son kiriting.",
        "Parol kamida 8 ta belgidan iborat bo'lishi kerak. 2 marta kiriting.",
        "Emailingizga kelgan 6 xonali kodni kiriting.",
        "Narxi 1.250.000 so'm.",
    ],
)
def test_plain_sentences_pass_the_format_checks(text: str) -> None:
    soft, hard = check_text(text, {"miqdor"}, [])
    assert not hard and not [s for s in soft if "yozuv raqami" in s]


def test_leaked_markup_is_replaced_by_a_template_intro(tmp_path: Path) -> None:
    fixtures = tmp_path / "llm"
    (fixtures / "section_intro").mkdir(parents=True)
    (fixtures / "section_intro" / "default.json").write_text(
        json.dumps({"intro": LEAKED}), encoding="utf-8"
    )
    run = make_run(tmp_path)
    manual, stats = asyncio.run(write_manual(run, FakeProvider(fixtures)))

    intros = [s.intro for s in manual.sections if s.articles]
    assert intros and all("<" not in text and "</" not in text for text in intros)
    assert stats.fallbacks >= 1  # the template sentence was used, nothing leaked


def test_run_on_list_is_replaced_by_a_template_intro(tmp_path: Path) -> None:
    fixtures = tmp_path / "llm"
    (fixtures / "section_intro").mkdir(parents=True)
    (fixtures / "section_intro" / "default.json").write_text(
        json.dumps({"intro": RUN_ON}), encoding="utf-8"
    )
    manual, _ = asyncio.run(write_manual(make_run(tmp_path), FakeProvider(fixtures)))

    assert all("1. Ro'yxatdan" not in s.intro for s in manual.sections)


def test_page_heading_reads_h1_and_drops_record_numbers() -> None:
    from yoriqnoma_schemas import State

    def state(aria: str) -> State:
        return State(
            id="s",
            hash="h",
            url="http://x/",
            title="Demo",
            flow_id=None,
            step_index=None,
            account="A",
            images={"clean": "a.png", "som": "b.png"},
            elements=[],
            aria=aria,
        )

    assert page_heading(state('- heading "Buyurtmalarim" [level=1]')) == "Buyurtmalarim"
    assert page_heading(state("- 'heading \"Buyurtma #4 Yangi\" [level=1]'")) == "Buyurtma"
    assert page_heading(state('- heading "Kichik" [level=2]')) is None
    assert page_heading(None) is None


def test_reference_names_pages_and_lists_the_common_menu_once(tmp_path: Path) -> None:
    run = make_run(tmp_path)
    capture = load_json(run / "capture" / "capture.json", CaptureRun)
    base = capture.states[0]
    menu = [
        base.elements[0].model_copy(update={"marker": 10 + i, "name": n})
        for i, n in enumerate(["Katalog", "Kirish", "Profil"])
    ]
    pages = {"/a": "Birinchi", "/b": "Ikkinchi", "/c": "Uchinchi", "/orders/4": "Buyurtma #4 Yangi"}
    states = []
    for i, (path, heading) in enumerate(pages.items()):
        states.append(
            base.model_copy(
                update={
                    "id": f"p{i}",
                    "url": f"http://127.0.0.1:8800{path}",
                    "title": "t",
                    "aria": f'- heading "{heading}" [level=1]',
                    "elements": [*menu, base.elements[0].model_copy(update={"name": f"Maydon{i}"})],
                }
            )
        )
    save_json(
        run / "capture" / "capture.json",
        capture.model_copy(update={"states": [*capture.states, *states]}),
    )
    manual, _ = asyncio.run(write_manual(run, FakeProvider()))

    titles = {e.path: e.page_title for e in manual.reference}
    assert titles["/a"] == "Birinchi" and titles["/c"] == "Uchinchi"
    assert titles["/orders/:id"] == "Buyurtma"  # no list page known: heading without the number
    reference = next(s for s in manual.sections if s.stage == "reference")
    assert all(f"«{n}»" in reference.intro for n in ("Katalog", "Kirish", "Profil"))
    assert "@" not in reference.intro
    assert all("Katalog" not in e.elements for e in manual.reference)
    assert any(e.elements for e in manual.reference)


def test_percent_uses_a_decimal_comma_and_shows_the_weak_group() -> None:
    assert format_percent(100.0) == "100" and format_percent(94.4) == "94,4"
    manual = Manual.model_construct(
        coverage=Coverage(percent={"route": 100.0, "button": 94.4, "total": 100.0}, items=[])
    )
    assert coverage_line(manual) == "100% (tugmalar: 94,4%)"
    full = Manual.model_construct(coverage=Coverage(percent={"route": 100.0, "total": 100.0}))
    assert coverage_line(full) == "100%"


def test_html_shows_local_time_and_pdf_images_are_small(tmp_path: Path) -> None:
    run = make_run(tmp_path)
    manual, _ = asyncio.run(write_manual(run, FakeProvider()))
    manual = manual.model_copy(update={"generated_at": datetime(2026, 11, 10, 20, 0, tzinfo=UTC)})
    save_json(run / "manual.json", manual)
    result = build(run, {"html", "pdf"})

    html = result.files["html"].read_text(encoding="utf-8")
    assert "2026-11-11 01:00" in html  # 20:00 UTC is 01:00 in Uzbekistan
    assert not (result.out_dir / "html" / "index_print.html").exists()
    assert not (result.out_dir / "html" / "images" / "print").exists()
    pdf = result.files["pdf"]
    assert pdf.read_bytes().startswith(b"%PDF") and pdf.stat().st_size > 0


def test_pdf_has_every_picture_of_the_manual(tmp_path: Path) -> None:
    """Pictures load when scrolled to; the printed page is never scrolled."""
    from PIL import Image

    from yoriqnoma_core.render.pdf import html_to_pdf

    run = make_run(tmp_path)
    manual, _ = asyncio.run(write_manual(run, FakeProvider()))
    colours = [(200, 30, 30), (30, 200, 30), (30, 30, 200)]
    for i, colour in enumerate(colours):
        Image.new("RGB", (600, 400), colour).save(tmp_path / f"p{i}.png")
    gap = "<div style='height:9000px'></div>"  # far below what a browser window shows
    page = "".join(f"{gap}<img loading=lazy src=p{i}.png>" for i in range(3))
    index = tmp_path / "page.html"
    index.write_text(f"<!doctype html><body>{page}", encoding="utf-8")
    pdf = html_to_pdf(index, tmp_path / "out.pdf", manual)
    assert pdf.read_bytes().count(b"/Subtype /Image") == 3
    (tmp_path / "p2.png").unlink()
    with pytest.raises(RuntimeError, match=r"p2\.png"):
        html_to_pdf(index, tmp_path / "out.pdf", manual)
