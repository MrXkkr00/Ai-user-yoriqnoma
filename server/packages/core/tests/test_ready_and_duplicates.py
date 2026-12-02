"""Fully loaded pages only (TZ FR-E9) and one article for one function (TZ FR-W8)."""

from __future__ import annotations

from playwright.async_api import Page, Route, async_playwright

from yoriqnoma_core.discovery.urls import family_of
from yoriqnoma_core.explorer.ready import LOADING_TEXT, track, wait_ready
from yoriqnoma_core.writer.duplicates import common_elements, group, screen_of
from yoriqnoma_schemas import BBox, Element, Flow, State, Step, Target

# a site that routes in the fragment and loads each page's data after the change
SPA = """<body><main id=m>Bosh</main><script>
onhashchange = async () => {
  m.textContent = 'Masala yuklanmoqda…';
  if (location.hash == '#/never') return;
  m.textContent = await (await fetch('/api/data')).text();
};
</script></body>"""


async def _open(page: Page) -> None:
    import asyncio

    async def handle(route: Route) -> None:
        if route.request.url.endswith("/api/data"):
            await asyncio.sleep(1.5)
            await route.fulfill(body="To'liq masala")
        else:
            await route.fulfill(body=SPA, content_type="text/html; charset=utf-8")

    await page.route("**/*", handle)
    track(page)
    await page.goto("http://spa.test/")
    assert await wait_ready(page) is None


async def test_waits_for_data_after_a_hash_route_change() -> None:
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        page = await browser.new_page()
        await _open(page)
        await page.goto("http://spa.test/#/x")
        assert await wait_ready(page) is None
        assert await page.inner_text("main") == "To'liq masala"
        await page.goto("http://spa.test/#/never")
        sign = await wait_ready(page, timeout_s=1.5)
        assert sign == "Masala yuklanmoqda…"
        await browser.close()


def test_loading_text_is_not_a_status_name() -> None:
    assert LOADING_TEXT.search("- main: Topshiriqlar yuklanmoqda…")
    assert LOADING_TEXT.search('- heading "Loading..." [level=2]')
    assert LOADING_TEXT.search("  - text: Musobaqalar yuklanmoqda…")
    # content of a page, not a sign: code of a lesson, a sentence that goes on
    assert not LOADING_TEXT.search('- code: print("Loading...")')
    assert not LOADING_TEXT.search(
        "- paragraph: Ekranda Loading... yozuvi chiqsa, biroz kuting va davom eting"
    )
    assert not LOADING_TEXT.search('- cell "Yuklanmoqda"')


def test_addresses_that_differ_in_numbers_are_one_family() -> None:
    assert family_of("/#/problem/m1-l10/p1") == family_of("/#/problem/m2-l4/p7b")
    assert family_of("/documents/order") is None
    assert family_of("/oauth2") is None


def _el(kind: str, name: str) -> Element:
    role = {"link": "link", "input": "textbox"}.get(kind, "button")
    return Element(
        marker=1,
        role=role,
        name=name,
        bbox=BBox(x=0, y=0, w=9, h=9),
        selector=Target(role=role, name=name),
        kind=kind,  # type: ignore[arg-type]
    )


def _page(
    fid: str, path: str, heading: str, *elements: Element, action: str = "view"
) -> tuple[Flow, str, list[State]]:
    flow = Flow(
        id=fid,
        title=fid,
        stage="core",
        role="user",
        action=action,
        source="s",
        steps=[Step(action="goto", path=path)],
    )
    state = State(
        id=fid,
        hash=fid,
        url=f"https://s.uz{path}",
        title="Sayt",
        flow_id=fid,
        step_index=1,
        account="A",
        images={"clean": "a.png", "som": "a.png"},
        elements=[_el("link", "Menyu"), *elements],
        aria=f'- heading "{heading}" [level=1]',
        network=[],
    )
    return flow, path, [state]


