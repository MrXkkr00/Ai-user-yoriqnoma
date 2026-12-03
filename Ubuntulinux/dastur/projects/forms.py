from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from django import forms

from projects.models import Project
from yoriqnoma_core.safety.sso import invalid_entries, parse_hosts
from yoriqnoma_local.keys import encrypt

if TYPE_CHECKING:
    _ProjectFormBase = forms.ModelForm[Project]
else:
    _ProjectFormBase = forms.ModelForm


MAX_ROLES = 10


@dataclass
class AccountRow:
    """Mode 2: one role of the form (its name, login and password)."""

    label: str = ""
    login: str = ""
    password: str = ""
    pk: str = ""  # the saved account: its password stays when the field is empty
    errors: list[str] = field(default_factory=list)


def _values(data: Any, name: str) -> list[str]:
    """Every value of a repeated field (a plain dict has one)."""
    if hasattr(data, "getlist"):
        return [str(v) for v in data.getlist(name)]
    value = data.get(name)
    if value is None:
        return []
    return [str(v) for v in value] if isinstance(value, list | tuple) else [str(value)]


class ProjectForm(_ProjectFormBase):
    class Meta:
        model = Project
        fields = [
            "name",
            "mode",
            "source_dir",
            "base_url",
            "extra_urls",
            "sso_hosts",
            "make_records",
            "language",
        ]
        labels = {
            "name": "Loyiha nomi",
            "mode": "Sizda nima bor?",
            "source_dir": "Kod papkasi",
            "base_url": "Sayt manzili",
            "extra_urls": "Qo'shimcha havolalar",
            "sso_hosts": "Kirish domeni",
            "make_records": "Rol qila oladigan ishlarni bajarib ko'rsin",
            "language": "Til",
        }
        help_texts = {
            "source_dir": "Loyiha kodi turgan papka, masalan: D:/loyihalar/mening-saytim. "
            "Vosita kodni faqat o'qiydi (maxfiy fayllarsiz): sahifalar, rollar va vazifalarni "
            "undan oladi.",
            "make_records": "Vosita saytda yozuv yaratadi, tahrirlaydi va ish oxirida o'chiradi. "
            "Faqat o'zi yaratgan yozuvga tegadi. Boshqa odamlarga boradigan narsalar (xabar, "
            "ariza, izoh), to'lov va akkaunt sozlamalari yuborilmaydi.",
            "extra_urls": "Saytning boshqa kirish sahifalari, vergul bilan. Masalan: "
            "https://sayt.uz/catalog, https://sayt.uz/help.",
            "sso_hosts": "Sayt kirish uchun boshqa domenga o'tsa, o'sha domenni yozing. "
            "Masalan: auth.sayt.uz. Parol faqat saytga va shu domenga yuboriladi.",
        }

    # an address typed without "http(s)://" is read as https (the Django 6.0 default)
    base_url = forms.URLField(label="Sayt manzili", assume_scheme="https")
    admin_login = forms.CharField(label="Admin login", required=False, max_length=200)
    admin_password = forms.CharField(
        label="Admin paroli",
        required=False,
        max_length=200,
        widget=forms.PasswordInput(render_value=False),
        help_text="Faqat test foydalanuvchilarni yaratish va o'chirish uchun. Shifrlab saqlanadi. "
        "Tahrirlashda bo'sh qolsa, eskisi qoladi.",
    )
    admin_path = forms.CharField(
        label="Admin panel manzili",
        required=False,
        max_length=200,
        help_text="Masalan: /admin/. Bo'sh qolsa, dastur o'zi topadi.",
    )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.modes = Project.shown_modes(self.instance.mode if self.instance.pk else "")
        if self.instance.pk:
            self.fields["admin_login"].initial = self.instance.admin_login
            self.fields["admin_path"].initial = self.instance.admin_path
        self.account_rows = self._account_rows()

    # --- mode 2: one row a role ---------------------------------------------------

    def _account_rows(self) -> list[AccountRow]:
        """The rows as typed, else the saved accounts, else one empty row."""
        if self.is_bound:
            names = ("account_role", "account_login", "account_password", "account_id")
            columns = [_values(self.data, name) for name in names]
            count = max((len(c) for c in columns[:3]), default=0)
            padded = [c + [""] * (count - len(c)) for c in columns]
            rows = [
                AccountRow(label.strip(), login.strip(), password, pk.strip())
                for label, login, password, pk in zip(*padded, strict=True)
            ]
            kept = [r for r in rows if r.label or r.login or r.password]
            return kept or [AccountRow()]
        if self.instance.pk:
            saved = self.instance.accounts.filter(alias="A").order_by("pk")
            rows = [AccountRow(a.label or a.role, a.login, "", str(a.pk)) for a in saved]
            if rows:
                return rows
        return [AccountRow()]

    def _old_account(self, row: AccountRow) -> Any:
        """The saved account a row is about: its password may stay."""
        if not self.instance.pk:
            return None
        saved = self.instance.accounts.filter(alias="A")
        if row.pk.isdigit():
            return saved.filter(pk=int(row.pk)).first()
        found = saved.filter(login=row.login).first()
        if found is None and saved.count() == 1 and len(self.account_rows) == 1:
            found = saved.first()
        return found

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        mode = data.get("mode", "code")
        if mode in {"code", "code_admin"} and not data.get("source_dir"):
            self.add_error("source_dir", "Bu rejimda kod papkasi kerak")
        if mode in {"code_admin", "admin"}:
            if not data.get("admin_login"):
                self.add_error("admin_login", "Bu rejimda admin login kerak")
            has_old = bool(self.instance.pk and self.instance.admin_password_enc)
            if not data.get("admin_password") and not has_old:
                self.add_error("admin_password", "Bu rejimda admin paroli kerak")
        if mode == "account":
            self._clean_account(data)
        return data

    def _clean_account(self, data: dict[str, Any]) -> None:
        # a role's name is only a title: the account that signs in decides whose manual it is
        # (an admin-like account is still stopped by the privilege check, SEC-6)
        seen: set[str] = set()
        for row in self.account_rows:
            if not row.label:
                row.errors.append("Rol nomini yozing")
            elif row.label.casefold() in seen:
                row.errors.append("Bu nomli rol yuqorida bor: boshqa nom bering")
            seen.add(row.label.casefold())
            if not row.login:
                row.errors.append("Loginni yozing")
            if not row.password and self._old_account(row) is None:
                row.errors.append("Parolni yozing")
        if len(self.account_rows) > MAX_ROLES:
            self.add_error(None, f"Bir loyihada ko'pi bilan {MAX_ROLES} ta rol bo'ladi")
        if any(row.errors for row in self.account_rows):
            self.add_error(None, "Rol ma'lumotlari to'liq emas")

    def save(self, commit: bool = True) -> Project:
        from yoriqnoma_local.keys import encrypt

        project: Project = super().save(commit=False)
        project.admin_login = str(self.cleaned_data.get("admin_login") or "").strip()
        project.admin_path = str(self.cleaned_data.get("admin_path") or "").strip()
        password = str(self.cleaned_data.get("admin_password") or "")
        if password:
            project.admin_password_enc = encrypt(password)
        if project.mode in {"code", "account"}:
            project.admin_login, project.admin_password_enc = "", None
        if project.mode not in {"admin", "account"}:
            project.extra_urls = ""
        project.account_role = self.account_rows[0].label if project.mode == "account" else ""
        if commit:
            project.save()
            if project.mode == "account":
                self.save_account(project)
        return project

    def save_account(self, project: Project) -> None:
        """Mode 2: one account a role (after save). A changed set of roles is checked again."""
        from projects.models import ProjectAccount
        from yoriqnoma_core.provision.base import role_id

        before = {(a.role, a.login) for a in project.accounts.all()}
        rows: list[tuple[str, AccountRow, bytes]] = []
        taken: set[str] = set()
        for row in self.account_rows:
            old = self._old_account(row)
            base = role_id(row.label)  # a name in Cyrillic gives no id of its own
            role, n = base, 2
            while role in taken or role == "role":
                role, n = f"{base}_{n}", n + 1
            taken.add(role)
            enc = old.password_enc if (not row.password and old) else encrypt(row.password)
            rows.append((role, row, enc))
        project.accounts.all().delete()
        for role, row, enc in rows:
            ProjectAccount.objects.create(
                project=project,
                role=role,
                label=row.label,
                alias="A",
                login=row.login,
                password_enc=enc,
            )
        if before and before != {(a.role, a.login) for a in project.accounts.all()}:
            Project.objects.filter(pk=project.pk).update(check_state="", check_error="")

    def clean_source_dir(self) -> str:
        value = str(self.cleaned_data.get("source_dir") or "").strip()
        if value and not Path(value).is_dir():
            raise forms.ValidationError("Bunday papka topilmadi")
        return value

    def clean_extra_urls(self) -> str:
        from urllib.parse import urlsplit

        raw = str(self.cleaned_data.get("extra_urls") or "").replace("\n", ",")
        base = str(self.data.get("base_url") or "").strip()
        if base and "://" not in base:
            base = "https://" + base
        seen: list[str] = []
        for item in (u.strip() for u in raw.split(",")):
            if not item:
                continue
            if "://" not in item:
                item = "https://" + item
            parts = urlsplit(item)
            if parts.scheme not in {"http", "https"} or not parts.netloc:
                raise forms.ValidationError(f"Havola noto'g'ri: {item}")
            if not parts.hostname or "." not in parts.hostname and parts.hostname != "localhost":
                raise forms.ValidationError(f"Havola noto'g'ri: {item}")
            if item not in seen:
                seen.append(item)
        return ", ".join(seen)

    def clean_sso_hosts(self) -> str:
        value = str(self.cleaned_data.get("sso_hosts") or "").strip()
        bad = invalid_entries(value)
        if bad:
            raise forms.ValidationError(
                "Domen nomi noto'g'ri: " + ", ".join(bad) + ". Masalan: auth.sayt.uz"
            )
        return ", ".join(parse_hosts(value))

    def clean_name(self) -> str:
        name = str(self.cleaned_data["name"]).strip()
        same = Project.objects.filter(name__iexact=name)
        if self.instance.pk:
            same = same.exclude(pk=self.instance.pk)
        if same.exists():
            raise forms.ValidationError("Bunday nomli loyiha bor: boshqa nom bering")
        return name

    def clean_base_url(self) -> str:
        value = str(self.cleaned_data["base_url"]).strip()
        if not value.startswith(("http://", "https://")):
            raise forms.ValidationError("Manzil http:// yoki https:// bilan boshlanishi kerak")
        return value


