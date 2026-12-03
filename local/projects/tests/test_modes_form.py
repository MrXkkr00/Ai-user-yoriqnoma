"""The project form: the mailbox and the admin panel path may stay empty."""

from __future__ import annotations

from typing import Any

import pytest

from projects.forms import ProjectForm

pytestmark = pytest.mark.django_db


def test_admin_mode_needs_only_link_and_admin_login() -> None:
    form = ProjectForm(
        {
            "name": "Sayt",
            "mode": "admin",
            "base_url": "https://staging.shop.example.uz",
            "language": "uz",
            "admin_login": "admin@shop.example.uz",
            "admin_password": "Admin-parol-1",
        }
    )
    assert form.is_valid(), form.errors
    project = form.save(commit=False)
    assert project.admin_path == "" and project.mailbox_target == ""
    assert project.mailbox_kind == "dir"


def test_code_mode_needs_a_folder_and_admin_mode_a_password() -> None:
    no_code = ProjectForm(
        {
            "name": "x",
            "mode": "code",
            "base_url": "http://127.0.0.1:8800",
            "language": "uz",
        }
    )
    assert not no_code.is_valid() and "source_dir" in no_code.errors
    no_password = ProjectForm(
        {
            "name": "x",
            "mode": "admin",
            "base_url": "http://127.0.0.1:8800",
            "language": "uz",
            "admin_login": "a",
        }
    )
    assert not no_password.is_valid() and "admin_password" in no_password.errors


def test_mode_three_pages_and_no_blueprint_output(client: Any) -> None:
    """Mode 1 after «Tekshirish»: roles only; pages open, "blueprint" output is refused."""
    from projects.admin_access import roles_blueprint
    from projects.models import Project
    from projects.services import _new_version, role_options
    from runs.services import RunError, start_run
    from yoriqnoma_core.provision.base import classify_role

    project = Project.objects.create(
        name="Kodsiz",
        slug="kodsiz",
        mode="admin",
        base_url="https://shop.example.uz",
        admin_login="admin",
    )
    roles = [
        classify_role(label, value, "test", "role")
        for label, value in [("Menejer", "manager"), ("Administrator", "admin")]
    ]
    _new_version(
        project,
        roles_blueprint(project, roles),
        "admin",
        stats={"admin_roles": {"manager": "manager"}},
    )

    cards = {o.id: o for o in role_options(project, roles_blueprint(project, roles))}
    assert cards["manager"].admin_made and not cards["admin"].selectable
    for url in (
        f"/projects/{project.pk}/",
        f"/projects/{project.pk}/blueprint/",
        f"/projects/{project.pk}/runs/new/",
        f"/projects/{project.pk}/edit/",
    ):
        assert client.get(url).status_code == 200, url
    with pytest.raises(RunError, match="Kodsiz rejimda"):
        start_run(project, "blueprint")


def _account_form(**extra: str) -> dict[str, str]:
    data = {
        "name": "Menejer yo'riqnomasi",
        "mode": "account",
        "base_url": "https://shop.example.uz",
        "language": "uz",
        "account_role": "Sotuv menejeri",
        "account_login": "menejer@shop.example.uz",
        "account_password": "Parol-12345",
    }
    data.update(extra)
    return data


