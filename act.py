"""Send actions with a deterministic idempotency key, then show receipts from the recorder DB.

Usage: python3 act.py <idempotency-key> '<json array of actions>'
       python3 act.py --tail [n]      # last n non-pulse packets + latest pulse
"""
import gzip
import json
import os
import sqlite3
import sys
import time
import urllib.request

BASE = "https://space-race.durableintel.com"
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "state", "stream.db")


def token():
    t = os.environ.get("SPACERACE_API_TOKEN")
    if t:
        return t
    for line in open(os.path.join(HERE, ".env")):
        if line.startswith("SPACERACE_API_TOKEN="):
            return line.split("=", 1)[1].strip()
    raise SystemExit("no token")


def post(path, body):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(), method="POST", headers={
        "Authorization": "Bearer " + token(), "Content-Type": "application/json",
        "Accept-Encoding": "gzip", "X-Spacerace-Source": "daemon"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read()
            if r.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            return r.status, json.loads(raw)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:800]


def tail(n=12, since_seq=0):
    db = sqlite3.connect(DB)
    rows = db.execute("select seq, tick, kind, data from packets where kind!='telemetry_pulse' and seq>? order by seq desc limit ?", (since_seq, n)).fetchall()
    for seq, tick, kind, data in reversed(rows):
        d = json.loads(data)
        print(f"[{tick}] {kind} ok={d.get('ok')} {d.get('summary') or d.get('message') or d.get('diagnostic') or ''} id={d.get('created_id', '')}"[:700])
    p = db.execute("select tick, data from packets where kind='telemetry_pulse' order by seq desc limit 1").fetchone()
    if p:
        d = json.loads(p[1])
        print(f"PULSE tick={p[0]} cash={d['cash']:.0f} beam_rev={d.get('beamed_power_revenue_usd')} wx={d['home_weather']['clearance']} shear={d['home_weather']['wind_shear_ms']:.1f} transit={d['in_transit_count']}")
        for a in d.get("assemblies", []):
            print("   ", json.dumps(a)[:400])


def last_seq():
    db = sqlite3.connect(DB)
    r = db.execute("select max(seq) from packets").fetchone()
    return r[0] or 0


if __name__ == "__main__":
    if sys.argv[1] == "--tail":
        tail(int(sys.argv[2]) if len(sys.argv) > 2 else 12)
    else:
        key, actions = sys.argv[1], json.loads(sys.argv[2])
        s0 = last_seq()
        print(post("/v1/company/actions", {"actions": actions, "idempotency_key": key}))
        time.sleep(float(sys.argv[3]) if len(sys.argv) > 3 else 9)
        tail(20, s0)
