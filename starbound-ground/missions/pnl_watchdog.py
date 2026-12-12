"""Profit & loss watchdog (read-only, $0). Reads our recorder DB every tick.

Splits each window's cash change into beaming income, purchases that came
with receipts, and unexplained drain (metered fees, etc.), and flags any
purchase our own executor didn't make. Writes data/pnl.log.

    python -m missions.pnl_watchdog
"""

from __future__ import annotations

import os
import re
import sqlite3
import time
from pathlib import Path

DB = Path(os.getenv("GROUND_DB", str(Path(__file__).resolve().parent.parent / "data" / "ground.db")))
LOG = DB.parent / ("pnl.log" if DB.name == "ground.db" else f"pnl_{DB.stem}.log")
WINDOW = 25
COST = re.compile(r" for \$([\d,]+(?:\.\d+)?)")


def log(msg: str) -> None:
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    with LOG.open("a") as f:
        f.write(line + "\n")


def _compute(db, tick):
    import json as _j
    row = db.execute("SELECT raw FROM telemetry WHERE tick <= ? ORDER BY tick DESC LIMIT 1", (tick,)).fetchone()
    return (_j.loads(row["raw"]).get("orbital_compute_revenue_usd") or 0.0) if row else 0.0


def main() -> None:
    db = sqlite3.connect(str(DB))
    db.row_factory = sqlite3.Row
    seen_seq = db.execute("SELECT COALESCE(MAX(seq),0) FROM receipts").fetchone()[0]
    last_report = db.execute("SELECT MAX(tick) FROM telemetry").fetchone()[0] or 0
    while True:
        # unapproved purchases: receipts with a $ cost that our outbox didn't originate
        for r in db.execute("SELECT seq, tick, summary, action_id FROM receipts WHERE seq > ? ORDER BY seq", (seen_seq,)):
            seen_seq = r["seq"]
            m = COST.search(r["summary"] or "")
            if m and not r["action_id"]:
                log(f"ALERT tick {r['tick']}: spend NOT from our executor ${m.group(1)} — {r['summary'][:110]}")
        tip = db.execute("SELECT MAX(tick) FROM telemetry").fetchone()[0] or 0
        if tip - last_report >= WINDOW:
            a = db.execute("SELECT cash, beamed_rev_usd FROM telemetry WHERE tick <= ? ORDER BY tick DESC LIMIT 1", (last_report,)).fetchone()
            b = db.execute("SELECT cash, beamed_rev_usd FROM telemetry WHERE tick = ?", (tip,)).fetchone()
            if a and b:
                income = (b["beamed_rev_usd"] or 0) - (a["beamed_rev_usd"] or 0) + _compute(db, tip) - _compute(db, last_report)
                spend = sum(float(COST.search(s).group(1).replace(",", "")) for (s,) in db.execute(
                    "SELECT summary FROM receipts WHERE tick > ? AND tick <= ? AND summary LIKE '% for $%'", (last_report, tip))
                    if COST.search(s))
                net = b["cash"] - a["cash"]
                drain = income - spend - net
                n = tip - last_report
                log(f"ticks {last_report}-{tip}: net {net:+,.0f} (${net / n:+,.0f}/tick) | income +{income:,.0f} "
                    f"(${income / n:,.0f}/tick) | purchases -{spend:,.0f} | other drain -{drain:,.0f} (${drain / n:,.0f}/tick) "
                    f"| cash ${b['cash']:,.0f} | {'PROFIT' if net >= 0 else 'LOSS'}")
            last_report = tip
        time.sleep(2.5)


if __name__ == "__main__":
    main()
