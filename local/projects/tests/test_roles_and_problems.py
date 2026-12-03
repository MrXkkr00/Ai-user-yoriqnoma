"""Mode 2 with several roles, the hidden code features, and the site's faults on the page."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from projects.forms import ProjectForm
from projects.models import Project
from projects.problems import site_problems
from projects.services import account_blueprint, accounts_for, effective_blueprint, project_dir
from yoriqnoma_core.explorer.problems import ProblemLog

pytestmark = pytest.mark.django_db


def form_data(**extra: Any) -> dict[str, Any]:
    return {
        "name": "Ko'p rolli",
        "mode": "account",
        "base_url": "https://shop.example.uz",
        "language": "uz",
        "make_records": "on",
        "account_role": ["Menejer", "Омборчи", "Кассир"],
        "account_login": ["m@x.uz", "o@x.uz", "k@x.uz"],
        "account_password": ["p-1", "p-2", "p-3"],
        "account_id": ["", "", ""],
        **extra,
    }


def test_several_roles_are_saved_with_their_own_logins(client: Any) -> None:
    assert client.post("/projects/new/", form_data()).status_code == 302
    project = Project.objects.get()
    given = accounts_for(project)
    assert [a["A"] for a in given.values()] == [
        ("m@x.uz", "p-1"),
        ("o@x.uz", "p-2"),
        ("k@x.uz", "p-3"),
    ]
    assert project.role_names == ["Menejer", "Омборчи", "Кассир"]
    bp, _ = effective_blueprint(account_blueprint(project))
    assert [(r.id, r.label) for r in bp.selectable_roles()] == [
        (role, label) for role, label in zip(given, project.role_names, strict=True)
    ]


def test_editing_keeps_the_passwords_and_asks_for_a_new_check() -> None:
    project = ProjectForm(form_data()).save()
    Project.objects.filter(pk=project.pk).update(check_state="done")
    project.refresh_from_db()
    ids = [str(a.pk) for a in project.accounts.order_by("pk")]
    same = form_data(account_password=["", "", "yangi"], account_id=ids)
    form = ProjectForm(same, instance=project)
    assert form.is_valid(), form.account_rows
    form.save()
    assert [a["A"][1] for a in accounts_for(project).values()] == ["p-1", "p-2", "yangi"]
    project.refresh_from_db()
    assert project.check_state == "done"  # only a password changed

    fewer = form_data(
        account_role=["Menejer"],
        account_login=["m@x.uz"],
        account_password=[""],
        account_id=[str(project.accounts.order_by("pk").first().pk)],  # type: ignore[union-attr]
    )
    form = ProjectForm(fewer, instance=project)
    assert form.is_valid(), form.account_rows
    form.save()
    project.refresh_from_db()
    assert project.role_names == ["Menejer"] and project.check_state == ""


def test_a_row_that_is_not_complete_is_pointed_at() -> None:
    form = ProjectForm(
        form_data(
            account_role=["Menejer", "menejer", ""],
            account_login=["m@x.uz", "", "k@x.uz"],
            account_password=["p", "p", ""],
        )
    )
    assert not form.is_valid()
    assert [len(r.errors) for r in form.account_rows] == [0, 2, 2]


@pytest.mark.django_db(transaction=True)  # the check writes from its own thread
def test_every_role_is_studied_at_the_check(monkeypatch: pytest.MonkeyPatch, settings: Any) -> None:
    import runs.services
    from projects.services import check_project
    from yoriqnoma_schemas import Flow, RouteInfo, Step

    asked: list[str] = []

    def fake(run: Any, label: str, accounts: Any, work_dir: Path, *rest: Any) -> Any:
        asked.append(label)
        if label == "Омборчи":
            raise RuntimeError("parol noto'g'ri")
        bp, _ = effective_blueprint(account_blueprint(run.project))
        page = RouteInfo(
            path=f"/{run.role}",
            kind="page",
            methods=["GET"],
            access="roles",
            roles=[run.role],
            reason="t",
            source="t",
        )
        flow = Flow(
            id=f"{run.role}.x",
            title="X",
            stage="core",
            role=run.role,
            source="t",
            steps=[Step(action="goto", path=f"/{run.role}")],
        )
        return bp.model_copy(update={"pages": [page], "flows": [flow]})

    monkeypatch.setattr(runs.services, "_discover", fake)
    project = ProjectForm(form_data()).save()
    version = check_project(project)
    assert version is not None and asked == ["Menejer", "Омборчи", "Кассир"]
    assert version.stats["pages"] == 2 and "parol noto'g'ri" in version.stats["check_notes"][0]
    bp, _ = effective_blueprint(version)
    assert {f.role for f in bp.flows} == set(list(accounts_for(project))[::2])
    run = runs.services.start_run(project, "full", bp.flows[0].role, enqueue=False)
    assert runs.services.studied(run, bp) and run.role_label == "Menejer"
    opts = runs.services.explore_options(run)
    assert opts.make_records and opts.read_only
    assert opts.accounts[run.role]["A"].login == "m@x.uz"


def test_code_and_blueprint_are_hidden_but_not_removed(client: Any, settings: Any) -> None:
    project = ProjectForm(form_data()).save()
    account_blueprint(project)
    urls = ["/", "/projects/new/", f"/projects/{project.pk}/", f"/projects/{project.pk}/edit/"]
    urls.append(f"/projects/{project.pk}/runs/new/")
    for url in urls:
        html = client.get(url).content.decode().lower()
        for word in ("blueprint", "kod papkasi", "3-rejim", "4-rejim", "bundle", "skaner", "flow'"):
            assert word not in html, (url, word)
    settings.SHOW_CODE_FEATURES = True
    assert "4-rejim" in client.get("/projects/new/").content.decode()
    assert "Blueprint'ni ko'rib chiqish" in client.get(urls[2]).content.decode()
    assert client.get(f"/projects/{project.pk}/blueprint/").status_code == 200


def test_faults_of_the_site_are_shown_under_the_project(client: Any) -> None:
    project = ProjectForm(form_data()).save()
    page = f"/projects/{project.pk}/"
    assert "shu yerda chiqadi" in client.get(page).content.decode()
    for stamp, where in (("20261201-1", "/eski"), ("20261202-1", "/yangi")):
        log = ProblemLog("https://shop.example.uz/")
        log.add("server_error", "Server xatosi (500)", where, "GET " + where)
        log.add("no_name", "Nomsiz tugma yoki havola", "/a", "2 ta")
        log.save(project_dir(project) / "checks" / stamp / "menejer" / "problems.json")
    groups = site_problems(project)
    assert [(g.level, [p.where for p in g.places]) for g in groups] == [
        ("high", ["/yangi"]),  # the newest check only, the serious first
        ("low", ["/a"]),
    ]
    html = client.get(page).content.decode()
    assert "Server xatosi (500)" in html and "Jiddiy" in html and "/eski" not in html
