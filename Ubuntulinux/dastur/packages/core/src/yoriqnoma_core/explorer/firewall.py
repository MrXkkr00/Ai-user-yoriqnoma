"""Network firewall and API-answer rewriting for one browser context (TZ SEC-4, FR-E10).

Every request of the page passes the SSRF host check (``HostGuard``, TZ SEC-10: every
redirect and every resource, each host's DNS answers) and ``PolicyEngine.allows_request``;
blocked requests are aborted and logged. Same-origin JSON answers are rewritten by the
privacy ledger (other people's data -> fakes) and by status patches (FR-E8) before the
page sees them.
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Request, Route

from yoriqnoma_core.explorer.pseudonymize import PrivacyLedger
from yoriqnoma_core.safety.policy_engine import PolicyEngine, RequestContext
from yoriqnoma_core.safety.url_guard import HostGuard, same_origin
from yoriqnoma_schemas import BlockedRequest


@dataclass
class StatusPatch:
    entity: str
    object_id: str
    field: str
    value: str


@dataclass
class Firewall:
    engine: PolicyEngine
    ledger: PrivacyLedger
    collections: set[str]
    log: list[BlockedRequest] = field(default_factory=list)
    patches: list[StatusPatch] = field(default_factory=list)
    probe: bool = False
    on_block: Callable[[BlockedRequest], None] | None = None
    guard: HostGuard | None = None
    read_only: bool = False  # a real person's account: changes never reach the site
    hold: bool = False  # a button is only being looked at: nothing that could change the site

    def own_ids(self) -> set[str]:
        return {i for ids in self.ledger.own_ids.values() for i in ids}

    def _ours(self, url: str) -> bool:
        """A record this run has made itself (its id is a part of the address)."""
        own = self.own_ids()
        return any(part in own for part in urlsplit(url).path.split("/") if part)

    async def handle(self, route: Route, request: Request) -> None:
        try:
            await self._decide(route, request)
        except PlaywrightError:
            # the page or the browser was closed while its answer was on the way: Playwright
            # would raise this error when the browser is closed, and the whole job would fail
            with contextlib.suppress(PlaywrightError):
                await route.abort()

    async def _decide(self, route: Route, request: Request) -> None:
        ctx = RequestContext(own_ids=self.own_ids(), collections=self.collections, probe=self.probe)
        blocked_host = await self.guard.check(request.url) if self.guard else None
        if blocked_host is not None:
            allowed, rule = False, f"ssrf: {blocked_host}"
        else:
            allowed, rule = self.engine.allows_request(
                request.method, request.url, request.resource_type, ctx
            )
        if not allowed:
            self._blocked(request, rule)
            await route.abort("blockedbyclient")
            return
        if self.hold and request.method not in {"GET", "HEAD", "OPTIONS"}:
            await route.abort("blockedbyclient")
            return
        if (
            self.read_only
            and request.method in {"PUT", "PATCH", "DELETE"}
            and not self._ours(request.url)
        ):
            # a page that saves by itself (a switch, the progress of a lesson): it is answered
            # here, so that it looks as usual and nothing changes on the site
            self._blocked(request, "read-only: akkaunt egasiniki")
            await route.fulfill(status=200, json={})
            return
        if (
            not self.probe
            and request.method == "GET"
            and request.resource_type in {"fetch", "xhr"}
            and same_origin(request.url, self.engine.base_url)
        ):
            try:
                response = await route.fetch()
            except Exception:  # noqa: BLE001 - network errors: let the page see them
                await route.continue_()
                return
            if "json" in response.headers.get("content-type", ""):
                try:
                    data = await response.json()
                except (ValueError, json.JSONDecodeError):
                    await route.fulfill(response=response)
                    return
                path = urlsplit(request.url).path
                data = self.ledger.transform_json(data, path)
                data = self._patch(data, path)
                await route.fulfill(response=response, json=data)
                return
            await route.fulfill(response=response)
            return
        await route.continue_()

    def _blocked(self, request: Request, rule: str) -> None:
        parts = urlsplit(request.url)
        blocked = BlockedRequest(
            method=request.method,
            url=f"{parts.scheme}://{parts.netloc}{parts.path}",
            rule=rule,
            at=datetime.now(UTC),
        )
        self.log.append(blocked)
        if self.on_block:
            self.on_block(blocked)

    def _patch(self, data: Any, path: str) -> Any:
        if not self.patches:
            return data
        entity = self.ledger.entity_for_path(path)

        def walk(node: Any) -> Any:
            if isinstance(node, list):
                return [walk(n) for n in node]
            if isinstance(node, dict):
                out = {k: walk(v) for k, v in node.items()}
                for p in self.patches:
                    if p.entity == entity and str(out.get("id")) == p.object_id and p.field in out:
                        out[p.field] = p.value
                return out
            return node

        return walk(data)
