"""Faults of the site: what counts as one, and that no real person's data is written."""

from __future__ import annotations

from pathlib import Path

from yoriqnoma_core.explorer.problems import ProblemLog, read_problems, template

BASE = "https://shop.example.uz/"


def test_answers_of_the_site() -> None:
    log = ProblemLog(BASE)
    log.answer("GET", BASE + "api/orders/17", 500, "fetch", BASE)
    log.answer("GET", BASE + "api/orders/18", 500, "fetch", BASE)
    log.answer("GET", BASE + "old", 404, "document", BASE)
    log.answer("GET", BASE + "api/me", 401, "fetch", BASE)  # a closed door is not a fault
    log.answer("GET", "https://other.uz/x", 500, "fetch", BASE)
    log.answer("POST", BASE + "api/orders", 422, "fetch", BASE)  # a form that was filled wrongly
    found = {(p.kind, p.where): p.count for p in log.items.values()}
    assert found == {("server_error", "/api/orders/:id"): 2, ("page_missing", "/old"): 1}
    log.keep_linked({"/about"})  # nobody links to /old: the tool had only guessed it
    assert [p.kind for p in log.items.values()] == ["server_error"]


def test_no_personal_data_and_nothing_while_muted(tmp_path: Path) -> None:
    log = ProblemLog(BASE)
    log.add("js_error", "Sahifada JavaScript xatosi", "/x", "user ali.valiyev@mail.ru not found")
    log.muted = True
    log.add("js_error", "Boshqa", "/y")
    path = tmp_path / "problems.json"
    log.save(path)
    assert "ali.valiyev" not in path.read_text(encoding="utf-8")
    assert [p.where for p in read_problems(path)] == ["/x"]
    again = ProblemLog(BASE)
    again.load(path)
    assert len(again.items) == 1
    assert read_problems(tmp_path / "none.json") == []


async def test_the_address_and_the_cookies() -> None:
    session = {"name": "sessionid", "httpOnly": False, "secure": False}
    plain = ProblemLog("http://shop.example.uz/")
    await plain.finish([session, {"name": "csrftoken", "httpOnly": False}])
    assert sorted(p.kind for p in plain.items.values()) == ["cookie", "http"]
    safe = ProblemLog(BASE)
    await safe.finish([{"name": "sessionid", "httpOnly": True, "secure": True}])
    inside = ProblemLog("http://127.0.0.1:8000/")
    await inside.finish([])
    assert not safe.items and not inside.items


def test_addresses_are_templates() -> None:
    assert template("https://a.uz/orders/15/edit?x=1") == "/orders/:id/edit"
