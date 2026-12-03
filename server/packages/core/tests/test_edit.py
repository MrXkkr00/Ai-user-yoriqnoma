"""The chat of a result: the plan of the model is applied by code, and only to this manual."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from yoriqnoma_core.render.style import ManualStyle, load_style, save_style, style_css
from yoriqnoma_core.writer.edit import Editor, numbered, summary
from yoriqnoma_core.writer.providers.base import LLMRequest, LLMResult, ProviderError
from yoriqnoma_schemas import QA, Article, Manual, Section, StepText

REWRITE = {"op": "rewrite", "numbers": [1]}


class Scripted:
    """Answers each task with the next scripted answer."""

    name = "scripted"
    model = "scripted"

    def __init__(self, **answers: Any) -> None:
        self.answers = {k: list(v) if isinstance(v, list) else [v] for k, v in answers.items()}
        self.prompts: list[tuple[str, str]] = []

    def capabilities(self) -> set[str]:
        return {"json_schema"}

    async def generate(self, req: LLMRequest, schema: type[BaseModel]) -> LLMResult[Any]:
        self.prompts.append((req.task, req.prompt))
        answer = self.answers[req.task].pop(0)
        if isinstance(answer, Exception):
            raise answer
        if req.task == "edit_plan":
            answer = {"understood": "x", "reply": "Bajarildi.", **answer}
        data = schema.model_validate(answer)
        return LLMResult(
            data=data,
            model=self.model,
            input_tokens=0,
            output_tokens=0,
            cost_usd=None,
            latency_s=0.0,
        )


def manual() -> Manual:
    def article(name: str) -> Article:
        return Article(
            flow_id=name.lower(),
            title=name,
            purpose=f"{name} haqida.",
            steps=[
                StepText(n=1, text="Sahifani oching."),
                StepText(
                    n=2, text="«Saqlash» tugmasini bosing.", image="images/a.png", markers=[3]
                ),
            ],
            notes=["Eslatma."],
        )

    return Manual(
        project="Sayt",
        role="xodim",
        role_label="Xodim",
        generated_at=datetime.now(UTC),
        source_mode="local",
        sections=[
            Section(id="start", stage="start", title="1. Boshlash", intro="Kirish.", articles=[]),
            Section(
                id="core",
                stage="core",
                title="2. Asosiy ishlar",
                intro="Asosiy.",
                articles=[article("Arizalar"), article("Hisobotlar"), article("Xodimlar")],
            ),
        ],
        faq=[QA(q="Savol?", a="Javob.")],
    )


async def edit(tmp_path: Path, request: str, **answers: Any) -> Any:
    provider = Scripted(**answers)
    editor = Editor(tmp_path, provider, {"Sinov 12345"})
    return await editor.apply(manual(), request, ["oldingi so'rov"]), provider


async def test_one_article_is_rewritten_and_the_others_stay(tmp_path: Path) -> None:
    before = manual()
    outcome, provider = await edit(
        tmp_path,
        "Arizalar bo'limidagi 1-qadamni olib tashla",
        edit_plan={"ops": [REWRITE], "reply": "1-qadam olib tashlandi."},
        edit_articles={
            "articles": [
                {
                    "number": 1,
                    "title": "Arizalar",
                    "purpose": "Arizalar haqida.",
                    "steps": [{"n": 2, "text": "«Saqlash» tugmasini bosing."}],
                    "notes": ["Eslatma."],
                },
                {"number": 2, "title": "Buzilgan", "purpose": "x", "steps": [], "notes": []},
            ]
        },
    )
    first, second = outcome.manual.sections[1].articles[:2]
    assert [s.text for s in first.steps] == ["«Saqlash» tugmasini bosing."]
    assert first.steps[0].image == "images/a.png" and first.steps[0].n == 1
    assert second == before.sections[1].articles[1]  # it was not asked about
    assert outcome.changes == ["«Arizalar» matni o'zgardi"]
    assert "oldingi so'rov" in provider.prompts[0][1]
    assert "• «Arizalar» matni o'zgardi" in summary(outcome)


async def test_the_picture_stays_when_its_step_goes(tmp_path: Path) -> None:
    outcome, _ = await edit(
        tmp_path,
        "2-qadam kerak emas",
        edit_plan={"ops": [REWRITE]},
        edit_articles={
            "articles": [
                {
                    "number": 1,
                    "title": "Arizalar",
                    "purpose": "Arizalar haqida.",
                    "steps": [{"n": 1, "text": "Sahifani oching."}],
                    "notes": [],
                }
            ]
        },
    )
    step = outcome.manual.sections[1].articles[0].steps[0]
    assert step.image == "images/a.png" and step.markers == [3]


async def test_words_order_removal_faq_and_look(tmp_path: Path) -> None:
    outcome, _ = await edit(
        tmp_path,
        "o'zgartir",
        edit_plan={
            "ops": [
                {"op": "replace_words", "find": "Sahifani", "put": "Bo'limni"},
                {"op": "move", "numbers": [3], "before": 1},
                {"op": "remove", "numbers": [2]},
                {"op": "remove_picture", "numbers": [1]},
                {"op": "intro", "section": "core"},
                {"op": "faq"},
                {"op": "title", "value": "Yangi nom"},
                {"op": "font_larger"},
                {"op": "color", "value": "#1B5E20"},
            ]
        },
        edit_intros={"sections": [{"id": "core", "intro": "Yangi kirish."}]},
        edit_faq={"items": [{"q": "Savol?", "a": "Javob."}, {"q": "Yana?", "a": "Ha."}]},
    )
    core = outcome.manual.sections[1]
    assert [a.title for a in core.articles] == ["Xodimlar", "Arizalar"]
    assert core.intro == "Yangi kirish." and core.articles[0].steps[0].text == "Bo'limni oching."
    assert not any(s.image for s in core.articles[1].steps)
    assert outcome.manual.project == "Yangi nom" and len(outcome.manual.faq) == 2
    style = load_style(tmp_path)
    assert style == ManualStyle(1.1, "#1B5E20") and "#1B5E20" in style_css(style)


async def test_bad_texts_never_get_in(tmp_path: Path) -> None:
    def answer(purpose: str) -> dict[str, Any]:
        return {
            "articles": [
                {"number": 1, "title": "Arizalar", "purpose": purpose, "steps": [], "notes": []}
            ]
        }

    for purpose in (
        "<b>Yangi</b> matn",
        "Ali Valiyevga yozing: ali.valiyev@mail.ru",
        "Administrator panelidan foydalaning.",
    ):
        outcome, _ = await edit(
            tmp_path,
            "matnni yangila",
            edit_plan={"ops": [REWRITE]},
            edit_articles=answer(purpose),
        )
        article = outcome.manual.sections[1].articles[0]
        assert article.purpose == "Arizalar haqida." and len(article.steps) == 2, purpose
        assert outcome.skipped
    # the contact the person typed in the chat is theirs to add
    outcome, _ = await edit(
        tmp_path,
        "aloqa uchun info@sayt.uz ni yoz",
        edit_plan={"ops": [REWRITE]},
        edit_articles=answer("Savol bo'lsa, info@sayt.uz ga yozing."),
    )
    assert "info@sayt.uz" in outcome.manual.sections[1].articles[0].purpose


async def test_a_question_changes_nothing_and_a_failure_is_told(tmp_path: Path) -> None:
    outcome, _ = await edit(
        tmp_path, "nechta bo'lim bor?", edit_plan={"ops": [], "reply": "Ikkita."}
    )
    assert outcome.reply == "Ikkita." and not outcome.changes
    nothing, _ = await edit(tmp_path, "?", edit_plan={"ops": [{"op": "rewrite", "numbers": [99]}]})
    assert not nothing.changes and nothing.reply.startswith("Hech narsa o'zgarmadi")
    with pytest.raises(ProviderError):
        await edit(tmp_path, "x", edit_plan=[ProviderError("yo'q"), ProviderError("yo'q")])


async def test_a_large_manual_goes_in_small_batches(tmp_path: Path) -> None:
    big = manual()
    core = big.sections[1]
    core.articles = [core.articles[0].model_copy(deep=True) for _ in range(9)]
    provider = Scripted(
        edit_plan={"ops": [{"op": "rewrite_all"}]},
        edit_articles=[{"articles": []}, {"articles": []}, {"articles": []}],
    )
    await Editor(tmp_path, provider, set()).apply(big, "qisqartir", [])
    assert [t for t, _ in provider.prompts].count("edit_articles") == 3
    assert len(numbered(big)) == 9


def test_a_broken_style_file_is_the_usual_look(tmp_path: Path) -> None:
    (tmp_path / "style.json").write_text('{"font_scale": "katta", "color": "red;"}')
    assert load_style(tmp_path) == ManualStyle() and style_css(ManualStyle()) == ""
    save_style(tmp_path, ManualStyle(9.0, "#12345G"))
    assert load_style(tmp_path) == ManualStyle(1.4, "")
