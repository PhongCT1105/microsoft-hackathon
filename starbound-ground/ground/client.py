"""Async HTTP client for the Space Race REST API.

Retry policy follows /docs/protocol section 2:
  * GETs, ws-ticket, and action batches that carry an idempotency_key are
    retried on 429/502/503/504 and transport errors (0.35s -> 0.8s -> 1.6s).
  * register, test stands, and keyless action batches are NEVER retried.
"""

from __future__ import annotations

import asyncio
import random
from typing import Any

import httpx

from .config import Config
from .guard import spend_allowed

RETRY_STATUS = {429, 502, 503, 504}
BACKOFF = (0.35, 0.8, 1.6)


class ApiError(Exception):
    def __init__(self, status: int, body: Any, path: str):
        super().__init__(f"HTTP {status} on {path}: {body}")
        self.status = status
        self.body = body
        self.path = path


class SpaceRaceClient:
    def __init__(self, cfg: Config, timeout: float = 20.0):
        self.cfg = cfg
        headers = {"Accept-Encoding": "gzip", "X-Spacerace-Source": "daemon"}
        if cfg.token:
            headers["Authorization"] = f"Bearer {cfg.token}"
        self._http = httpx.AsyncClient(base_url=cfg.api_url, headers=headers, timeout=timeout)

    async def aclose(self) -> None:
        await self._http.aclose()

    async def __aenter__(self) -> "SpaceRaceClient":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.aclose()

    async def _req(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: dict[str, Any] | None = None,
        retry: bool,
    ) -> Any:
        attempts = len(BACKOFF) + 1 if retry else 1
        last_exc: Exception | None = None
        for attempt in range(attempts):
            try:
                resp = await self._http.request(method, path, json=json, params=params)
            except (httpx.TransportError, httpx.TimeoutException) as exc:
                last_exc = exc
                if attempt + 1 < attempts:
                    await asyncio.sleep(BACKOFF[attempt] * (1 + random.random() * 0.25))
                    continue
                raise
            if resp.status_code in RETRY_STATUS and attempt + 1 < attempts:
                wait = BACKOFF[attempt]
                ra = resp.headers.get("Retry-After")
                if ra and ra.replace(".", "", 1).isdigit():
                    wait = max(wait, float(ra))
                await asyncio.sleep(wait * (1 + random.random() * 0.25))
                continue
            try:
                body = resp.json()
            except ValueError:
                body = resp.text
            if resp.status_code >= 400:
                raise ApiError(resp.status_code, body, path)
            return body
        raise last_exc or RuntimeError("unreachable")

    # ---- public ($0) -------------------------------------------------------
    async def health(self) -> dict[str, Any]:
        return await self._req("GET", "/v1/health", retry=True)

    async def event(self) -> dict[str, Any]:
        return await self._req("GET", "/v1/event", retry=True)

    async def catalog(self) -> dict[str, Any]:
        return await self._req("GET", "/v1/catalog", retry=True)

    async def leaderboard(self) -> dict[str, Any]:
        return await self._req("GET", "/v1/leaderboard", retry=True)

    async def macro_market(self) -> dict[str, Any]:
        return await self._req("GET", "/v1/market/macro", retry=True)

    async def orderbook(self, node_id: str | None = None, commodity: str | None = None) -> dict[str, Any]:
        params = {k: v for k, v in {"node_id": node_id, "commodity": commodity}.items() if v}
        return await self._req("GET", "/v1/market/orderbook", params=params, retry=True)

    async def rfps(self) -> dict[str, Any]:
        return await self._req("GET", "/v1/rfps", retry=True)

    async def p2p_listings(self) -> dict[str, Any]:
        return await self._req("GET", "/v1/p2p/listings", retry=True)

    async def public_comms(self, since_tick: int = 0) -> dict[str, Any]:
        return await self._req("GET", "/v1/comms", params={"since_tick": since_tick}, retry=True)

    async def register(self, name: str, archetype: str = "autonomous", members: list[str] | None = None,
                       passcode: str | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {"name": name, "archetype": archetype, "members": members or []}
        if passcode:
            payload["passcode"] = passcode
        return await self._req("POST", "/v1/register", json=payload, retry=False)

    # ---- company plane -----------------------------------------------------
    async def whoami(self) -> dict[str, Any]:
        return await self._req("GET", "/v1/company/whoami", retry=True)

    async def ws_ticket(self) -> str:
        body = await self._req("POST", "/v1/company/ws-ticket", retry=True)
        return body["ticket"]

    async def poll_stream(self, after_seq: int, limit: int = 1000) -> dict[str, Any]:
        return await self._req("GET", "/v1/company/stream",
                               params={"after_seq": after_seq, "limit": limit}, retry=True)

    async def company_events(self, since_tick: int = 0) -> dict[str, Any]:
        return await self._req("GET", "/v1/company/events", params={"since_tick": since_tick}, retry=True)

    async def telemetry(self, compact: bool = True) -> dict[str, Any]:
        """Metered cold-recovery snapshot: 2 compact / 16 ticks, 1 full / 32 ticks free."""
        return await self._req("GET", "/v1/company/telemetry",
                               params={"compact": 1 if compact else 0}, retry=True)

    async def p2p_contracts(self) -> dict[str, Any]:
        return await self._req("GET", "/v1/p2p/contracts", retry=True)

    async def submit_actions(self, actions: list[dict[str, Any]], idempotency_key: str | None) -> dict[str, Any]:
        payload: dict[str, Any] = {"actions": actions}
        if idempotency_key:
            payload["idempotency_key"] = idempotency_key
        return await self._req("POST", "/v1/company/actions", json=payload, retry=bool(idempotency_key))

    async def flight_stand(self, payload: dict[str, Any]) -> dict[str, Any]:
        """$2,000/run. Never retried. Blocked unless GROUND_ALLOW_SPEND=1."""
        if not spend_allowed():
            raise PermissionError("NO_SPEND_MODE: flight test stand costs $2,000")
        return await self._req("POST", "/v1/company/test-stand/flight", json=payload, retry=False)

    async def autonomy_stand(self, payload: dict[str, Any]) -> dict[str, Any]:
        """$750/run. Never retried. Blocked unless GROUND_ALLOW_SPEND=1."""
        if not spend_allowed():
            raise PermissionError("NO_SPEND_MODE: autonomy test stand costs $750")
        return await self._req("POST", "/v1/company/test-stand/autonomy", json=payload, retry=False)
