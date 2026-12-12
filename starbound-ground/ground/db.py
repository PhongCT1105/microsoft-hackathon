"""SQLite store: the team's durable memory of the 16-tick ephemeral stream.

Everything the server forgets after 16 ticks (receipts, flights, scans, DMs,
events, telemetry) lands here keyed by (stream_epoch, seq).
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any, Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS packets (
    epoch       INTEGER NOT NULL,
    seq         INTEGER NOT NULL,
    tick        INTEGER,
    kind        TEXT NOT NULL,
    data        TEXT NOT NULL,
    received_at REAL NOT NULL,
    PRIMARY KEY (epoch, seq)
);
CREATE INDEX IF NOT EXISTS packets_kind_tick ON packets(kind, tick);

CREATE TABLE IF NOT EXISTS telemetry (
    tick              INTEGER PRIMARY KEY,
    cash              REAL,
    credit_debt       REAL,
    beamed_rev_usd    REAL,
    compute_rev_usd   REAL,
    in_transit_count  INTEGER,
    command_queue_len INTEGER,
    weather           TEXT,
    raw               TEXT
);
CREATE TABLE IF NOT EXISTS assemblies (
    assembly_id TEXT PRIMARY KEY,
    tick        INTEGER,
    node_id     TEXT,
    link_tier   TEXT,
    in_transit  INTEGER,
    data        TEXT
);
CREATE TABLE IF NOT EXISTS receipts (
    epoch      INTEGER NOT NULL,
    seq        INTEGER NOT NULL,
    tick       INTEGER,
    ok         INTEGER,
    summary    TEXT,
    created_id TEXT,
    command_id TEXT,
    action_id  INTEGER,
    data       TEXT,
    PRIMARY KEY (epoch, seq)
);
CREATE TABLE IF NOT EXISTS events (
    epoch    INTEGER NOT NULL,
    seq      INTEGER NOT NULL,
    tick     INTEGER,
    kind     TEXT,
    severity TEXT,
    category TEXT,
    message  TEXT,
    PRIMARY KEY (epoch, seq)
);
CREATE TABLE IF NOT EXISTS flights (
    id          TEXT PRIMARY KEY,
    tick        INTEGER,
    assembly_id TEXT,
    phase       TEXT,
    outcome     TEXT,
    diagnostic  TEXT,
    data        TEXT
);
CREATE TABLE IF NOT EXISTS stream_log (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    at     REAL,
    kind   TEXT,
    detail TEXT
);

-- Outbox: every batch is written here BEFORE it is sent (write-ahead), so a
-- crash mid-submit is resolved by re-sending with the same idempotency key.
CREATE TABLE IF NOT EXISTS outbox (
    key            TEXT PRIMARY KEY,
    created_at     REAL,
    created_tick   INTEGER,
    submitted_tick INTEGER,
    origin         TEXT,
    reason         TEXT,
    status         TEXT,      -- pending | queued | deduplicated | rejected | error
    response       TEXT,
    error          TEXT,
    attempts       INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS outbox_actions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    key         TEXT NOT NULL REFERENCES outbox(key),
    idx         INTEGER NOT NULL,
    kind        TEXT NOT NULL,
    action      TEXT NOT NULL,
    status      TEXT NOT NULL, -- pending | queued | ok | failed | deferred | rejected | deduplicated
    receipt_seq INTEGER,
    summary     TEXT
);
CREATE INDEX IF NOT EXISTS outbox_actions_status ON outbox_actions(status, id);
"""


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.conn = sqlite3.connect(str(path), isolation_level=None, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.close()

    # ---- meta / cursor -----------------------------------------------------
    def get_meta(self, key: str, default: str | None = None) -> str | None:
        row = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set_meta(self, key: str, value: Any) -> None:
        self.conn.execute(
            "INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, None if value is None else str(value)),
        )

    def cursor(self) -> tuple[int | None, int]:
        epoch = self.get_meta("stream_epoch")
        last = self.get_meta("last_seq", "0")
        return (int(epoch) if epoch is not None else None, int(last or 0))

    def log(self, kind: str, detail: Any) -> None:
        self.conn.execute(
            "INSERT INTO stream_log(at, kind, detail) VALUES(?,?,?)",
            (time.time(), kind, json.dumps(detail, default=str)),
        )

    def reset_epoch(self, new_epoch: int) -> None:
        old = self.get_meta("stream_epoch")
        self.log("epoch_reset", {"old": old, "new": new_epoch})
        self.set_meta("stream_epoch", new_epoch)
        self.set_meta("last_seq", 0)

    # ---- packet ingest -----------------------------------------------------
    def ingest(self, epoch: int, packets: Iterable[dict[str, Any]]) -> int:
        """Persist packets idempotently and advance the cursor atomically.

        Returns the number of NEW packets stored.
        """
        new = 0
        c = self.conn
        c.execute("BEGIN IMMEDIATE")
        try:
            _, last = self.cursor()
            for p in packets:
                seq = p.get("seq")
                if seq is None:
                    continue
                cur = c.execute(
                    "INSERT OR IGNORE INTO packets(epoch, seq, tick, kind, data, received_at) VALUES(?,?,?,?,?,?)",
                    (epoch, seq, p.get("tick"), p.get("kind", "?"), json.dumps(p.get("data", {})), time.time()),
                )
                if cur.rowcount:
                    new += 1
                    self._project(epoch, p)
                if seq > last:
                    last = seq
            self.set_meta("stream_epoch", epoch)
            self.set_meta("last_seq", last)
            c.execute("COMMIT")
        except BaseException:
            c.execute("ROLLBACK")
            raise
        return new

    def _project(self, epoch: int, p: dict[str, Any]) -> None:
        """Fan a packet out into typed tables. Called inside ingest()'s transaction."""
        kind, seq, tick, d = p.get("kind"), p["seq"], p.get("tick"), p.get("data") or {}
        c = self.conn
        if kind == "telemetry_pulse":
            c.execute(
                """INSERT OR REPLACE INTO telemetry(tick, cash, credit_debt, beamed_rev_usd, compute_rev_usd,
                   in_transit_count, command_queue_len, weather, raw) VALUES(?,?,?,?,?,?,?,?,?)""",
                (d.get("tick", tick), d.get("cash"), d.get("credit_debt"), d.get("beamed_power_revenue_usd"),
                 d.get("orbital_compute_revenue_usd"), d.get("in_transit_count"), d.get("command_queue_len"),
                 json.dumps(d.get("home_weather")), json.dumps(d)),
            )
            for a in d.get("assemblies") or []:
                c.execute(
                    """INSERT INTO assemblies(assembly_id, tick, node_id, link_tier, in_transit, data)
                       VALUES(?,?,?,?,?,?) ON CONFLICT(assembly_id) DO UPDATE SET
                       tick=excluded.tick, node_id=excluded.node_id, link_tier=excluded.link_tier,
                       in_transit=excluded.in_transit, data=excluded.data""",
                    (a.get("assembly_id"), d.get("tick", tick), a.get("node_id"), a.get("link_tier"),
                     int(bool(a.get("in_transit"))), json.dumps(a)),
                )
        elif kind == "action_receipt":
            action_id = self._match_receipt(seq, tick, d)
            c.execute(
                """INSERT OR IGNORE INTO receipts(epoch, seq, tick, ok, summary, created_id, command_id, action_id, data)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                (epoch, seq, d.get("tick", tick), int(bool(d.get("ok"))), d.get("summary"), d.get("created_id"),
                 d.get("command_id"), action_id, json.dumps(d)),
            )
        elif kind == "flight_playback":
            c.execute(
                "INSERT OR REPLACE INTO flights(id, tick, assembly_id, phase, outcome, diagnostic, data) VALUES(?,?,?,?,?,?,?)",
                (d.get("id") or f"seq-{seq}", d.get("tick", tick), d.get("assembly_id"), d.get("phase"),
                 d.get("outcome"), d.get("diagnostic"), json.dumps(d)),
            )
        elif kind in ("event", "dm_received", "command_queued", "assay_discovery", "recon_geoscan", "order_fill"):
            msg = d.get("message") or d.get("body") or json.dumps(d)[:500]
            c.execute(
                "INSERT OR IGNORE INTO events(epoch, seq, tick, kind, severity, category, message) VALUES(?,?,?,?,?,?,?)",
                (epoch, seq, tick, kind, d.get("severity"), d.get("category") or d.get("topic"), msg),
            )

    def _match_receipt(self, seq: int, tick: int | None, d: dict[str, Any]) -> int | None:
        """Best-effort FIFO match of a receipt to the oldest queued action.

        Receipts carry no idempotency key, so we rely on the server executing a
        batch's actions in order at the next tick boundary. This is only correct
        if EVERY action goes through our executor (no manual MCP/curl actions).
        """
        row = self.conn.execute(
            """SELECT a.id FROM outbox_actions a JOIN outbox o ON o.key = a.key
               WHERE a.status = 'queued' AND (o.submitted_tick IS NULL OR o.submitted_tick <= ?)
               ORDER BY a.id LIMIT 1""",
            (tick if tick is not None else 1 << 62,),
        ).fetchone()
        if not row:
            return None
        if d.get("command_id") and d.get("ok", True):
            status = "deferred"  # store-and-forward: will execute on the next pass
        else:
            status = "ok" if d.get("ok") else "failed"
        self.conn.execute(
            "UPDATE outbox_actions SET status=?, receipt_seq=?, summary=? WHERE id=?",
            (status, seq, d.get("summary"), row["id"]),
        )
        return row["id"]

    # ---- queries -----------------------------------------------------------
    def latest_telemetry(self) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT raw FROM telemetry ORDER BY tick DESC LIMIT 1").fetchone()
        return json.loads(row["raw"]) if row else None

    def latest_tick(self) -> int | None:
        row = self.conn.execute("SELECT MAX(tick) AS t FROM packets").fetchone()
        return row["t"]

    def recent(self, table: str, limit: int = 10) -> list[dict[str, Any]]:
        order = {"receipts": "seq", "events": "seq", "flights": "tick", "outbox": "created_at",
                 "stream_log": "id"}[table]
        rows = self.conn.execute(f"SELECT * FROM {table} ORDER BY {order} DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
