"""The look of one result (``style.json`` in its run folder), set in its chat (TZ FR-W9)."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path

NAME = "style.json"


@dataclass
class ManualStyle:
    font_scale: float = 1.0
    color: str = ""  # of the headings, "#1B5E20"; "": as designed


def load_style(run_dir: Path) -> ManualStyle:
    try:
        data = json.loads((run_dir / NAME).read_text(encoding="utf-8"))
        scale = min(1.4, max(0.8, float(data.get("font_scale", 1.0))))
        color = str(data.get("color", ""))
    except (OSError, ValueError, TypeError):
        return ManualStyle()
    return ManualStyle(scale, color if re.fullmatch(r"#[0-9a-fA-F]{6}", color) else "")


def save_style(run_dir: Path, style: ManualStyle) -> None:
    (run_dir / NAME).write_text(json.dumps(asdict(style)), encoding="utf-8")


def style_css(style: ManualStyle) -> str:
    """Rules after the manual's own stylesheet; '' for the usual look."""
    rules: list[str] = []
    if style.font_scale != 1.0:
        rules.append(f"body {{ font-size: {16 * style.font_scale:.1f}px; }}")
        rules.append(f"@media print {{ body {{ font-size: {12.5 * style.font_scale:.2f}pt; }} }}")
    if style.color:
        rules.append(f".cover h1, .section h2, .article h3 {{ color: {style.color}; }}")
    return "\n".join(rules)
