"""Repair loop: reads the recorder DB (free) and repairs any assembly below a health threshold.

Usage: python3 -u guard.py   (needs ingest.py running; logs one line per action batch)
"""
import json
import sqlite3
import time

from act import DB, post

THRESHOLD = 0.93
MIN_GAP_TICKS = 6


def latest():
    db = sqlite3.connect(DB)
    try:
        r = db.execute("select tick, data from packets where kind='telemetry_pulse' order by seq desc limit 1").fetchone()
    finally:
        db.close()
    return (r[0], json.loads(r[1])) if r else (None, None)


def main():
    last_sent = {}
    last_report = 0
    while True:
        try:
            tick, p = latest()
            if p:
                low = [a for a in p.get("assemblies", [])
                       if not a.get("in_transit") and a.get("node_id", "").startswith("earth_") is False
                       and a.get("health") is not None and a["health"] < THRESHOLD
                       and tick - last_sent.get(a["assembly_id"], -99) >= MIN_GAP_TICKS]
                if low:
                    acts = [{"kind": "repair_assembly", "assembly_id": a["assembly_id"]} for a in low]
                    code, body = post("/v1/company/actions", {"actions": acts, "idempotency_key": f"guard-repair-t{tick}"})
                    for a in low:
                        last_sent[a["assembly_id"]] = tick
                    print(f"tick {tick}: repair {[(a['label'], a['health']) for a in low]} -> {code}", flush=True)
                if tick - last_report >= 100:
                    last_report = tick
                    print(f"tick {tick}: cash {p['cash']:.0f} beam_rev {p.get('beamed_power_revenue_usd', 0):.0f} "
                          f"health {[(a.get('label'), a.get('health')) for a in p.get('assemblies', [])]}", flush=True)
        except Exception as e:  # keep the loop alive across transient DB/network errors
            print("guard error", repr(e), flush=True)
        time.sleep(5)


if __name__ == "__main__":
    main()
