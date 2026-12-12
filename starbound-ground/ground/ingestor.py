"""WebSocket stream ingestor with HTTP cursor backfill.

Implements the reconnect state machine in /docs/protocol section 4:
  * mint a fresh single-use ticket per connection
  * hello frame -> detect epoch reset / eviction gap
  * stream_lagged -> HTTP backfill loop over /v1/company/stream
  * capped backoff reconnect 0.5 -> 1 -> 2 -> 5 s
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Awaitable, Callable

import websockets

from .client import SpaceRaceClient
from .db import Store

log = logging.getLogger("ingestor")
RECONNECT_BACKOFF = (0.5, 1.0, 2.0, 5.0)

PacketHook = Callable[[dict[str, Any]], Awaitable[None] | None]


class Ingestor:
    def __init__(self, client: SpaceRaceClient, store: Store, on_packet: PacketHook | None = None):
        self.client = client
        self.store = store
        self.on_packet = on_packet
        self.epoch: int | None = None
        self.stop = asyncio.Event()

    async def backfill(self) -> int:
        """Drain the HTTP cursor until has_more is false. Returns packets stored."""
        total = 0
        while True:
            _, last = self.store.cursor()
            page = await self.client.poll_stream(after_seq=last, limit=1000)
            epoch = int(page.get("stream_epoch", 0))
            stored_epoch, _ = self.store.cursor()
            if stored_epoch is not None and epoch != stored_epoch:
                self.store.reset_epoch(epoch)
                continue
            ev = page.get("buffer_evicted_before_seq")
            if ev is not None and last and last + 1 < ev:
                self.store.log("gap", {"after_seq": last, "evicted_before_seq": ev})
                log.warning("eviction gap: packets %s..%s lost", last + 1, ev - 1)
            packets = page.get("packets") or []
            total += self.store.ingest(epoch, packets)
            self.epoch = epoch
            await self._fire(packets)
            if not page.get("has_more") or not packets:
                return total

    async def _fire(self, packets: list[dict[str, Any]]) -> None:
        if not self.on_packet:
            return
        for p in packets:
            r = self.on_packet(p)
            if asyncio.iscoroutine(r):
                await r

    def _handle_hello(self, hello: dict[str, Any]) -> None:
        epoch = int(hello.get("stream_epoch", 0))
        stored_epoch, last = self.store.cursor()
        latest = int(hello.get("latest_seq") or 0)
        if stored_epoch is not None and (epoch != stored_epoch or latest < last):
            log.warning("stream epoch reset %s -> %s (latest_seq %s < stored %s?)", stored_epoch, epoch, latest, last)
            self.store.reset_epoch(epoch)
        ev = hello.get("buffer_evicted_before_seq")
        if ev is not None and last and last + 1 < int(ev):
            self.store.log("gap", {"after_seq": last, "evicted_before_seq": ev})
            log.warning("eviction gap on hello: %s..%s lost", last + 1, int(ev) - 1)
        self.store.set_meta("company_id", hello.get("company_id"))
        self.store.set_meta("home_spaceport_id", hello.get("home_spaceport_id"))
        self.epoch = epoch

    async def run(self) -> None:
        attempt = 0
        while not self.stop.is_set():
            try:
                await self._connect_once()
                attempt = 0
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - reconnect on anything
                wait = RECONNECT_BACKOFF[min(attempt, len(RECONNECT_BACKOFF) - 1)]
                attempt += 1
                log.warning("stream disconnected (%s); reconnecting in %.1fs", exc, wait)
                self.store.log("disconnect", str(exc))
                try:
                    await asyncio.wait_for(self.stop.wait(), timeout=wait)
                except asyncio.TimeoutError:
                    pass

    async def _connect_once(self) -> None:
        ticket = await self.client.ws_ticket()
        _, last = self.store.cursor()
        url = f"{self.client.cfg.ws_url}/ws/company/stream?ticket={ticket}&after_seq={last}"
        async with websockets.connect(url, max_size=32 * 1024 * 1024, ping_interval=20) as ws:
            log.info("stream connected after_seq=%s", last)
            async for raw in ws:
                if self.stop.is_set():
                    return
                msg = json.loads(raw)
                kind = msg.get("kind")
                if kind == "hello":
                    self._handle_hello(msg)
                    continue
                if kind == "stream_lagged":
                    log.warning("stream_lagged skipped=%s; backfilling", msg.get("skipped"))
                    self.store.log("lagged", msg)
                    await self.backfill()
                    continue
                if "seq" not in msg:
                    self.store.log("control", msg)
                    continue
                epoch = self.epoch if self.epoch is not None else 0
                _, last = self.store.cursor()
                if msg["seq"] > last + 1 and last > 0:
                    # Missed packets between frames: recover from the HTTP ring.
                    await self.backfill()
                if self.store.ingest(epoch, [msg]):
                    await self._fire([msg])