class AccountForm(forms.Form):
    role = forms.CharField(label="Rol", max_length=60)
    login = forms.CharField(label="Login yoki email", max_length=200)
    password = forms.CharField(label="Parol", widget=forms.PasswordInput, max_length=200)


class UploadBlueprintForm(forms.Form):
    file = forms.FileField(label="blueprint.json")


class NewRunForm(forms.Form):
    OUTPUTS = [
        ("full", "To'liq yo'riqnoma (lokal, Ollama)"),
        ("blueprint", "Blueprint (server A uchun)"),
        ("bundle", "Bundle (server A' uchun)"),
    ]
    roles = forms.MultipleChoiceField(
        label="Rol", required=False, widget=forms.CheckboxSelectMultiple
    )
    output = forms.ChoiceField(
        label="Natija turi", choices=OUTPUTS, widget=forms.RadioSelect, initial="full"
    )
    formats = forms.MultipleChoiceField(
        label="Formatlar",
        required=False,
        widget=forms.CheckboxSelectMultiple,
        choices=[
            ("html", "HTML"),
            ("pdf", "PDF"),
            ("docx", "DOCX"),
            ("pptx", "PowerPoint (har slaydda bitta funksiya)"),
            ("tour", "Interaktiv tur (Driver.js)"),
            ("gif", "GIF (har vazifa uchun)"),
        ],
        initial=["html", "pdf", "docx", "pptx"],
    )

    def __init__(self, *args: Any, role_choices: list[tuple[str, str]], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        roles = self.fields["roles"]
        assert isinstance(roles, forms.MultipleChoiceField)
        roles.choices = role_choices

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        if data.get("output") != "blueprint" and not data.get("roles"):
            raise forms.ValidationError("Kamida bitta rolni tanlang")
        return data
