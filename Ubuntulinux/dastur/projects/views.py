from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from projects.forms import AccountForm, AccountRow, NewRunForm, ProjectForm, UploadBlueprintForm
from projects.models import Project, ProjectAccount
from projects.problems import site_problems
from projects.services import (
    BlueprintError,
    RoleOption,
    add_account,
    delete_account,
    delete_project,
    effective_blueprint,
    raw_blueprint,
    role_options,
    scan_project,
    set_override,
    unique_slug,
    upload_blueprint,
)
from yoriqnoma_local import net

TABS = [
    ("roles", "Rollar"),
    ("pages", "Sahifalar"),
    ("entities", "Obyektlar va statuslar"),
    ("flows", "Flow'lar"),
    ("excluded", "Chiqarib tashlanganlar"),
    ("report", "Skan hisoboti"),
]


@require_http_methods(["GET", "POST"])
def project_new(request: HttpRequest) -> HttpResponse:
    form = ProjectForm(request.POST or None, initial={"mode": "account"})
    if request.method == "POST" and form.is_valid():
        project = form.save(commit=False)
        project.slug = unique_slug(project.name)
        project.save()
        if project.mode == "account":  # the login typed in the form is the run's account
            form.save_account(project)
        messages.success(request, "Loyiha yaratildi. Endi «Tekshirish» tugmasini bosing.")
        return redirect("project-detail", project.pk)
    return render(request, "projects/form.html", _form_ctx(form, None))


@require_http_methods(["GET", "POST"])
def project_edit(request: HttpRequest, pk: int) -> HttpResponse:
    project = get_object_or_404(Project, pk=pk)
    form = ProjectForm(request.POST or None, instance=project)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Saqlandi.")
        return redirect("project-detail", project.pk)
    return render(request, "projects/form.html", _form_ctx(form, project))


def _form_ctx(form: ProjectForm, project: Project | None) -> dict[str, Any]:
    return {
        "form": form,
        "project": project,
        "modes": form.modes,
        "code_modes": any(key in {"code", "code_admin"} for key, _ in form.modes),
        "mode": form["mode"].value() or form.modes[0][0],
        "empty_row": AccountRow(),
    }


def project_check(request: HttpRequest, pk: int) -> HttpResponse:
    """The «Tekshirish» panel (HTMX polling while the admin check runs)."""
    project = get_object_or_404(Project, pk=pk)
    response = render(request, "projects/_check.html", {"project": project})
    if project.check_state != "running" and request.headers.get("HX-Request"):
        # the check is over: the whole page shows its result (blueprint, roles, buttons)
        response["HX-Refresh"] = "true"
    return response


def project_detail(request: HttpRequest, pk: int) -> HttpResponse:
    project = get_object_or_404(Project, pk=pk)
    version = project.current_blueprint()
    roles: list[RoleOption] = []
    if version is not None:
        bp, _ = effective_blueprint(version)
        roles = role_options(project, bp)
    formats = NewRunForm.base_fields["formats"]
    return render(
        request,
        "projects/detail.html",
        {
            "project": project,
            "version": version,
            "usable": [r for r in roles if r.selectable],
            "excluded": [r for r in roles if not r.selectable],
            "formats": formats.choices,  # type: ignore[attr-defined]
            "default_formats": formats.initial,
            "runs": project.runs.select_related("project")[:20],
            "problems": site_problems(project),
            "accounts": project.accounts.all(),
            "account_form": AccountForm(),
            "upload_form": UploadBlueprintForm(),
        },
    )


@require_POST
def project_scan(request: HttpRequest, pk: int) -> HttpResponse:
    project = get_object_or_404(Project, pk=pk)
    if project.uses_admin or project.mode == "account":
        offline = net.problem(project.base_url)
        if offline:
            messages.error(request, offline)
            return redirect("project-detail", pk)
        # a browser signs in (the admin, or mode 2's account and its pages): in the worker,
        # the page polls the result
        from runs.tasks import check_project_task

        Project.objects.filter(pk=pk).update(check_state="running", check_error="")
        check_project_task(project.pk)
        return redirect("project-detail", pk)
    try:
        version = scan_project(project)
    except (BlueprintError, ValueError, NotADirectoryError) as exc:
        messages.error(request, f"Skanerlab bo'lmadi: {exc}")
        return redirect("project-detail", pk)
    messages.success(request, f"Skan tugadi: {version.stats.get('flows', 0)} ta flow topildi.")
    return redirect("blueprint", pk)


