"""Which forms the tool may really send, and which buttons it may press on its own record.

The role's work is shown by doing it: a record is made, changed and deleted again (TZ FR-E13).
Only a record that stays inside the system and can be taken back is made. What reaches other
people (messages, appeals, comments, announcements), money, accounts and settings is never
sent: those forms are filled in and shown, as before.
"""

from __future__ import annotations

import re

from yoriqnoma_core.text_uz import normalize_uz
from yoriqnoma_schemas import Step

MAKE = "make:"  # Flow.source of a flow that makes a record
OWN_RECORD = "own:record"  # Step.data of the click that opens the run's own record
MARK_DATA = {"fake:marker", "fake:marker_name"}


def is_marker(step: Step) -> bool:
    """The field whose unique value the record is known by afterwards."""
    return step.action == "fill" and step.data in MARK_DATA


def _words(*patterns: str) -> re.Pattern[str]:
    return re.compile(r"(?<![\w'])(?:" + "|".join(patterns) + r")(?![\w'])")


OPEN = _words(
    r"qo'sh(?:ish|ing)?",
    r"yarat(?:ish|ing)?",
    "yangi",
    "kiritish",
    "add",
    "create",
    "new",
    "добавить",
    "создать",
    "новый",
    "новая",
    "новое",
)
SAVE = _words(
    r"saqla(?:sh|ng)?",
    r"yarat(?:ish|ing)?",
    r"qo'sh(?:ish|ing)?",
    "kiritish",
    r"tasdiqla(?:sh|ng)?",
    "tayyor",
    "save",
    "create",
    "add",
    "ok",
    "сохранить",
    "создать",
    "добавить",
    "готово",
)
DELETE = _words(
    r"o'chir(?:ish|ing|ilsin)?",
    r"olib tashla(?:sh|ng)?",
    "delete",
    "remove",
    "удалить",
    "убрать",
)
EDIT = _words(
    r"tahrir(?:lash|la|lang)?",
    r"o'zgartir(?:ish|ing)?",
    "edit",
    "изменить",
    "редактировать",
)
CONFIRM = _words(
    "ha",
    "yes",
    "ok",
    "да",
    r"tasdiqla(?:sh|yman|ng)?",
    "confirm",
    "подтвердить",
)
CANCEL = _words(
    "yo'q",
    r"bekor(?: qilish)?",
    r"yop(?:ish)?",
    "no",
    "cancel",
    "close",
    "нет",
    "отмена",
    "закрыть",
    "orqaga",
    "back",
    "назад",
)
# an icon button has no name: its classes and its picture say what it does
DELETE_ICON = re.compile(r"(?i)trash|delete|remove|\bbin\b|o'?chir")
EDIT_ICON = re.compile(r"(?i)pencil|\bpen\b|edit|tahrir")
MENU_ICON = re.compile(
    r"(?i)^(?:⋮|…|\.\.\.|⋯|•••)$|kebab|ellipsis|more-?vert|three-?dots|dropdown-toggle"
)

# what is sent to other people, costs money or changes an account is never sent
DENY = _words(
    *(w + r"\w*" for w in ("xabar", "message", "murojaat", "shikoyat", "ariza", "taklif")),
    *(w + r"\w*" for w in ("сообщ", "обращ", "жалоб", "заявлен", "заявк", "приглас")),
    *(w + r"\w*" for w in ("complaint", "appeal", "invite", "invitation", "request", "chat")),
    *(w + r"\w*" for w in ("izoh", "sharh", "fikr", "comment", "review", "feedback", "коммент")),
    *(w + r"\w*" for w in ("отзыв", "to'lov", "to'la", "оплат", "плат", "pay", "checkout")),
    *(w + r"\w*" for w in ("buyurtma", "xarid", "sotib", "заказ", "корзин", "savat", "invoice")),
    r"orders?",
    r"cart",
    r"buy",
    r"pul",
    r"karta\w*",
    r"cards?",
    *(w + r"\w*" for w in ("o'tkazma", "transfer", "перевод", "obuna", "subscri", "подпис")),
    *(w + r"\w*" for w in ("parol", "password", "парол", "foydalanuvchi", "пользовател")),
    r"users?",
    *(w + r"\w*" for w in ("akkaunt", "account", "profil", "sozlama", "setting", "настрой")),
    *(w + r"\w*" for w in ("huquq", "permission", "роль", "ruxsat")),
    r"roll?(?:ar|i|lar)?",
    r"roles?",
    *(w + r"\w*" for w in ("e'lon", "elon", "announce", "объявлен", "bildirishnoma", "notif")),
    *(w + r"\w*" for w in ("уведомл", "рассыл", "newsletter", "sms", "push", "tarqat")),
    *(w + r"\w*" for w in ("nashr", "publish", "опублик", "import", "eksport", "export")),
    *(w + r"\w*" for w in ("register", "регистрац", "ro'yxatdan")),
    r"yubor(?:ish|ing)?",
    r"send",
    r"отправить",
)
DENY_PATH = re.compile(
    r"(?i)(^|[/_-])(messages?|chats?|pay(?:ments?)?|checkout|cart|profile|settings?|password|"
    r"feedback|comments?|reviews?|accounts?|users?|roles?)([/_-]|$)"
)
NOT_SENT = (
    "boshqa odamlarga, to'lovga yoki akkauntga tegishli: forma to'ldirildi, lekin yuborilmadi"
)
NO_MARK = "formada matn maydoni yo'q: yaratilgan yozuvni topib o'chirib bo'lmaydi, yuborilmadi"


def says(pattern: re.Pattern[str], *texts: str) -> bool:
    return any(pattern.search(normalize_uz(t)) for t in texts if t)


def refusal(path: str, *texts: str) -> str | None:
    """Why a form must not be sent, or None. ``texts``: its button, title and page name."""
    if says(DENY, *texts) or DENY_PATH.search(path):
        return NOT_SENT
    return None


def control_kind(name: str, hint: str) -> str:
    """ "delete", "edit", "menu" or "" for a button that stands with a record."""
    if name:
        if says(DELETE, name):
            return "delete"
        if says(EDIT, name):
            return "edit"
        if MENU_ICON.search(name.strip()):
            return "menu"
    if len(name) > 2:
        return ""  # it has a name of its own: the classes must not decide
    if DELETE_ICON.search(hint):
        return "delete"
    if EDIT_ICON.search(hint):
        return "edit"
    if MENU_ICON.search(hint):
        return "menu"
    return ""
