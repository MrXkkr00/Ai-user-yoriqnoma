"""Text inside images (TZ FR-E10): RapidOCR, offline, CPU. Results cached by image hash.

A personal value read from an image in a foreign or unknown zone is written over with a
made-up one (``som.paint_text``); nothing is blurred. In organization or published zones it
is kept and recorded as public.
"""

from __future__ import annotations

import hashlib
import io
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from PIL import Image

from yoriqnoma_core.safety.pii import find_pii

PUBLIC_ZONES = {"org", "editorial"}
# A capital letter right after a small one inside a word ("MBaHOB", "KapuMoB"): what the
# Latin OCR model makes of Cyrillic. Real Cyrillic, if the model returns it, counts too.
_MIXED = re.compile(r"[A-Za-z]*[a-z][A-Z][A-Za-z]*")
_CYRILLIC = re.compile(r"[\u0400-\u04ff]")


# Latin letters the model makes of Cyrillic ones; «JavaScript» has others, so it is readable
_LOOKALIKE = re.compile(r"[ABCEHKMNOPRTXYaceghkmnopruxyb]+")
# words written together («TypeError»); misread Cyrillic has single capitals inside («KapuMoB»)
_CAMEL = re.compile(r"(?:[A-Z]?[a-z]{2,})(?:[A-Z][a-z]{2,})+")


def unreadable(text: str) -> bool:
    """OCR text that may hide a name the PII rules cannot see (default-deny)."""
    if _CYRILLIC.search(text):
        return True
    return any(
        len(t) >= 4 and _MIXED.fullmatch(t) and _LOOKALIKE.fullmatch(t) and not _CAMEL.fullmatch(t)
        for t in re.findall(r"[A-Za-z]+", text)
    )


@dataclass
class OcrLine:
    text: str
    box: tuple[float, float, float, float]  # x0, y0, x1, y1 in crop pixels
    score: float


class OcrEngine:
    def __init__(self) -> None:
        self._engine: Any = None
        self._cache: dict[str, list[OcrLine]] = {}

    def _load(self) -> Any:
        if self._engine is None:
            from rapidocr_onnxruntime import RapidOCR

            self._engine = RapidOCR()
        return self._engine

    def read(self, image: Image.Image) -> list[OcrLine]:
        buf = io.BytesIO()
        image.save(buf, format="PNG")
        key = hashlib.sha256(buf.getvalue()).hexdigest()
        if key in self._cache:
            return self._cache[key]
        import numpy as np

        result, _ = self._load()(np.asarray(image.convert("RGB"))[:, :, ::-1])
        lines: list[OcrLine] = []
        for box, text, score in result or []:
            if float(score) < 0.5:
                continue
            xs = [float(p[0]) for p in box]
            ys = [float(p[1]) for p in box]
            lines.append(OcrLine(str(text), (min(xs), min(ys), max(xs), max(ys)), float(score)))
        self._cache[key] = lines
        return lines


@dataclass
class OcrHit:
    kind: str
    zone: str
    decision: str  # "kept" | "replaced"
    box: tuple[float, float, float, float]  # document CSS px
    value: str | None = None  # only for kept (public) values
    text: str = ""  # what is written over the line when it is replaced


def check_images(
    engine: OcrEngine,
    screenshot: Image.Image,
    images: list[dict[str, Any]],
    scale: float,
    ignore: set[str],
    is_org_email: Any,
    fake: Callable[[str, str], str],
) -> tuple[list[OcrHit], int]:
    """OCR every image box of the screenshot; return hits and the number of lines read.

    ``fake(kind, real)`` gives the made-up value for another person's real one.
    """
    hits: list[OcrHit] = []
    lines_read = 0
    for img in images:
        x, y, w, h = (float(img[k]) for k in ("x", "y", "w", "h"))
        box = (int(x * scale), int(y * scale), int((x + w) * scale), int((y + h) * scale))
        if box[2] <= box[0] or box[3] <= box[1] or box[1] >= screenshot.height:
            continue
        crop = screenshot.crop(box)
        zone = str(img.get("zone", "other"))
        for line in engine.read(crop):
            lines_read += 1
            x0, y0, x1, y1 = line.box
            doc = (
                x + x0 / scale - 4,
                y + y0 / scale - 4,
                x + x1 / scale + 4,
                y + y1 / scale + 4,
            )
            matches = find_pii(line.text, ignore)
            if not matches and zone not in PUBLIC_ZONES and unreadable(line.text):
                # Cyrillic read with a Latin model ("Иванов" -> "MBaHOB"): may be a name
                kind = "name" if len(line.text.split()) <= 3 else "text"
                new = fake(kind, line.text)
                hits.append(OcrHit("o'qib bo'lmaydigan matn", zone, "replaced", doc, text=new))
                continue
            new = line.text
            foreign = ""
            for m in sorted(matches, key=lambda x: x.start, reverse=True):
                if zone in PUBLIC_ZONES or (m.kind == "email" and is_org_email(m.value)):
                    hits.append(OcrHit(m.kind, zone, "kept", doc, m.value))
                    continue
                foreign = foreign or m.kind
                new = new[: m.start] + fake(m.kind, m.value) + new[m.end :]
            if foreign:
                hits.append(OcrHit(foreign, zone, "replaced", doc, text=new))
    return hits, lines_read
