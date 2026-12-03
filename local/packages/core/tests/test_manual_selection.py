"""A printed manual of the main functions: names, order, error screens, page budget."""

from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime
from pathlib import Path

from PIL import Image
from pydantic import HttpUrl

from yoriqnoma_core.render import build, output_name, site_name
from yoriqnoma_core.writer import write_manual
from yoriqnoma_core.writer.assemble import (
    ARTICLES_PER_PAGE,
    FIXED_PAGES,
    MAX_FUNCTIONS,
    MAX_PAGES,
    RESULT_STEP,
    function_room,
    one_picture,
    only_can,
)
from yoriqnoma_core.writer.providers import FakeProvider
from yoriqnoma_core.writer.templates_uz import EMPTY_SECTION
from yoriqnoma_schemas import (
    BBox,
    Blueprint,
    CaptureRun,
    Element,
    Flow,
    FlowResult,
    Manual,
    Policy,
    RoleInfo,
    State,
    Step,
    StepText,
    Target,
    load_json,
    save_json,
)

NOW = datetime(2026, 11, 12, tzinfo=UTC)
SITE = "Sayt"  # a single-page app: one <title> on every page
NOT_FOUND = '- img "404"\n- heading "Opps!!!" [level=1]\n- heading "Sahifa topilmadi" [level=4]'
EMPTY = '- table:\n  - row "Ma\'lumot topilmadi"'
FIELD = Element(
    marker=1,
    role="textbox",
    name="Login",
    bbox=BBox(x=10, y=10, w=100, h=20),
    selector=Target(label="Login"),
    kind="input",
)


def _png(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (640, 400), "white").save(path)


