"""Changes a person asks for in the chat of one result (TZ FR-W9).

The request, the manual's outline and the chat so far go to the model; it answers with a
plan. Articles that must be written anew are then sent in small batches with their full
text, so a large manual fits a small model. Everything the model returns is checked and
applied by code: a wrong number, a leaked tag or somebody's personal data never gets in.

What was asked stays in this result: nothing here touches another manual or the rules of
the program.
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, TypeVar

from pydantic import Field

from yoriqnoma_core.render.style import ManualStyle, load_style, save_style
from yoriqnoma_core.safety.pii import find_pii
from yoriqnoma_core.writer.answers import _Answer
from yoriqnoma_core.writer.providers.base import LLMProvider, LLMRequest, ProviderError
from yoriqnoma_core.writer.validate import ADMIN, format_problems
from yoriqnoma_schemas import QA, Article, Manual, StepText

BATCH = 4
HISTORY = 6
MAX_SHOWN = 12
UNCLEAR = "Hech narsa o'zgarmadi. Qaysi funksiya yoki qaysi matn ekanini aniqroq yozing."
A = TypeVar("A", bound=_Answer)

SYSTEM = (
    "Siz tayyor foydalanuvchi yo'riqnomasini odam so'raganidek o'zgartirasiz. Til: o'zbek "
    "tili, lotin yozuvi, oddiy va qisqa gaplar, o'quvchiga «siz» deb murojaat. Faqat so'ralgan "
    "joyni o'zgartiring, qolganini o'z holicha qoldiring. Tugma va maydon nomlarini «...» ichida "
    "aynan saqlang. Teg, markdown va shaxsiy ma'lumot yozmang. Javob faqat JSON."
)


OPS = """
Amallar (op):
- rewrite: numbers dagi funksiyalarning matni, qadami, eslatmasi yoki sarlavhasini o'zgartirish
- rewrite_all: hamma funksiya matnini o'zgartirish (qisqartirish, uslub)
- remove: numbers dagi funksiyalarni butunlay olib tashlash
- remove_picture: numbers dagi funksiyalarning rasmini olib tashlash
- move: numbers dagi funksiyani before raqamli funksiyadan oldinga ko'chirish (0 - eng oxiriga)
- replace_words: hamma joyda find matnini put matniga almashtirish
- intro: section id'li bo'limning kirish matnini o'zgartirish
- faq: savol-javob qo'shish, o'zgartirish yoki olib tashlash
- title: yo'riqnoma nomini value ga o'zgartirish
- font_larger, font_smaller: shriftni kattalashtirish yoki kichraytirish
- color: sarlavhalar rangi (to'q, oq qog'ozda o'qiladigan), value #RRGGBB ko'rinishida
Misollar:
so'rov: «Hisobot» so'zini hamma joyda «Jadval» qil va shriftni kattalashtir
ops: [{"op":"replace_words","find":"Hisobot","put":"Jadval"},{"op":"font_larger"}]
so'rov: 5-funksiyaga ehtiyot bo'lish haqida eslatma qo'sh
ops: [{"op":"rewrite","numbers":[5]}]
so'rov: 4-funksiya kerak emas
ops: [{"op":"remove","numbers":[4]}]
so'rov: 7-funksiya 3-funksiyadan oldin tursin
ops: [{"op":"move","numbers":[7],"before":3}]
so'rov: sarlavhalar ko'k bo'lsin
ops: [{"op":"color","value":"#1D4ED8"}]
so'rov: savol-javobga narx haqida savol qo'sh
ops: [{"op":"faq"}]
so'rov: bu yo'riqnoma kim uchun?
ops: []
"""
OpName = Literal[
    "rewrite",
    "rewrite_all",
    "remove",
    "remove_picture",
    "move",
    "replace_words",
    "intro",
    "faq",
    "title",
    "font_larger",
    "font_smaller",
    "color",
]


class Op(_Answer):
    op: OpName
    numbers: list[int] = Field(default_factory=list, description="funksiya raqamlari")
    find: str = ""
    put: str = ""
    before: int = 0
    section: str = ""
    value: str = ""


class Plan(_Answer):
    """The model first says what is asked (it then plans better), and answers last."""

    understood: str = Field(description="odam nima so'rayapti: bitta gap")
    ops: list[Op] = Field(description="bajariladigan amallar; faqat savol bo'lsa, bo'sh")
    reply: str = Field(description="odamga 1-2 gaplik javob (bo'sh emas)")

    def numbers(self, op: OpName) -> list[int]:
        return sorted({n for o in self.ops if o.op == op for n in o.numbers})

    def of(self, op: OpName) -> list[Op]:
        return [o for o in self.ops if o.op == op]


class StepEdit(_Answer):
    n: int = Field(description="eski qadam raqami; yangi qadam uchun 0")
    text: str


class ArticleEdit(_Answer):
    number: int
    title: str
    purpose: str
    steps: list[StepEdit] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class ArticleEdits(_Answer):
    articles: list[ArticleEdit] = Field(default_factory=list)


class IntroEdit(_Answer):
    id: str
    intro: str


class IntroEdits(_Answer):
    sections: list[IntroEdit] = Field(default_factory=list)


class FaqItem(_Answer):
    q: str
    a: str


class FaqEdits(_Answer):
    items: list[FaqItem] = Field(default_factory=list)


@dataclass
class EditOutcome:
    manual: Manual
    reply: str
    changes: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


BeforeCall = Callable[[str], Awaitable[None] | None]


def numbered(manual: Manual) -> list[tuple[int, str, Article]]:
    """(number, section id, article) in the order the manual shows them."""
    out: list[tuple[int, str, Article]] = []
    for section in manual.sections:
        if section.stage == "unverified":
            continue
        for article in section.articles:
            out.append((len(out) + 1, section.id, article))
    return out


def outline(manual: Manual) -> str:
    lines: list[str] = []
    last = ""
    # section titles without their own numbers: «2» must mean the second function only
    titles = {s.id: re.sub(r"^\d+[.]\s*", "", s.title) for s in manual.sections}
    items = numbered(manual)
    for number, section, article in items:
        if section != last:
            lines.append(f"Bo'lim «{titles[section]}», id: {section}")
            last = section
        lines.append(f"  {number}-funksiya: {article.title}")
    lines.append(f"Jami {len(items)} ta funksiya, oxirgisi {len(items)}-funksiya.")
    lines.append(f"Savol-javoblar: {len(manual.faq)} ta")
    return "\n".join(lines)


def _article_json(number: int, a: Article) -> dict[str, Any]:
    return {
        "number": number,
        "title": a.title,
        "purpose": a.purpose,
        "steps": [{"n": s.n, "text": s.text} for s in a.steps],
        "notes": a.notes,
    }


class Editor:
    def __init__(
        self,
        run_dir: Path,
        provider: LLMProvider,
        ignore: Iterable[str],
        cancelled: Callable[[], bool] | None = None,
    ) -> None:
        self.run_dir = run_dir
        self.provider = provider
        self.ignore = set(ignore)
        self.cancelled = cancelled or (lambda: False)
        self.skipped: list[str] = []

    async def _ask(self, task: str, prompt: str, schema: type[A], max_tokens: int) -> A:
        last: ProviderError | None = None
        for temperature in (0.0, 0.4):  # a looped answer is asked again a little freer
            req = LLMRequest(
                task=task,
                system=SYSTEM,
                prompt=prompt,
                max_tokens=max_tokens,
                temperature=temperature,
            )
            try:
                return (await self.provider.generate(req, schema)).data
            except ProviderError as exc:
                last = exc
        assert last is not None
        raise last

    # --- checks -------------------------------------------------------------------

    def _good(self, text: str, request: str, old: str = "") -> bool:
        text = text.strip()
        if not text:
            return False
        if text == old.strip():
            return True
        _soft, hard = format_problems(text)
        if hard:
            self.skipped.append(f"«{text[:60]}»: {hard[0]}")
            return False
        # what the person typed in the chat, or what was there before, is theirs to keep
        left = [m for m in find_pii(text, self.ignore) if m.value not in request + old]
        if left:
            self.skipped.append("matnda shaxsiy ma'lumot bor, yozilmadi")
            return False
        if ADMIN.search(text) and not ADMIN.search(request + old):
            self.skipped.append("matnda administrator qismi bor, yozilmadi")
            return False
        return True

    # --- the whole request ----------------------------------------------------------

    async def apply(self, manual: Manual, request: str, history: list[str]) -> EditOutcome:
        manual = manual.model_copy(deep=True)
        plan = await self._plan(manual, request, history)
        if not plan.ops:
            return EditOutcome(manual, plan.reply.strip() or UNCLEAR)
        items = numbered(manual)
        by_number = {n: a for n, _s, a in items}
        changes: list[str] = []
        everything = bool(plan.of("rewrite_all"))
        wanted = sorted(by_number) if everything else plan.numbers("rewrite")
        wanted = [n for n in wanted if n in by_number and n not in plan.numbers("remove")]
        for start in range(0, len(wanted), BATCH):
            if self.cancelled():
                break
            batch = {n: by_number[n] for n in wanted[start : start + BATCH]}
            changes += await self._rewrite(batch, request, history)
        for n in plan.numbers("remove_picture"):
            if n in by_number:
                changes += self._no_picture(by_number[n])
        changes += self._replace(manual, plan.of("replace_words"), request)
        changes += await self._intros(manual, [o.section for o in plan.of("intro")], request)
        if plan.of("faq"):
            changes += await self._faq(manual, request, history)
        changes += self._move(manual, plan.of("move"), by_number)
        gone = [by_number[n] for n in plan.numbers("remove") if n in by_number]
        changes += self._remove(manual, gone)
        for op in plan.of("title"):
            if self._good(op.value, request):
                manual.project = op.value.strip()[:120]
                changes.append("yo'riqnoma nomi o'zgardi")
        changes += self._style(plan)
        reply = plan.reply.strip() or "Bajarildi."
        if not changes:
            reply = UNCLEAR
        return EditOutcome(manual, reply, changes, self.skipped)

    async def _plan(self, manual: Manual, request: str, history: list[str]) -> Plan:
        earlier = "\n".join(f"- {h}" for h in history[-HISTORY:]) or "yo'q"
        prompt = (
            f"Yo'riqnoma: {manual.project}, rol: {manual.role_label}.\n"
            f"Bo'limlar va funksiyalar:\n{outline(manual)}\n\n"
            f"Shu chatda oldin so'ralganlar:\n{earlier}\n\n"
            f"Hozirgi so'rov:\n{request}\n\n"
            "So'rovni bajarish rejasini tuzing. Funksiyani nomi yoki raqamidan toping. "
            "So'rovda bir nechta ish bo'lsa, har biriga alohida op yozing. So'ralmagan narsani "
            "qo'shmang. Faqat savol berilgan bo'lsa, ops bo'sh bo'lsin va savolga javobni reply "
            "ga yozing. reply da funksiya raqamini emas, nomini ayting."
            f"{OPS}"
        )
        return await self._ask("edit_plan", prompt, Plan, 900)

    async def _rewrite(
        self, batch: dict[int, Article], request: str, history: list[str]
    ) -> list[str]:
        data = [_article_json(n, a) for n, a in batch.items()]
        earlier = "\n".join(f"- {h}" for h in history[-HISTORY:]) or "yo'q"
        prompt = (
            f"So'rov:\n{request}\n\nOldingi so'rovlar (ular ham kuchda):\n{earlier}\n\n"
            "Quyidagi funksiyalarni so'rovga mos o'zgartiring va to'liq qaytaring. So'rov "
            "tegmagan matnni aynan qaytaring. Qadamning n raqamini saqlang, yangi qadamga n=0 "
            f"yozing, keraksiz qadamni tashlab keting.\n{json.dumps(data, ensure_ascii=False)}"
        )
        answer = await self._ask("edit_articles", prompt, ArticleEdits, 1200 * len(batch))
        changes: list[str] = []
        for edit in answer.articles:
            article = batch.get(edit.number)
            if article is not None and self._apply_article(article, edit, request):
                changes.append(f"«{article.title}» matni o'zgardi")
        return changes

    def _apply_article(self, article: Article, edit: ArticleEdit, request: str) -> bool:
        before = article.model_dump()
        if self._good(edit.title, request, article.title):
            article.title = edit.title.strip()[:160]
        if self._good(edit.purpose, request, article.purpose):
            article.purpose = edit.purpose.strip()
        old_steps = {s.n: s for s in article.steps}
        steps: list[StepText] = []
        used: set[int] = set()
        for item in edit.steps:
            old = old_steps.get(item.n) if item.n not in used else None
            text = item.text.strip()
            if not self._good(text, request, old.text if old else ""):
                if old is None:
                    continue
                text = old.text
            if old is not None:
                used.add(item.n)
            base = old or StepText(n=0, text="")
            steps.append(base.model_copy(update={"text": text, "n": len(steps) + 1}))
        if steps:
            lost = next((s for s in article.steps if s.image and s.n not in used), None)
            if lost is not None and not any(s.image for s in steps):
                # the step went, its picture stays with the function
                keep = {"image": lost.image, "markers": lost.markers, "state_id": lost.state_id}
                steps[-1] = steps[-1].model_copy(update=keep)
            article.steps = steps
        article.notes = [n.strip() for n in edit.notes if self._good(n, request)][:5]
        return article.model_dump() != before

    @staticmethod
    def _no_picture(article: Article) -> list[str]:
        if not any(s.image for s in article.steps):
            return []
        article.steps = [s.model_copy(update={"image": None, "markers": []}) for s in article.steps]
        return [f"«{article.title}» rasmi olib tashlandi"]

    def _replace(self, manual: Manual, items: list[Op], request: str) -> list[str]:
        changes: list[str] = []
        for item in items:
            find, put = item.find.strip(), item.put.strip()
            if len(find) < 2 or find == put or (put and not self._good(put, request, find)):
                continue
            pattern = re.compile(re.escape(find))
            count = 0

            def swap(text: str, p: re.Pattern[str] = pattern, new: str = put) -> str:
                nonlocal count
                out, n = p.subn(lambda _m: new, text)
                count += n
                return out

            for section in manual.sections:
                if section.stage == "unverified":
                    continue
                section.intro = swap(section.intro)
                for a in section.articles:
                    a.title, a.purpose = swap(a.title), swap(a.purpose)
                    a.notes = [swap(n) for n in a.notes]
                    for step in a.steps:
                        step.text = swap(step.text)
            for qa in manual.faq:
                qa.q, qa.a = swap(qa.q), swap(qa.a)
            for ref in manual.reference:
                ref.page_title, ref.purpose = swap(ref.page_title), swap(ref.purpose)
            if count:
                changes.append(f"«{find}» o'rniga «{put}» yozildi ({count} joyda)")
        return changes

    async def _intros(self, manual: Manual, ids: list[str], request: str) -> list[str]:
        chosen = [s for s in manual.sections if s.id in set(ids) and s.stage != "unverified"]
        if not chosen:
            return []
        data = [{"id": s.id, "title": s.title, "intro": s.intro} for s in chosen]
        prompt = (
            f"So'rov:\n{request}\n\nShu bo'limlarning kirish matnini so'rovga mos o'zgartiring:\n"
            f"{json.dumps(data, ensure_ascii=False)}"
        )
        answer = await self._ask("edit_intros", prompt, IntroEdits, 600)
        by_id = {s.id: s for s in chosen}
        changes: list[str] = []
        for edit in answer.sections:
            section = by_id.get(edit.id)
            if section is None or edit.intro.strip() == section.intro:
                continue
            if self._good(edit.intro, request, section.intro):
                section.intro = edit.intro.strip()
                changes.append(f"«{section.title}» kirish matni o'zgardi")
        return changes

    async def _faq(self, manual: Manual, request: str, history: list[str]) -> list[str]:
        data = [{"q": x.q, "a": x.a} for x in manual.faq]
        prompt = (
            f"So'rov:\n{request}\n\nSavol-javoblar ro'yxatini so'rovga mos o'zgartirib, to'liq "
            f"qaytaring:\n{json.dumps(data, ensure_ascii=False)}"
        )
        answer = await self._ask("edit_faq", prompt, FaqEdits, 2500)
        old = [x.q + x.a for x in manual.faq]
        new: list[QA] = []
        for item in answer.items:
            kept = item.q + item.a in old
            if kept or (self._good(item.q, request) and self._good(item.a, request)):
                new.append(QA(q=item.q.strip(), a=item.a.strip()))
        if [x.q + x.a for x in new] == old or (not new and old and not answer.items):
            return []
        manual.faq = new
        return ["savol-javoblar o'zgardi"]

    @staticmethod
    def _move(manual: Manual, moves: list[Op], by_number: dict[int, Article]) -> list[str]:
        changes: list[str] = []
        for move in moves:
            article = by_number.get(move.numbers[0]) if move.numbers else None
            before = by_number.get(move.before)
            if article is None or article is before or (move.before and before is None):
                continue
            home = next(s for s in manual.sections if any(a is article for a in s.articles))
            target = home
            if before is not None:
                target = next(s for s in manual.sections if any(a is before for a in s.articles))
            home.articles = [a for a in home.articles if a is not article]
            index = len(target.articles)
            if before is not None:
                index = next(i for i, a in enumerate(target.articles) if a is before)
            target.articles.insert(index, article)
            changes.append(f"«{article.title}» joyi o'zgardi")
        return changes

    @staticmethod
    def _remove(manual: Manual, articles: list[Article]) -> list[str]:
        changes: list[str] = []
        for article in articles:
            for section in manual.sections:
                kept = [a for a in section.articles if a is not article]
                if len(kept) != len(section.articles):
                    section.articles = kept
                    changes.append(f"«{article.title}» olib tashlandi")
        return changes

    def _style(self, plan: Plan) -> list[str]:
        style: ManualStyle = load_style(self.run_dir)
        changes: list[str] = []
        for name, step in (("font_larger", 0.1), ("font_smaller", -0.1)):
            if not any(o.op == name for o in plan.ops):
                continue
            scale = round(min(1.4, max(0.8, style.font_scale + step)), 2)
            if scale != style.font_scale:
                style.font_scale = scale
                changes.append("shrift kattalashtirildi" if step > 0 else "shrift kichraytirildi")
        for op in plan.of("color"):
            if re.fullmatch(r"#[0-9a-fA-F]{6}", op.value.strip()):
                style.color = op.value.strip()
                changes.append("sarlavha rangi o'zgardi")
        if changes:
            save_style(self.run_dir, style)
        return changes


def summary(outcome: EditOutcome) -> str:
    """What the chat shows: the answer and the list of what has really changed."""
    lines = [outcome.reply]
    shown = outcome.changes[:MAX_SHOWN]
    lines += [f"• {c}" for c in shown]
    if len(outcome.changes) > len(shown):
        lines.append(f"• yana {len(outcome.changes) - len(shown)} ta o'zgarish")
    lines += [f"Yozilmadi: {s}" for s in outcome.skipped[:3]]
    return "\n".join(lines)