def test_account_mode_saves_one_encrypted_account_and_one_role(
    client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import runs.services
    from projects.models import Project

    # the real check signs in to the site; here only the saved role and account matter
    monkeypatch.setattr(runs.services, "discover_at_check", lambda project, version: version)
    from projects.services import accounts_for, role_options
    from runs.services import RunError, start_run

    form = ProjectForm(_account_form())
    assert form.is_valid(), form.errors
    project = form.save()
    assert project.admin_login == "" and project.account_role == "Sotuv menejeri"
    given = accounts_for(project)
    assert list(given) == ["sotuv_menejeri"] and given["sotuv_menejeri"]["A"][1] == "Parol-12345"

    assert client.post(f"/projects/{project.pk}/scan/").status_code == 302
    version = Project.objects.get(pk=project.pk).current_blueprint()
    assert version is not None
    from projects.services import effective_blueprint

    bp, _ = effective_blueprint(version)
    options = {o.id: o for o in role_options(project, bp)}
    assert options["sotuv_menejeri"].selectable and options["sotuv_menejeri"].has_account
    with pytest.raises(RunError, match="Kodsiz rejimda"):
        start_run(project, "blueprint")

    # editing with an empty password keeps the old one; another role replaces the account
    again = ProjectForm(_account_form(account_password="", account_role="Kuryer"), instance=project)
    assert again.is_valid(), again.errors
    project = again.save()
    assert accounts_for(project) == {"kuryer": {"A": ("menejer@shop.example.uz", "Parol-12345")}}


def test_account_mode_uses_the_given_account_whatever_the_role_name() -> None:
    from runs.models import Run
    from runs.services import explore_options

    project = ProjectForm(_account_form(account_role="User")).save()
    run = Run(project=project, role="foydalanuvchi", run_dir="var/runs/x/20261112-000000-aaaaaa")
    accounts = explore_options(run).accounts
    assert list(accounts) == ["foydalanuvchi"]
    assert accounts["foydalanuvchi"]["A"].login == "menejer@shop.example.uz"


def test_account_mode_role_name_is_only_a_title_and_fields_are_required() -> None:
    admin_like = ProjectForm(_account_form(account_role="Administrator"))
    assert admin_like.is_valid(), admin_like.errors  # only a title; the account decides
    empty = ProjectForm(_account_form(account_login="", account_password=""))
    assert not empty.is_valid()
    assert empty.account_rows[0].errors == ["Loginni yozing", "Parolni yozing"]


def test_no_code_modes_take_several_links_of_the_same_site() -> None:
    form = ProjectForm(
        _account_form(
            extra_urls="https://shop.example.uz/catalog,\nshop.example.uz/help, https://shop.example.uz/catalog"
        )
    )
    assert form.is_valid(), form.errors
    project = form.save()
    assert project.start_urls == ["https://shop.example.uz/catalog", "https://shop.example.uz/help"]
    # a sign-in on another domain is allowed; that host becomes a trusted sign-in host
    other = ProjectForm(
        _account_form(name="o2", extra_urls="https://auth.example.uz/login, shop.example.uz/help")
    )
    assert other.is_valid(), other.errors
    assert other.save(commit=False).trusted_hosts == ["auth.example.uz"]
    bad = ProjectForm(_account_form(name="o3", extra_urls="https://nothost/x"))
    assert not bad.is_valid() and "extra_urls" in bad.errors
    code = ProjectForm(
        {
            "name": "k",
            "mode": "code",
            "source_dir": ".",
            "base_url": "https://shop.example.uz",
            "language": "uz",
            "extra_urls": "https://shop.example.uz/a",
        }
    )
    assert code.is_valid(), code.errors
    assert code.save(commit=False).extra_urls == ""  # only the no-code modes use it


def test_form_has_no_mailbox_fields_and_the_app_picks_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpx

    from projects.models import Project
    from runs.services import auto_mailbox

    assert "mailbox_kind" not in ProjectForm().fields
    assert "mailbox_target" not in ProjectForm().fields
    project = Project(name="p", base_url="https://shop.example.uz")

    def down(*a: Any, **k: Any) -> Any:
        raise httpx.ConnectError("no mailpit")

    monkeypatch.setattr(httpx, "get", down)
    assert auto_mailbox(project) == ("dir", "")  # nothing found: no mailbox
    monkeypatch.setattr(httpx, "get", lambda *a, **k: httpx.Response(200))
    assert auto_mailbox(project) == ("mailpit", "http://127.0.0.1:8025")
    assert auto_mailbox(project, "D:/pochta") == ("dir", "D:/pochta")  # --mailbox wins


def test_new_account_project_page_keeps_the_login(client: Any) -> None:
    """Creating through the page (not only editing) saves the role owner's login."""
    from projects.models import Project
    from projects.services import accounts_for

    answer = client.post("/projects/new/", _account_form(name="Yangi sayt"))
    assert answer.status_code == 302
    project = Project.objects.get(name="Yangi sayt")
    given = accounts_for(project)
    assert given == {"sotuv_menejeri": {"A": ("menejer@shop.example.uz", "Parol-12345")}}


def test_modes_are_numbered_in_the_form_order(client: Any, settings: Any) -> None:
    from projects.models import Project

    settings.SHOW_CODE_FEATURES = True

    order = [key for key, _ in Project.MODES]
    assert order == ["admin", "account", "code", "code_admin"]
    assert Project(mode="account").mode_title.startswith("2-rejim: Sayt linki + rollarning")
    page = client.get("/projects/new/").content.decode()
    assert page.index("1-rejim: Sayt linki + admin login") < page.index("2-rejim: Sayt linki")
    assert "4-rejim: Kod + sayt linki + admin login" in page