def letters(i: int) -> str:
    return chr(97 + i) if i < 26 else letters(i // 26 - 1) + chr(97 + i % 26)


def make_site(tmp: Path, groups: dict[str, int], special: dict[str, str] | None = None) -> Path:
    """A site whose menu has ``groups`` (segment -> number of pages), all titled «Sayt».

    ``special`` marks a path as "404", "empty" or "technical" (an untranslated menu name).
    """
    special = special or {}
    run = tmp / "run"
    nav: list[dict[str, str]] = []
    flows = [
        Flow(
            id="user.login",
            title="Tizimga kirish",
            stage="start",
            role="user",
            action="login",
            source="s",
            steps=[
                Step(action="goto", path="/"),
                Step(action="fill", target=Target(label="Login"), data="fake:email"),
                Step(action="click", target=Target(role="button", name="Kirish")),
                Step(action="expect_url", path="re:^(?!.*/login/?$).*"),
            ],
        )
    ]
    states: list[State] = []
    results: list[FlowResult] = []

    def state(sid: str, path: str, aria: str, step: int | None, elements: list[Element]) -> State:
        for kind in ("clean", "som"):
            _png(run / "capture" / "images" / f"{sid}_{kind}.png")
        return State(
            id=sid,
            hash=sid,
            url=f"https://site.uz{path}",
            title=SITE,
            flow_id=None,
            step_index=step,
            account="A",
            images={"clean": f"images/{sid}_clean.png", "som": f"images/{sid}_som.png"},
            elements=elements,
            aria=aria,
        )

    login_states = [state(f"login{i}", "/", "", i, [FIELD]) for i in (1, 2, 3, 4)]
    states += login_states
    results.append(
        FlowResult(flow_id="user.login", status="verified", state_ids=[s.id for s in login_states])
    )
    for head, count in groups.items():
        for i in range(count):
            word = letters(i)  # a number would make the pages records of one kind
            path = f"/{head}/p{word}"
            kind = special.get(path, "")
            label = (
                f"{head.title()}PageNo{word}List"
                if kind == "technical"
                else f"{head} {word}-ro'yxat"
            )
            nav.append({"label": label, "path": path})
            fid = f"user.page.{head}_p{word}"
            flows.append(
                Flow(
                    id=fid,
                    title=SITE,
                    stage="core",
                    role="user",
                    action="view",
                    requires=["user.login"],
                    source="s",
                    steps=[Step(action="goto", path=path), Step(action="expect_url", path=path)],
                )
            )
            aria = NOT_FOUND if kind == "404" else EMPTY if kind == "empty" else "- table"
            sid = f"{head}{i}"
            states.append(state(sid, path, aria, 1, []))
            results.append(FlowResult(flow_id=fid, status="verified", state_ids=[sid]))
    bp = Blueprint(
        project="Sinov",
        base_url=HttpUrl("https://site.uz/"),
        source="discovered",
        generated_at=NOW,
        generator="test",
        policy=Policy(target_role="user"),
        roles=[
            RoleInfo(id="guest", label="Mehmon", kind="guest", reason="r", source="s"),
            RoleInfo(id="user", label="Foydalanuvchi", kind="role", reason="r", source="s"),
        ],
        flows=flows,
        nav=nav,
    )
    save_json(run / "blueprint.json", bp)
    save_json(
        run / "capture" / "capture.json",
        CaptureRun(
            run_id="r",
            blueprint_hash="h",
            role="user",
            base_url=HttpUrl("https://site.uz/"),
            environment="staging",
            started_at=NOW,
            flows=results,
            states=states,
        ),
    )
    return run


def _write(run: Path) -> Manual:
    manual, _ = asyncio.run(write_manual(run, FakeProvider()))
    return manual


def _articles(manual: Manual, stage: str) -> list[str]:
    section = next(s for s in manual.sections if s.stage == stage)
    return [a.flow_id for a in section.articles]


def test_functions_are_named_after_the_menu_not_the_site(tmp_path: Path) -> None:
    manual = _write(make_site(tmp_path, {"docs": 3}))
    core = next(s for s in manual.sections if s.stage == "core")
    assert [a.title for a in core.articles] == [
        "docs a-ro'yxat",
        "docs b-ro'yxat",
        "docs c-ro'yxat",
    ]
    assert all(SITE not in a.title for s in manual.sections for a in s.articles)


def test_error_screens_are_left_out_and_reported(tmp_path: Path) -> None:
    manual = _write(make_site(tmp_path, {"docs": 3}, {"/docs/pb": "404"}))
    assert "user.page.docs_pb" not in _articles(manual, "core")
    omitted = [i for i in manual.coverage.items if i.kind == "omitted"]
    assert [(i.key, i.reason) for i in omitted] == [
        ("docs b-ro'yxat", "sayt xato sahifasini ko'rsatdi (404/403)")
    ]
    assert all(e.path != "/docs/pb" for e in manual.reference)


def test_many_functions_fit_the_page_budget_in_menu_order(tmp_path: Path) -> None:
    groups = {"dashboard": 2, "docs": 70, "info": 60, "reports": 3}
    special = {"/info/pa": "technical", "/docs/pa": "empty"}
    manual = _write(make_site(tmp_path, groups, special))
    room = function_room(MAX_PAGES)
    assert room == min((MAX_PAGES - FIXED_PAGES) * ARTICLES_PER_PAGE, MAX_FUNCTIONS)
    start, core = _articles(manual, "start"), _articles(manual, "core")
    assert start == ["user.login"]  # sign-in first
    assert len(start) + len(core) == room
    # every menu group is in the manual, the small ones whole
    for head in groups:
        assert any(f".{head}_" in fid for fid in core)
    assert {f"user.page.reports_p{letters(i)}" for i in range(3)} <= set(core)
    # an empty list and an untranslated menu name give way to the others
    assert "user.page.docs_pa" not in core and "user.page.info_pa" not in core
    # the site's menu order
    nav = [f"user.page.{h}_p{letters(i)}" for h, n in groups.items() for i in range(n)]
    assert core == [fid for fid in nav if fid in core]
    omitted = [i for i in manual.coverage.items if i.kind == "omitted"]
    assert len(omitted) == sum(groups.values()) - len(core)
    assert all(f"{MAX_PAGES} varoq" in (i.reason or "") for i in omitted)
    assert len(manual.reference) == len(core) + 1  # the pages of the chosen functions and "/"


def test_one_picture_a_function_with_all_markers_of_its_screen() -> None:
    steps = [
        StepText(n=1, text="Sahifani oching.", image="a.png", state_id="a"),
        StepText(n=2, text="Loginni yozing.", image="a.png", markers=[1], state_id="a"),
        StepText(n=3, text="«Kirish» ni bosing.", image="a.png", markers=[2], state_id="a"),
        StepText(n=4, text=RESULT_STEP, image="b.png", state_id="b"),
    ]
    out = one_picture(steps)
    assert [st.image for st in out] == [None, "a.png", None]
    assert out[1].markers == [1, 2]
    assert [st.n for st in out] == [1, 2, 3]
    assert RESULT_STEP not in [st.text for st in out]  # no picture left for "see the result"


def test_slides_one_function_each_with_one_picture(tmp_path: Path) -> None:
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    run = make_site(tmp_path, {"docs": 3, "reports": 2}, {"/docs/pb": "404"})
    _write(run)
    result = build(run, {"pptx"})
    manual = load_json(run / "manual.json", Manual)
    capture = load_json(run / "capture" / "capture.json", CaptureRun)
    # the file says whom it is for: «<role> uchun <site> sayti yo'riqnomasi.pptx»
    expected = f"{manual.role_label} uchun {site_name(str(capture.base_url))} sayti yo'riqnomasi"
    assert result.files["pptx"].name == f"{expected}.pptx"
    deck = Presentation(str(result.files["pptx"]))
    slides = list(deck.slides)
    functions = 1 + 4  # sign-in and the pages without the 404 one
    pictures = [
        sum(1 for sh in slide.shapes if sh.shape_type == MSO_SHAPE_TYPE.PICTURE) for slide in slides
    ]
    assert pictures.count(1) == functions and set(pictures) == {0, 1}
    texts = " ".join(sh.text_frame.text for s in slides for sh in s.shapes if sh.has_text_frame)
    assert "docs c-ro'yxat" in texts and re.search(rf"\b{SITE}\b", texts) is None
    assert "Qamrov" not in texts and "gemma" not in texts.lower()
    # only what the role can do: the sections with functions and the reference table,
    # numbered without gaps; a section the site has nothing for is not in the deck
    assert EMPTY_SECTION not in texts
    for title in ("1. Boshlash", "2. Asosiy ishlar", "3. Imkoniyatlar ma'lumotnomasi"):
        assert title in texts
    assert "Sozlamalar va xavfsizlik" not in texts
    tables = [sh for s in slides for sh in s.shapes if sh.has_table]
    names = [tables[0].table.cell(i, 0).text for i in range(1, len(tables[0].table.rows))]
    assert names == [e.page_title for e in manual.reference]
    # the table fills the slide down to the footer: its rows share the whole height
    table = tables[0]
    from yoriqnoma_core.render.pptx import AREA_HEIGHT

    filled = sum(row.height for row in table.table.rows) / 914400
    assert abs(filled - AREA_HEIGHT) < 0.05


def test_cannot_sentences_are_left_out() -> None:
    text = (
        "Bu sahifada arizalarni ko'rasiz. Tahrirlash imkoniyati yo'q. "
        "Filtr bilan qidirish mumkin. Eksport funksiyasi mavjud emas."
    )
    assert only_can(text) == "Bu sahifada arizalarni ko'rasiz. Filtr bilan qidirish mumkin."
    assert only_can("Bu bo'limda hech narsa topilmadi.") == ""


def test_the_deck_stays_within_a_hundred_slides(tmp_path: Path) -> None:
    from yoriqnoma_core.render import build_context
    from yoriqnoma_core.render.pptx import MAX_SLIDES, plan_slides

    run = make_site(tmp_path, {"docs": 70, "info": 60})
    manual = _write(run)
    capture = load_json(run / "capture" / "capture.json", CaptureRun)
    ctx, _ = build_context(manual, capture, run / "capture", tmp_path / "html")
    plan = plan_slides(ctx)
    assert len(plan) + 1 <= MAX_SLIDES  # with the cover
    assert sum(1 for p in plan if p[0] == "function") == function_room(MAX_PAGES)


def test_the_manual_a_person_reads_has_no_developer_details(tmp_path: Path) -> None:
    run = make_site(tmp_path, {"docs": 2})
    path = run / "capture" / "capture.json"
    capture = load_json(path, CaptureRun)
    for result in capture.flows:  # a check that failed: its technical reason is for the developer
        if result.flow_id == "user.page.docs_pb":
            result.status = "failed"
            result.reason = "2-qadam (expect_url /docs/pb): kutilgan sahifa ochilmadi"
    save_json(path, capture)
    manual = _write(run)
    html = (build(run, {"html"}).files["html"]).read_text(encoding="utf-8")
    for developer in ("Model:", "Qamrov:", "tekshirilsin", "expect_url", "Tekshirilmagan"):
        assert developer not in html
    report = [i for i in manual.coverage.items if i.kind == "omitted"]
    assert any("expect_url" in (i.reason or "") for i in report)  # it is in the coverage report


def test_print_pictures_lose_only_a_little_empty_top_and_bottom() -> None:
    from PIL import ImageDraw

    from yoriqnoma_core.render.images import trim_rows

    picture = Image.new("RGB", (1280, 800), "white")
    draw = ImageDraw.Draw(picture)
    for y in range(40, 560, 20):  # a table at the top; the rest of the page is empty
        draw.line((20, y, 1260, y), fill="black")
    draw.text((30, 45), "Arizalar", fill="black")
    out = trim_rows(picture)
    assert out.size == (1280, 640)  # 2:1 at most, a fifth of the height cut
    assert out.getbbox() is not None
    kept = out.convert("L").crop((0, 0, 1280, 540)).getextrema()
    assert kept[0] == 0  # the table is kept whole: the empty bottom went
    assert trim_rows(Image.new("RGB", (1280, 500), "white")).size == (1280, 500)  # wide: untouched


def test_reference_rows_are_spread_evenly_over_the_slides() -> None:
    from yoriqnoma_core.render.pptx import _chunks

    rows = [(f"Sahifa {i}", "Qisqa tavsif.") for i in range(31)]
    parts = _chunks(rows, lambda row: 0.5, 5.5)  # 11 rows a slide at most
    assert len(parts) == 3 and [len(p) for p in parts] == [11, 11, 9]  # not 11, 11, 11 and 1
    assert [r for p in parts for r in p] == rows  # nothing lost, the order kept


def test_output_name_says_whom_the_manual_is_for(tmp_path: Path) -> None:
    run = make_site(tmp_path, {"docs": 1}, {})
    _write(run)
    manual = load_json(run / "manual.json", Manual)
    assert site_name("https://www.kun.uz/news?id=1") == "Kun.uz"
    manual.role_label = "talaba"
    assert output_name(manual, "https://freecity.uz").startswith("Talaba uchun Freecity.uz")
    manual.role_label = "Menejer"
    assert output_name(manual, "https://kun.uz/") == "Menejer uchun Kun.uz sayti yo'riqnomasi"
    manual.role_label = 'Sotuv: "menejer"/bosh'  # nothing Windows refuses in a file name
    assert (
        output_name(manual, "https://kun.uz")
        == "Sotuv menejer bosh uchun Kun.uz sayti yo'riqnomasi"
    )
    # a second render with another role replaces the documents instead of adding to them
    build(run, {"docx"})
    first = sorted(p.name for p in (run / "dist").glob("*.docx"))
    data = load_json(run / "manual.json", Manual)
    data.role_label = "Kuryer"
    (run / "manual.json").write_text(data.model_dump_json(), encoding="utf-8")
    build(run, {"docx"})
    second = sorted(p.name for p in (run / "dist").glob("*.docx"))
    assert len(first) == len(second) == 1 and second[0].startswith("Kuryer uchun ")


def test_pptx_site_paths_are_links() -> None:
    from yoriqnoma_core.render.pptx import link_parts

    text = "1. Saytda /#/problem/m1-l12/p3 sahifasini oching."
    parts = link_parts(text, "https://example.uz/")
    full = "https://example.uz/#/problem/m1-l12/p3"
    assert "".join(piece for piece, _ in parts) == f"1. Saytda {full} sahifasini oching."
    assert [(piece, url) for piece, url in parts if url] == [(full, full)]
    # a path at the end of a sentence leaves the full stop out of the link
    assert [u for _, u in link_parts("Oching: /app/orders.", "http://h.uz") if u] == [
        "http://h.uz/app/orders"
    ]
    # no site, no links; «a/b» or «Ism/familiya» in a word is not a path
    assert link_parts(text, None) == [(text, None)]
    assert all(u is None for _, u in link_parts("Ism/familiya va 1/2", "http://h.uz"))


def test_the_marker_is_on_the_row_that_was_used() -> None:
    from yoriqnoma_core.writer.assemble import same_place

    row = "tr:nth-of-type({}) > td:nth-of-type(3) > button:nth-of-type(2)"
    pressed = "#rows > " + row.format(3)
    assert same_place("tbody > " + row.format(3), pressed)
    assert not same_place("tbody > " + row.format(1), pressed)
    assert same_place("#ok", "#ok") and not same_place("#ok", "#no")
    assert not same_place(None, pressed)
