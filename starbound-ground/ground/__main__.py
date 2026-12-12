"""Ground Segment CLI.

    python -m ground health | event | leaderboard | catalog
    python -m ground whoami
    python -m ground ingest            # run the stream ingestor forever
    python -m ground backfill          # one-shot HTTP cursor drain
    python -m ground status            # what our DB knows
    python -m ground submit FILE.json  # send a batch (list of actions) via the executor
    python -m ground smoke             # harmless $0 action end-to-end check
    python -m ground resend            # re-send pending outbox batches (crash recovery)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

from .client import SpaceRaceClient
from .config import ROOT, load_config
from .db import Store
from .executor import Executor, Rejected
from .ingestor import Ingestor


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, default=str))


def _need_token(cfg) -> None:
    if not cfg.token:
        sys.exit("SPACERACE_API_TOKEN is not set. Put SPACERACE_API_TOKEN=sr-... in .env")


async def main(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(prog="ground")
    ap.add_argument("cmd")
    ap.add_argument("arg", nargs="?")
    ap.add_argument("--reason", default="")
    ap.add_argument("-v", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.v else logging.INFO,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    cfg = load_config()

    async with SpaceRaceClient(cfg) as client:
        if args.cmd == "health":
            return _print(await client.health())
        if args.cmd == "event":
            return _print(await client.event())
        if args.cmd == "leaderboard":
            board = await client.leaderboard()
            for row in board.get("leaderboard", [])[:20]:
                s = row["score"]
                print(f"{row['rank']:>3} {s.get('name', '?'):<28} NEV ${s.get('net_economic_value', 0):>14,.0f}"
                      f"  orbit={s.get('earth_orbit_achieved')}  rud={s.get('rud_count')}")
            return
        if args.cmd == "catalog":
            cat = await client.catalog()
            out = ROOT / "data" / "catalog.json"
            out.parent.mkdir(exist_ok=True)
            out.write_text(json.dumps(cat, indent=1))
            print(f"saved {out} ({len(cat.get('earth_spaceports', []))} spaceports, keys={list(cat)[:12]})")
            return

        _need_token(cfg)
        store = Store(cfg.db_path)
        if args.cmd == "whoami":
            who = await client.whoami()
            store.set_meta("company_id", who.get("company_id"))
            store.set_meta("home_spaceport_id", who.get("home_spaceport_id"))
            return _print(who)
        if args.cmd == "backfill":
            n = await Ingestor(client, store).backfill()
            print(f"stored {n} new packets; cursor={store.cursor()}")
            return
        if args.cmd == "ingest":
            ing = Ingestor(client, store)
            await ing.backfill()
            await ing.run()
            return
        if args.cmd == "status":
            _print({
                "cursor(epoch,last_seq)": store.cursor(),
                "company_id": store.get_meta("company_id"),
                "home_spaceport_id": store.get_meta("home_spaceport_id"),
                "latest_tick": store.latest_tick(),
                "latest_telemetry": store.latest_telemetry(),
                "recent_receipts": store.recent("receipts", 5),
                "recent_events": store.recent("events", 5),
                "recent_outbox": store.recent("outbox", 5),
                "stream_log": store.recent("stream_log", 5),
            })
            return
        ex = Executor(client, store)
        if args.cmd == "submit":
            actions = json.loads(Path(args.arg).read_text())
            if isinstance(actions, dict):
                actions = actions.get("actions", [actions])
            try:
                return _print(await ex.submit(actions, origin="cli", reason=args.reason))
            except Rejected as r:
                sys.exit(f"verifier rejected: {r.reasons}")
        if args.cmd == "smoke":
            # $0, no side effects beyond our own transfer-trust list (empty).
            res = await ex.submit([{"kind": "set_trusted_peers", "trusted_companies": []}],
                                  origin="smoke", reason="adapter smoke test")
            _print(res)
            print("waiting ~2 ticks for the receipt...")
            ing = Ingestor(client, store)
            for _ in range(8):
                await asyncio.sleep(2.5)
                await ing.backfill()
                row = store.conn.execute(
                    "SELECT status, summary FROM outbox_actions WHERE key=?", (res["key"],)).fetchone()
                if row and row["status"] not in ("queued", "pending"):
                    print(f"receipt: {row['status']} — {row['summary']}")
                    return
            print("no receipt matched yet; check `python -m ground status`")
            return
        if args.cmd == "resend":
            return _print(await ex.resend_pending())
        sys.exit(f"unknown command {args.cmd}")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
