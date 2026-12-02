"""PDF from the HTML (TZ FR-R3): Playwright page.pdf, A4, page numbers. No WeasyPrint."""

from __future__ import annotations

import asyncio
import html
from pathlib import Path

from playwright.async_api import async_playwright

from yoriqnoma_schemas import Manual

# The HTML loads pictures only when they are scrolled to; a page that is printed is never
# scrolled, so without this the PDF may have no pictures at all.
LOAD_PICTURES = """
async () => {
  const pictures = Array.from(document.images);
  for (const p of pictures) p.loading = 'eager';
  await Promise.all(pictures.map(p => p.decode().catch(() => null)));
  return pictures.filter(p => !p.complete || !p.naturalWidth).map(p => p.getAttribute('src'));
}
"""


async def _pdf(index: Path, out: Path, title: str) -> Path:
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        page = await browser.new_page()
        await page.goto(index.resolve().as_uri())
        await page.emulate_media(media="print")
        await page.wait_for_load_state("load")
        missing = await page.evaluate(LOAD_PICTURES)
        if missing:  # never silent: a manual without its pictures is not a manual
            raise RuntimeError(f"PDF uchun rasm ochilmadi: {', '.join(map(str, missing[:3]))}")
        await page.pdf(
            path=str(out),
            format="A4",
            print_background=True,
            display_header_footer=True,
            header_template=(
                "<div style='font-size:8px;width:100%;text-align:center;color:#888'>"
                f"{html.escape(title)}</div>"
            ),
            footer_template=(
                "<div style='font-size:8px;width:100%;text-align:center;color:#888'>"
                "<span class='pageNumber'></span> / <span class='totalPages'></span></div>"
            ),
            margin={"top": "18mm", "bottom": "16mm", "left": "14mm", "right": "14mm"},
        )
        await browser.close()
    return out


def html_to_pdf(index: Path, out: Path, manual: Manual) -> Path:
    title = f"{manual.project} — «{manual.role_label}» uchun yo'riqnoma"
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(_pdf(index, out, title))
    # called from inside an event loop: run in a helper thread with its own loop
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        return pool.submit(lambda: asyncio.run(_pdf(index, out, title))).result()
