"""Last step of yuklash.sh: does everything that was installed really work? No internet used."""

from __future__ import annotations

import asyncio
import io
import os
import sys
from pathlib import Path

# the bundled libraries must be known before the first one is loaded
LIBS = os.environ.get("YQ_LIBS") or str(
    Path(sys.prefix).parent / "libs" / "usr" / "lib" / "x86_64-linux-gnu"
)
WANTED = f"{LIBS}:{LIBS}/nss:{LIBS}/pulseaudio"
if os.environ.get("LD_LIBRARY_PATH") != WANTED:
    os.environ["LD_LIBRARY_PATH"] = WANTED
    os.execv(sys.executable, [sys.executable, *sys.argv])


def django() -> None:
    import django as dj
    from django.core import management

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "yoriqnoma_local.settings")
    dj.setup()
    management.call_command("check", verbosity=0)
    management.call_command("migrate", interactive=False, verbosity=0)


def scanner() -> None:
    import yoriqnoma_scanner.api  # noqa: F401  (tree-sitter parsers)


def browser() -> None:
    from PIL import Image
    from playwright.async_api import async_playwright

    async def go() -> bytes:
        async with async_playwright() as pw:
            chrome = await pw.chromium.launch(headless=True)
            page = await chrome.new_page(viewport={"width": 640, "height": 240})
            await page.set_content(
                "<h1 style='font:40px sans-serif'>O‘zbekcha ğşç Ўзбекча</h1>"
                "<p style='font:30px sans-serif'>TELEFON 901234567</p>"
            )
            shot = await page.screenshot()
            assert len(await page.pdf(format="A4")) > 1000
            await chrome.close()
            return shot

    shot = asyncio.run(go())
    image = Image.open(io.BytesIO(shot)).convert("L")
    assert min(image.tobytes()) < 60, "brauzer harflarni chizmadi (shrift topilmadi)"
    ocr(shot)


def ocr(shot: bytes) -> None:
    import numpy
    from PIL import Image
    from rapidocr_onnxruntime import RapidOCR

    result, _ = RapidOCR()(numpy.array(Image.open(io.BytesIO(shot)).convert("RGB")))
    text = " ".join(str(line[1]) for line in result or [])
    assert "901234567" in text.replace(" ", ""), f"rasmdagi matn o'qilmadi: {text!r}"


def documents() -> None:
    import docx
    import pptx

    docx.Document().save(io.BytesIO())
    pptx.Presentation().save(io.BytesIO())


CHECKS = [
    ("Dastur va bazasi", django),
    ("Kod tahlili", scanner),
    ("Brauzer, shriftlar va rasmdagi matnni o'qish", browser),
    ("Word va PowerPoint", documents),
]
failed = False
for name, check in CHECKS:
    try:
        check()
        print(f"  OK  {name}")
    except Exception as exc:  # noqa: BLE001 - every problem is shown, then the script fails
        failed = True
        print(f"  XATO  {name}: {type(exc).__name__}: {exc}")
sys.exit(1 if failed else 0)
