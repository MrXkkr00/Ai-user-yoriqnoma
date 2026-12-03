"""State snapshots (TZ FR-E9, FR-E10): replace, screenshot, elements, SoM, aria.

Nothing is blurred: the picture shows all that the signed-in account sees. Order matters:
other people's data is replaced in the page BEFORE the screenshot; what could not be
replaced there (text in images) is written over with a made-up value before the image is
saved. Only then are the image, elements and aria text stored.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PIL import Image
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Page

from yoriqnoma_core.explorer import js
from yoriqnoma_core.explorer.ocr import OcrEngine, check_images
from yoriqnoma_core.explorer.problems import ProblemLog, template
from yoriqnoma_core.explorer.pseudonymize import NEUTRAL_AVATAR, PrivacyLedger
from yoriqnoma_core.explorer.ready import LAZY_IMAGES_JS, PageNotReady, wait_ready
from yoriqnoma_core.explorer.session import path_template
from yoriqnoma_core.explorer.som import draw_som, paint_text
from yoriqnoma_core.safety.pii import NAME_HEADERS, find_pii
from yoriqnoma_core.safety.url_guard import route_of
from yoriqnoma_schemas import BBox, Element, NetCall, State, Target

MAX_ELEMENTS = 80


def normalize_for_hash(aria: str) -> str:
    text = re.sub(r"\d+", "#", aria)
    return re.sub(r"\s+", " ", text)


@dataclass
class CaptureStats:
    ocr_images: int = 0
    ocr_lines: int = 0
    leftovers_masked: int = 0


@dataclass
class Capturer:
    run_dir: Path
    ledger: PrivacyLedger
    forbidden_patterns: list[str]
    max_height: int
    ocr: OcrEngine | None
    # links that stay out of the text (default: all forbidden ones) and the role's own pages
    text_patterns: list[str] | None = None
    role_patterns: list[str] = field(default_factory=list)
    problems: ProblemLog | None = None
    states: list[State] = field(default_factory=list)
    stats: CaptureStats = field(default_factory=CaptureStats)
    _counter: int = 0

    @property
    def images_dir(self) -> Path:
        path = self.run_dir / "capture" / "images"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def text_forbidden(self) -> list[str]:
        return self.forbidden_patterns if self.text_patterns is None else self.text_patterns

    def _role_page(self, path: str) -> bool:
        """The role's own page, unless a narrower rule forbids it («/:slug» and «/manage»)."""

        def width(patterns: list[str]) -> int:
            found = [p.count("[^/]*") + 5 * p.count(".*") for p in patterns if re.match(p, path)]
            return min(found, default=99)

        own = width(self.role_patterns)
        return own < 99 and own < width(self.text_forbidden())

    def next_id(self) -> str:
        self._counter = max(self._counter, len(self.states)) + 1
        return f"s{self._counter:03d}"

    async def settle(self, page: Page) -> str | None:
        """Wait for the fully loaded page; the loading sign that stayed, or None."""
        sign = await wait_ready(page)
        try:
            await page.evaluate(
                "() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))"
            )
        except PlaywrightError:
            pass
        await asyncio.sleep(0.15)
        return sign

    async def snapshot(
        self,
        page: Page,
        *,
        account: str,
        network: list[NetCall],
        flow_id: str | None = None,
        step_index: int | None = None,
        entity: str | None = None,
        entity_status: str | None = None,
        patched: bool = False,
        parent_id: str | None = None,
        trigger: str | None = None,
        strict: bool = False,
        reload: bool = False,
    ) -> State:
        """``strict``: a page that never finishes loading raises ``PageNotReady``.

        ``reload``: such a page is opened once more first (nothing typed on it is lost).
        """
        sign = await self.settle(page)
        if sign and reload:
            await page.reload()
            sign = await self.settle(page)
        if sign and strict:
            raise PageNotReady(f"sahifa to'liq yuklanmadi («{sign}»)")
        try:
            await page.evaluate(LAZY_IMAGES_JS, self.max_height)
            await wait_ready(page, timeout_s=5, weak_timeout_s=3)
        except PlaywrightError:
            pass
        names = sorted(NAME_HEADERS)
        args = {
            "nameHeaders": names,
            "editorialIsUgc": self.ledger.editorial_is_ugc,
            "ugcHeaders": sorted(self.ledger.ugc_headers),
        }
        scan: dict[str, Any] = await page.evaluate(js.PRIVACY_SCAN, args)
        # input hints («+998901234567» as a format example) are the site's own UI text
        self.ledger.public_values.update(str(p) for p in scan.get("placeholders", []) if p)
        decision = self.ledger.decide_dom(scan)
        if decision.nodes or decision.inputs or decision.avatar:
            await page.evaluate(
                js.APPLY_REPLACEMENTS,
                {
                    "nodes": decision.nodes,
                    "inputs": decision.inputs,
                    "neutralAvatar": NEUTRAL_AVATAR if decision.avatar else "",
                },
            )
        counts = self.ledger.take_counts()
        for key, n in decision.counts.items():
            counts[key] = counts.get(key, 0) + n

        # what is still foreign after the replacement is written over in the image
        paint: list[tuple[tuple[float, float, float, float], str]] = []
        rescan: dict[str, Any] = await page.evaluate(js.PRIVACY_SCAN, args)
        ignore = self.ledger.ignore()
        for node in rescan.get("nodes", []):
            if node["zone"] in {"org", "editorial"}:
                continue
            text = str(node["text"])
            left = find_pii(text, ignore)
            if left:
                x, y = float(node["x"]), float(node["y"])
                box = (x, y, x + float(node["w"]), y + float(node["h"]))
                paint.append((box, " ".join(self.ledger.replaced(text, left).split())))
                counts["other:painted"] = counts.get("other:painted", 0) + 1
        # a link to the admin or to another role's page: seen in the picture as the account
        # sees it, but never named in the manual's text
        foreign: list[dict[str, Any]] = [
            link
            for link in await page.evaluate(js.FORBIDDEN_LINKS, self.text_forbidden())
            if not self._role_page(str(link["path"]))
        ]
        not_for_text = [BBox(x=k["x"], y=k["y"], w=k["w"], h=k["h"]) for k in foreign]
        if self.problems is not None:
            signed_in = account != "guest"
            await self.problems.inspect(
                page, sorted({template(str(k["path"])) for k in foreign}) if signed_in else ()
            )

        raw_elements: list[dict[str, Any]] = await page.evaluate(
            js.COLLECT_ELEMENTS, self.max_height
        )
        elements = self._elements(raw_elements, not_for_text)

        height = await page.evaluate("() => document.documentElement.scrollHeight")
        width = page.viewport_size["width"] if page.viewport_size else 1280
        clip_h = max(200, min(int(height), self.max_height))
        png = await page.screenshot(
            full_page=True, clip={"x": 0, "y": 0, "width": width, "height": clip_h}
        )
        image = Image.open(io.BytesIO(png)).convert("RGB")
        scale = image.width / width

        if self.ocr is not None and scan.get("images"):
            hits, lines = check_images(
                self.ocr,
                image,
                scan["images"],
                scale,
                ignore,
                self.ledger.is_org_email,
                self.ledger.datagen.substitute,
            )
            self.stats.ocr_images += len(scan["images"])
            self.stats.ocr_lines += lines
            for hit in hits:
                key = f"{hit.zone}:{'kept' if hit.decision == 'kept' else 'painted'}"
                counts[key] = counts.get(key, 0) + 1
                if hit.decision == "kept" and hit.value:
                    self.ledger.public_values.add(hit.value)
                else:
                    paint.append((hit.box, hit.text))
        for box, text in paint:
            paint_text(image, box, text, scale)

        aria = ""
        try:
            aria = await page.locator("body").aria_snapshot(timeout=5000)
        except PlaywrightError:
            aria = await page.evaluate(js.PAGE_TEXT)
        ignore = self.ledger.ignore()
        leftovers = find_pii(aria, ignore)
        if leftovers:
            aria = self.ledger.replaced(aria, leftovers)
            self.stats.leftovers_masked += len(leftovers)
            counts["other:substituted"] = counts.get("other:substituted", 0) + len(leftovers)
        for el in elements:
            found = find_pii(el.name, ignore)
            if found:
                el.name = self.ledger.replaced(el.name, found)

        state_id = self.next_id()
        clean = self.images_dir / f"{state_id}_clean.png"
        som = self.images_dir / f"{state_id}_som.png"
        image.save(clean, optimize=True)
        draw_som(image, elements, scale).save(som, optimize=True)

        url = page.url
        title = ""
        try:
            title = await page.title()
        except PlaywrightError:
            pass
        digest = hashlib.sha256(
            (path_template(route_of(url)) + "\n" + normalize_for_hash(aria)).encode()
        ).hexdigest()[:16]
        state = State(
            id=state_id,
            hash=digest,
            url=url,
            title=title,
            flow_id=flow_id,
            step_index=step_index,
            account="guest" if account == "guest" else ("B" if account.endswith(":B") else "A"),
            images={"clean": f"images/{clean.name}", "som": f"images/{som.name}"},
            elements=elements,
            aria=aria[:20000],
            entity=entity,
            entity_status=entity_status,
            patched=patched,
            network=list(network)[-60:],
            substituted=sum(
                v for k, v in counts.items() if k.endswith((":substituted", ":painted"))
            ),
            kept_public=sum(v for k, v in counts.items() if k.endswith(":kept")),
            privacy=counts,
            parent_id=parent_id,
            trigger=trigger,
            viewport=(width, clip_h),
        )
        self.states.append(state)
        return state

    @staticmethod
    def _elements(raw: list[dict[str, Any]], not_for_text: list[BBox]) -> list[Element]:
        out: list[Element] = []
        for item in raw:
            box = BBox(x=item["x"], y=item["y"], w=item["w"], h=item["h"])
            if any(box.intersects(h) for h in not_for_text):
                continue
            name = str(item.get("name") or "")
            role = str(item.get("role") or "generic")
            if item.get("label"):
                target = Target(label=str(item["label"]))
            elif name and role not in {"generic"}:
                target = Target(role=role, name=name)
            elif item.get("testid"):
                target = Target(testid=str(item["testid"]))
            else:
                target = Target(css=str(item.get("css") or item.get("tag") or "body"))
            out.append(
                Element(
                    marker=len(out) + 1,
                    role=role,
                    name=name,
                    bbox=box,
                    selector=target,
                    kind=item.get("kind", "other"),
                    enabled=bool(item.get("enabled", True)),
                    css=str(item.get("css") or "") or None,
                )
            )
            if len(out) >= MAX_ELEMENTS:
                break
        return out