@require_POST
def blueprint_upload(request: HttpRequest, pk: int) -> HttpResponse:
    project = get_object_or_404(Project, pk=pk)
    form = UploadBlueprintForm(request.POST, request.FILES)
    if form.is_valid():
        try:
            upload_blueprint(project, form.cleaned_data["file"].read())
            messages.success(request, "Blueprint yuklandi.")
        except BlueprintError as exc:
            messages.error(request, str(exc))
    return redirect("project-detail", pk)


@require_POST
def account_add(request: HttpRequest, pk: int) -> HttpResponse:
    project = get_object_or_404(Project, pk=pk)
    form = AccountForm(request.POST)
    if form.is_valid():
        d = form.cleaned_data
        if add_account(project, d["role"], d["login"], d["password"]):
            messages.success(request, f"«{d['role']}» uchun akkaunt saqlandi.")
        else:
            messages.error(
                request,
                f"«{d['role']}» uchun ikkita akkaunt bor, bundan ko'pi kerak emas. "
                "Almashtirish uchun avval bittasini o'chiring.",
            )
    else:
        messages.error(request, "Akkaunt ma'lumotlari to'liq emas.")
    return redirect("project-detail", pk)


@require_POST
def account_delete(request: HttpRequest, pk: int, account_id: int) -> HttpResponse:
    delete_account(get_object_or_404(ProjectAccount, pk=account_id, project_id=pk))
    return redirect("project-detail", pk)


def blueprint_view(request: HttpRequest, pk: int) -> HttpResponse:
    project = get_object_or_404(Project, pk=pk)
    version = project.current_blueprint()
    if version is None:
        messages.error(request, "Avval «Tekshirish» tugmasini bosing.")
        return redirect("project-detail", pk)
    tab = request.GET.get("tab", "roles")
    raw = raw_blueprint(version)
    bp, notes = effective_blueprint(version)
    report = ""
    if tab == "report" and version.report_path:
        try:
            with open(version.report_path, encoding="utf-8") as fh:
                report = fh.read()
        except OSError:
            report = "Hisobot fayli topilmadi."
    kept_flows = {f.id for f in bp.flows}
    kept_pages = {p.path for p in bp.pages}
    overrides = version.overrides or {}
    ctx = {
        "project": project,
        "version": version,
        "tab": tab,
        "tabs": TABS,
        "raw": raw,
        "bp": bp,
        "notes": notes,
        "report": report,
        "kept_flows": kept_flows,
        "kept_pages": kept_pages,
        "renames": overrides.get("rename_flows", {}),
        "excluded_pages": set(overrides.get("exclude_pages", [])),
        "excluded_flows": set(overrides.get("exclude_flows", [])),
        "stats": version.stats,
    }
    return render(request, "projects/blueprint.html", ctx)


@require_POST
def blueprint_override(request: HttpRequest, pk: int) -> HttpResponse:
    project = get_object_or_404(Project, pk=pk)
    version = project.current_blueprint()
    if version is None:
        return HttpResponse("Blueprint yo'q", status=400)
    kind = request.POST.get("kind", "")
    key = request.POST.get("key", "")
    value: Any = request.POST.get("value", "")
    if kind in {"exclude_pages", "exclude_flows"}:
        value = value == "1"
    try:
        set_override(version, kind, key, value)
    except Exception as exc:  # noqa: BLE001 - shown to the user
        return HttpResponse(f"Xato: {exc}", status=400)
    if request.headers.get("HX-Request"):
        response = HttpResponse("")
        response["HX-Refresh"] = "true"
        return response
    return redirect(f"/projects/{pk}/blueprint/?tab={request.POST.get('tab', 'flows')}")


@require_POST
def project_delete(request: HttpRequest, pk: int) -> HttpResponse:
    from runs.services import DeleteBlocked

    project = get_object_or_404(Project, pk=pk)
    try:
        delete_project(project)
    except DeleteBlocked as exc:
        messages.error(request, str(exc))
        return redirect("project-detail", pk)
    messages.success(request, f"«{project.name}» loyihasi va uning fayllari o'chirildi.")
    return redirect("home")
