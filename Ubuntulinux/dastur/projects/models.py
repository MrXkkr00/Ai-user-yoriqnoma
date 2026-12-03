from __future__ import annotations

from django.conf import settings
from django.db import models


class Project(models.Model):
    # always the live site: dangerous actions stop at the confirmation dialog (TZ SEC-5)
    ENVIRONMENTS = [("production", "Production (ishchi sayt)")]
    MAILBOXES = [("dir", "Papka (.eml fayllar)"), ("mailpit", "Mailpit")]
    # What the user has (chosen when the project is made):
    MODES = [
        # shown in this order: the no-code modes first
        ("admin", "Sayt linki + admin login"),  # roles and pages from the site
        ("account", "Sayt linki + rollarning login va paroli"),  # given accounts, one a role
        ("code", "Kod + sayt linki"),  # accounts of staff roles come from the owner
        ("code_admin", "Kod + sayt linki + admin login"),  # test users through the admin
    ]
    CHECK_STATES = [
        ("", "Tekshirilmagan"),
        ("running", "Tekshirilmoqda"),
        ("done", "Tekshirildi"),
        ("failed", "Xato"),
    ]

    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=120, unique=True)
    mode = models.CharField(max_length=12, choices=MODES, default="code")
    admin_login = models.CharField(max_length=200, blank=True)
    admin_password_enc = models.BinaryField(null=True, blank=True)  # Fernet, var/secret.key
    admin_path = models.CharField(max_length=200, blank=True)  # "/admin/"; empty: guessed
    # modes without code: more entry pages of the same site, comma-separated
    extra_urls = models.TextField(blank=True)
    account_role = models.CharField(max_length=60, blank=True)  # mode 2: the first role's name
    # make, change and delete records of its own while the role is studied (TZ FR-E13)
    make_records = models.BooleanField(default=True)
    # exact sign-in hosts of a single sign-on site ("auth.example.uz"); see core safety/sso.py
    sso_hosts = models.CharField(max_length=300, blank=True)
    check_state = models.CharField(max_length=10, choices=CHECK_STATES, blank=True)
    check_error = models.TextField(blank=True)
    source_dir = models.CharField(max_length=500, blank=True)
    base_url = models.URLField()
    environment = models.CharField(
        max_length=20, choices=ENVIRONMENTS, default="production", editable=False
    )
    mailbox_kind = models.CharField(max_length=20, choices=MAILBOXES, default="dir")
    mailbox_target = models.CharField(max_length=500, blank=True)
    language = models.CharField(max_length=8, default="uz")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return self.name

    @classmethod
    def shown_modes(cls, own: str = "") -> list[tuple[str, str]]:
        """The modes a person may choose; those with code are hidden (settings), but a project
        that has one keeps it."""
        numbered = [(key, f"{n}-rejim: {label}") for n, (key, label) in enumerate(cls.MODES, 1)]
        if settings.SHOW_CODE_FEATURES:
            return numbered
        return [m for m in numbered if m[0] in {"admin", "account"} or m[0] == own]

    @property
    def uses_admin(self) -> bool:
        return self.mode in {"code_admin", "admin"}

    @property
    def mode_number(self) -> int:
        """1-4 in the order the form shows the modes (TZ FR-L13)."""
        return [key for key, _ in self.MODES].index(self.mode) + 1

    @property
    def mode_title(self) -> str:
        return f"{self.mode_number}-rejim: {self.get_mode_display()}"

    @property
    def discovers_site(self) -> bool:
        """Modes 1 and 2 have no code: pages and tasks are learned from the site itself."""
        return self.mode in {"admin", "account"}

    @property
    def start_urls(self) -> list[str]:
        return [u.strip() for u in self.extra_urls.replace("\n", ",").split(",") if u.strip()]

    @property
    def trusted_hosts(self) -> list[str]:
        """Sign-in hosts: the named SSO domains plus other domains the owner gave as entry pages."""
        from urllib.parse import urlsplit

        from yoriqnoma_core.safety.sso import parse_hosts

        hosts = list(parse_hosts(self.sso_hosts))
        own = urlsplit(self.base_url).hostname
        for url in self.start_urls:
            host = (urlsplit(url).hostname or "").lower()
            if host and host != (own or "").lower() and host not in hosts:
                hosts.append(host)
        return hosts

    @property
    def role_names(self) -> list[str]:
        """Mode 2: the names of the roles whose accounts were given."""
        names = [a.label or a.role for a in self.accounts.filter(alias="A").order_by("pk")]
        return names or ([self.account_role] if self.account_role else [])

    @property
    def has_code(self) -> bool:
        return self.mode in {"code", "code_admin"}

    def current_blueprint(self) -> BlueprintVersion | None:
        return self.blueprints.filter(is_current=True).order_by("-created_at").first()


class ProjectAccount(models.Model):
    """A test account for one role, given by the site owner (TZ FR-RL4)."""

    ALIASES = [("A", "A"), ("B", "B")]

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="accounts")
    role = models.CharField(max_length=60)
    label = models.CharField(max_length=60, blank=True)  # mode 2: the role's name in the manual
    alias = models.CharField(max_length=1, choices=ALIASES, default="A")
    login = models.CharField(max_length=200)
    password_enc = models.BinaryField()  # Fernet, key in var/secret.key

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["project", "role", "alias"], name="one_account_per_alias"
            )
        ]

    def __str__(self) -> str:
        return f"{self.role}:{self.alias} ({self.login})"


class BlueprintVersion(models.Model):
    SOURCES = [
        ("scan", "Skan"),
        ("upload", "Yuklangan"),
        ("admin", "Admin panelidagi rollar"),
        ("discovered", "Saytdan razvedka"),
    ]

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="blueprints")
    created_at = models.DateTimeField(auto_now_add=True)
    scanner_version = models.CharField(max_length=40, blank=True)
    source = models.CharField(max_length=10, choices=SOURCES, default="scan")
    path = models.CharField(max_length=500)
    report_path = models.CharField(max_length=500, blank=True)
    # {"exclude_pages": [...], "exclude_flows": [...], "rename_flows": {...}}
    overrides = models.JSONField(default=dict, blank=True)
    stats = models.JSONField(default=dict, blank=True)
    is_current = models.BooleanField(default=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.project.slug} @ {self.created_at:%Y-%m-%d %H:%M}"