def _groups(
    pages: list[tuple[Flow, str, list[State]]], menu: dict[str, str] | None = None
) -> list[set[str]]:
    common = common_elements([s for _, _, states in pages for s in states])
    screens = [screen_of(f, p, st, (menu or {}).get(p), common) for f, p, st in pages]
    return [{m.flow.id for m in g} for g in group([s for s in screens if s])]


def test_records_of_one_kind_are_one_function() -> None:
    check = _el("button", "Tekshirish")
    pages = [
        _page("p1", "/#/problem/m1/p1", "Birinchi masala", check, _el("input", "a")),
        _page("p2", "/#/problem/m1/p2", "Ikkinchi masala", check, _el("input", "b")),
        _page("f1", "/#/fan/mta", "Algoritmlar", _el("button", "1-mavzu: " + "x" * 50)),
        _page("f2", "/#/fan/sia", "Sun'iy intellekt", _el("button", "1-mavzu: " + "y" * 50)),
        _page("r", "/#/ratings", "Reyting"),
    ]
    for page in pages[2:4]:  # the same sentences around different records
        page[2][0].aria += "\n- text: Keyingi dars 80% dan so'ng ochiladi"
    assert _groups(pages) == [{"p1", "p2"}, {"f1", "f2"}, {"r"}]


def test_different_menu_items_and_settings_stay_separate() -> None:
    pages = [
        _page("a", "/documents/order", "Buyruqlar", _el("button", "Qo'shish")),
        _page("b", "/documents/letter", "Xatlar", _el("button", "Qo'shish")),
        _page("c", "/settings/password", "Parol", _el("button", "Parolni saqlash")),
        _page("d", "/settings/notify", "Bildirishnoma", _el("button", "Yoqish")),
    ]
    menu = {"/documents/order": "Buyruqlar", "/documents/letter": "Xatlar"}
    assert _groups(pages, menu) == [{"a"}, {"b"}, {"c"}, {"d"}]


def test_a_form_replaces_the_view_of_its_own_screen() -> None:
    save = _el("button", "Saqlash")
    pages = [
        _page("view", "/profile", "Profil", save),
        _page("form", "/profile", "Profil", save, action="submit"),
        _page("home", "/", "Bosh"),
        _page("mi", "/mi", "Bosh"),
    ]
    assert _groups(pages) == [{"view", "form"}, {"home", "mi"}]


def test_the_same_work_in_another_place_is_one_function() -> None:
    work = [_el("button", n) for n in ("Nusxa olish", "Maslahat 1", "Tekshirish")]
    code = _el("input", "Kod")
    pages = [
        _page("l1", "/lesson/m1-l1", "Kirish", _el("button", "Boshlash")),
        _page("l2", "/lesson/m2-l4", "Saralash", _el("input", "Javob"), _el("button", "Ok")),
        _page("task", "/problem/x", "Masala", *work, code),
        _page("practice", "/lesson/m1-l1/practice", "Amaliy", *work, code, _el("button", "Reja")),
        _page("home", "/", "Bosh"),
    ]
    # a link with a number in it is a record, even when it stands in a menu
    menu = {"/lesson/m1-l1": "1-mashg'ulot", "/lesson/m2-l4": "4-mashg'ulot"}
    assert _groups(pages, menu) == [{"l1", "l2"}, {"task", "practice"}, {"home"}]


def test_sign_in_form_is_compared_before_signing_in() -> None:
    login, path, first = _page("login", "/", "Kirish", _el("input", "Login"), action="login")
    _, _, after = _page("after", "/", "Fanlarim", _el("button", "A"), _el("button", "B"))
    pages = [
        (login, path, first + after),
        _page("home", "/#", "Fanlarim", _el("button", "A"), _el("button", "B")),
        _page("guest", "/login", "Kirish", _el("input", "Login")),
    ]
    assert _groups(pages) == [{"home"}, {"login", "guest"}]


