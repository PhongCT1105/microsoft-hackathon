"""Stream recorder: polls the free HTTP stream cursor and persists every packet.

Usage: SPACERACE_API_TOKEN=sr-... python3 ingest.py
Writes state/stream.db (table packets keyed by epoch+seq) and prints non-pulse packets.
"""
import gzip
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request

BASE = "https://space-race.durableintel.com"
TOKEN = os.environ["SPACERACE_API_TOKEN"]
DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "state", "stream.db")


def get(path):
    req = urllib.request.Request(BASE + path, headers={
        "Authorization": "Bearer " + TOKEN,
        "Accept-Encoding": "gzip",
        "X-Spacerace-Source": "daemon",
    })
    with urllib.request.urlopen(req, timeout=15) as r:
        raw = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        return json.loads(raw)


def main():
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    db = sqlite3.connect(DB)
    db.execute("create table if not exists packets(epoch int, seq int, tick int, kind text, data text, primary key(epoch, seq))")
    db.execute("create table if not exists cursor(id int primary key, epoch int, seq int)")
    row = db.execute("select epoch, seq from cursor where id=1").fetchone()
    epoch, seq = row if row else (None, 0)
    backoff = 0.5
    while True:
        try:
            more = True
            while more:
                r = get(f"/v1/company/stream?after_seq={seq}&limit=1000")
                r.setdefault("stream_epoch", epoch if epoch is not None else 0)
                if "packets" not in r or "latest_seq" not in r:
                    print("unexpected response", json.dumps(r)[:300], file=sys.stderr, flush=True)
                    time.sleep(2)
                    break
                if epoch is not None and (r["stream_epoch"] != epoch or r["latest_seq"] < seq):
                    print(f"EPOCH RESET {epoch}->{r['stream_epoch']}", flush=True)
                    seq = 0
                    epoch = r["stream_epoch"]
                    continue
                epoch = r["stream_epoch"]
                if r.get("min_available_seq") and seq and r["min_available_seq"] > seq + 1:
                    print(f"GAP: lost seq {seq + 1}..{r['min_available_seq'] - 1}", flush=True)
                for p in r["packets"]:
                    db.execute("insert or ignore into packets values(?,?,?,?,?)",
                               (epoch, p["seq"], p["tick"], p["kind"], json.dumps(p["data"])))
                    seq = max(seq, p["seq"])
                    if p["kind"] != "telemetry_pulse":
                        print(json.dumps(p)[:600], flush=True)
                db.execute("insert or replace into cursor values(1,?,?)", (epoch, seq))
                db.commit()
                more = r.get("has_more", False)
            backoff = 0.5
            time.sleep(4)
        except Exception as e:  # never die: the repair loop depends on this feed
            print("net error", e, file=sys.stderr, flush=True)
            time.sleep(backoff)
            backoff = min(backoff * 2, 5)


if __name__ == "__main__":
    main()
