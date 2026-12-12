"""Execution Controller: the ONLY code path that mutates simulator state.

Write-ahead outbox + deterministic idempotency keys:
  1. record the batch in `outbox` (status=pending) BEFORE sending
  2. POST with the idempotency key (safe to retry per /docs/protocol)
  3. mark queued / deduplicated / rejected from the HTTP response
  4. receipts arriving on the stream are matched back in db._match_receipt
On restart, `resend_pending()` re-sends anything still `pending` with the SAME
key, so the server deduplicates instead of double-executing.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from typing import Any, Callable

from .client import ApiError, SpaceRaceClient
from .db import Store
from .guard import no_spend_verifier

log = logging.getLogger("executor")

MAX_BATCH = 64

# A verifier is any callable that returns a list of reason codes; empty = approved.
Verifier = Callable[[list[dict[str, Any]], Store], list[str]]


def make_key(tick: int | None, origin: str, actions: list[dict[str, Any]]) -> str:
    """Deterministic key: same intent at the same tick -> same key."""
    digest = hashlib.sha256(json.dumps(actions, sort_keys=True).encode()).hexdigest()[:12]
    return f"t{tick if tick is not None else 'x'}-{origin}-{digest}"


class Rejected(Exception):
    def __init__(self, reasons: list[str]):
        super().__init__("; ".join(reasons))
        self.reasons = reasons


class Executor:
    def __init__(self, client: SpaceRaceClient, store: Store, verifiers: list[Verifier] | None = None):
        self.client = client
        self.store = store
        # The no-spend guard always runs first and cannot be dropped by callers.
        self.verifiers = [no_spend_verifier] + list(verifiers or [])

    async def submit(
        self,
        actions: list[dict[str, Any]],
        *,
        origin: str = "manual",
        reason: str = "",
        key: str | None = None,
    ) -> dict[str, Any]:
        if not actions:
            raise ValueError("empty batch")
        if len(actions) > MAX_BATCH:
            raise ValueError(f"batch of {len(actions)} exceeds {MAX_BATCH}")
        for a in actions:
            if "kind" not in a:
                raise ValueError(f"action missing kind: {a}")

        reasons: list[str] = []
        for v in self.verifiers:
            if v is no_spend_verifier:
                reasons.extend(v(actions, self.store, origin))
            else:
                reasons.extend(v(actions, self.store))
        if reasons:
            self.store.log("verifier_reject", {"origin": origin, "reasons": reasons, "actions": actions})
            raise Rejected(reasons)

        tick = self.store.latest_tick()
        key = key or make_key(tick, origin, actions)
        c = self.store.conn
        existing = c.execute("SELECT status FROM outbox WHERE key=?", (key,)).fetchone()
        if existing is None:
            c.execute("BEGIN IMMEDIATE")
            c.execute(
                "INSERT INTO outbox(key, created_at, created_tick, origin, reason, status) VALUES(?,?,?,?,?, 'pending')",
                (key, time.time(), tick, origin, reason),
            )
            for i, a in enumerate(actions):
                c.execute(
                    "INSERT INTO outbox_actions(key, idx, kind, action, status) VALUES(?,?,?,?, 'pending')",
                    (key, i, a["kind"], json.dumps(a)),
                )
            c.execute("COMMIT")
        elif existing["status"] != "pending":
            log.info("batch %s already %s; not resending", key, existing["status"])
            return {"key": key, "status": existing["status"]}
        return await self._send(key, actions)

    async def _send(self, key: str, actions: list[dict[str, Any]]) -> dict[str, Any]:
        c = self.store.conn
        c.execute("UPDATE outbox SET attempts = attempts + 1 WHERE key=?", (key,))
        try:
            resp = await self.client.submit_actions(actions, idempotency_key=key)
        except ApiError as exc:
            status = "rejected" if exc.status == 400 else "error"
            c.execute("UPDATE outbox SET status=?, error=? WHERE key=?", (status, json.dumps(exc.body), key))
            if status == "rejected":
                c.execute("UPDATE outbox_actions SET status='rejected', summary=? WHERE key=?",
                          (json.dumps(exc.body)[:500], key))
            log.error("batch %s %s: %s", key, status, exc.body)
            return {"key": key, "status": status, "error": exc.body}
        except Exception as exc:  # transport failure after retries: leave pending for resend
            c.execute("UPDATE outbox SET error=? WHERE key=?", (str(exc), key))
            log.error("batch %s transport failure, left pending: %s", key, exc)
            return {"key": key, "status": "pending", "error": str(exc)}

        tick = self.store.latest_tick()
        if resp.get("deduplicated"):
            status = "deduplicated"
            action_status = "deduplicated"
        else:
            status = "queued"
            action_status = "queued"
        c.execute("UPDATE outbox SET status=?, response=?, submitted_tick=? WHERE key=?",
                  (status, json.dumps(resp), tick, key))
        c.execute("UPDATE outbox_actions SET status=? WHERE key=? AND status='pending'", (action_status, key))
        log.info("batch %s %s (%d actions)", key, status, len(actions))
        return {"key": key, "status": status, "response": resp}

    async def resend_pending(self) -> list[dict[str, Any]]:
        """Crash recovery: re-send pending batches with their original keys."""
        out = []
        rows = self.store.conn.execute("SELECT key FROM outbox WHERE status='pending' ORDER BY created_at").fetchall()
        for r in rows:
            acts = [json.loads(x["action"]) for x in self.store.conn.execute(
                "SELECT action FROM outbox_actions WHERE key=? ORDER BY idx", (r["key"],))]
            out.append(await self._send(r["key"], acts))
        return out