def test_reports_and_lists_that_only_look_alike_stay_separate() -> None:
    """Many business sites: one layout, one set of filter fields, different tables."""
    tools = [_el("button", n) for n in ("Excel", "Qo'shish", "Tozalash")] + [_el("input", "Sana")]
    pages = []
    for head in ("reports", "documents", "info", "cases"):
        for name in ("staff", "money"):
            page = _page(f"{head}.{name}", f"/{head}/{name}", "Tizim nomi", *tools)
            page[2][0].aria += f'\n- columnheader "{head} {name}"'
            pages.append(page)
    apart = [{f.id} for f, _, _ in pages]
    assert _groups(pages) == apart  # not in the menu
    assert _groups(pages, {p: f"{p[1:]} ro'yxati" for _, p, _ in pages}) == apart
    for page in pages:  # nothing loaded in the tables: an empty page proves nothing
        page[2][0].aria = '- heading "Tizim nomi" [level=1]'
    assert _groups(pages, {p: f"{p[1:]} ro'yxati" for _, p, _ in pages}) == apart


def test_numbered_menu_items_with_names_of_their_own_stay_separate() -> None:
    excel = _el("button", "Excel")
    pages = [
        _page("a", "/report/form1", "Xodimlar", excel),
        _page("b", "/report/form2", "Moliya", excel),
        _page("c", "/report/form3", "Bemorlar", excel),
    ]
    menu = {"/report/form1": "1-shakl. Xodimlar", "/report/form2": "2-shakl. Moliya"}
    menu["/report/form3"] = "3-shakl. Bemorlar"
    assert _groups(pages, menu) == [{"a"}, {"b"}, {"c"}]


def test_tabs_of_one_lesson_and_subjects_of_one_layout() -> None:
    def rich(page: tuple[Flow, str, list[State]], *texts: str) -> tuple[Flow, str, list[State]]:
        page[2][0].aria += "".join(f"\n- text: {t}" for t in texts)
        return page

    parts = ("Keyingi dars 80% dan so'ng ochiladi", "umumiy o'zlashtirish", "joriy guruh")
    pages = [
        rich(_page("algo", "/fan/algo", "Algoritmlar"), *parts, "Algoritmlar haqida"),
        rich(_page("ai", "/fan/ai", "Sun'iy intellekt"), *parts, "Intellekt haqida"),
        # one lesson has several tabs: its heading stands on four pages and is still its own
        *[
            rich(_page(f"l{i}", f"/lesson/x{tab}", "Saralash", _el("button", "Reja")), "Matn bir")
            for i, tab in enumerate(("", "/lecture"))
        ],
        *[
            rich(_page(f"t{i}", f"/lesson/x/{tab}", "Saralash", _el("button", tab)), tab)
            for i, tab in enumerate(("guided", "practice"))
        ],
        *[_page(f"o{i}", f"/other{n}", f"Boshqa {n}") for i, n in enumerate("abcdefghij")],
    ]
    menu = {"/fan/algo": "Algoritmlar", "/fan/ai": "Sun'iy intellekt"}
    menu |= {"/lesson/x": "Mashg'ulot", "/lesson/x/lecture": "Ma'ruza"}
    found = _groups(pages, menu)
    assert {"algo", "ai"} in found and {"l0", "l1"} in found
    assert {"t0"} in found and {"t1"} in found


def test_menu_labels_lose_arrows_numbers_and_progress() -> None:
    from yoriqnoma_core.writer.assemble import clean_label

    assert clean_label("← 1.1-mashg'ulot (80% kerak)") == "1.1-mashg'ulot"
    assert clean_label("2 Tushuntirish va vazifalar 0%") == "Tushuntirish va vazifalar"
    assert clean_label("✉ Xabarlar") == "Xabarlar"
    assert clean_label("086-shakl") == "086-shakl" and clean_label("1-ilova") == "1-ilova"
    assert clean_label("«Yangi» ariza") == "«Yangi» ariza" and clean_label("→") == "→"
