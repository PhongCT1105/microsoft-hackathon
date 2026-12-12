"""Compute compounder (user-approved: anything that makes money while cash stays >= $1M).

Loop: whenever cash >= FLOOR + BATCH_EST, fly one batch:
  Starter Lifter + 1 packed Compute-2 (2 compute clusters, 13.2 t) + propellant
  -> leo_freeflyer (az 115, server plane change; starter-3 flew 13.5 t this way)
  -> deploy, bind compute_v1 controller, scrap the Starter for repair parts.
The fixer repair bot and ~52 t of structural parts already sit at leo_freeflyer.

Safety:
  * cash is re-read before every purchase; a batch starts only if
    cash - BATCH_EST >= FLOOR, so the floor holds even at full batch cost
  * stops if compute price < MIN_PRICE, if the fixer is gone, or if the first
    batch shows no compute revenue within 15 ticks of deployment
  * fixed idempotency keys per batch: re-running resumes, never re-buys

    python -m missions.compute_compounder --dry-run
    python -m missions.compute_compounder
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import sys

ORIGIN = "compute-compounder"
os.environ["GROUND_APPROVED_ORIGIN"] = ORIGIN

from ground.client import SpaceRaceClient  # noqa: E402
from ground.config import ROOT, load_config  # noqa: E402
from ground.db import Store  # noqa: E402
from ground.executor import Executor  # noqa: E402
from ground.ingestor import Ingestor  # noqa: E402

FLOOR = 1_000_000.0
BATCH_EST = 575_000.0     # 183k starter + 256k Compute-2 + ~115k fuel + margin
MIN_PRICE = 300.0         # $/PFLOP-tick
MAX_BATCHES = 8
PAD = "earth_vandenberg"
STARTER_BP = "bp_starter_lifter_mk1"
COMPUTE_BP = "bp-37283"   # Compute-2
ASCENT_GNC = "gnc-37333"  # ascent_mk1_v1: flew starter-2 and starter-3 to leo_freeflyer
DEST = "leo_freeflyer"
AZIMUTH = 115.0
FIXER = "asm-37810"
log = logging.getLogger("cc")


def rows_for(store: Store, key: str) -> list[dict]:
    return [dict(r) for r in store.conn.execute(
        """SELECT a.idx, a.kind, a.status, a.summary, r.created_id FROM outbox_actions a
           LEFT JOIN receipts r ON r.action_id = a.id WHERE a.key=? ORDER BY a.idx""", (key,))]


def finished(rows: list[dict]) -> bool:
    return bool(rows) and all(r["status"] not in ("queued", "pending") for r in rows)


async def batch(ex, ing, store, key, actions, reason, ticks=16) -> list[dict]:
    rows = rows_for(store, key)
    if finished(rows):
        return rows
    if not rows:
        res = await ex.submit(actions, origin=ORIGIN, reason=reason, key=key)
        log.info("%s -> %s", key, res["status"])
    for _ in range(ticks * 2):
        await asyncio.sleep(1.25)
        await ing.backfill()
        rows = rows_for(store, key)
        if finished(rows):
            break
    for r in rows:
        log.info("  %-22s %-8s %s", r["kind"], r["status"], (r["summary"] or "")[:140])
    return rows


def need_ok(rows, what):
    if not rows or any(r["status"] != "ok" for r in rows):
        log.error("%s failed: %s", what, rows)
        sys.exit(f"STOP at {what}")


async def market_ok(client) -> tuple[bool, str]:
    mac = await client.macro_market()
    price = mac["sectors"]["orbital_compute"]["clearing_price_usd"]
    if price < MIN_PRICE:
        return False, f"compute price ${price:.0f} < ${MIN_PRICE:.0f}"
    return True, f"compute ${price:.0f}"


async def ensure_program(ex, ing, store) -> str:
    key = f"{ORIGIN}-upload-compute-v1"
    src = (ROOT / "flight" / "compute_v1.py").read_text()
    rows = await batch(ex, ing, store, key, [{"kind": "upload_site_autonomy", "name": "compute_v1", "source": src}],
                       "upload compute controller")
    need_ok(rows, "upload controller")
    return re.search(r"(edge-\d+)", rows[0]["summary"]).group(1)


async def fly_batch(n: int, client, ex, ing, store, edge: str) -> None:
    p = f"{ORIGIN}-b{n}"
    who = await client.whoami()
    if not rows_for(store, f"{p}-buy"):
        if who["cash_usd"] - BATCH_EST < FLOOR:
            sys.exit(f"floor check failed at buy: cash ${who['cash_usd']:,.0f}")
    rows = await batch(ex, ing, store, f"{p}-buy", [
        {"kind": "build_assembly", "blueprint_id": STARTER_BP, "node_id": PAD, "label": f"cc-starter-{n}"},
        {"kind": "build_assembly", "blueprint_id": COMPUTE_BP, "node_id": PAD, "packed": True, "label": f"cc-kit-{n}"},
        {"kind": "spot_trade", "node_id": "earth", "commodity": "lox", "delta_tonnes": 414.5},
        {"kind": "spot_trade", "node_id": "earth", "commodity": "lch4", "delta_tonnes": 90.5},
        {"kind": "spot_trade", "node_id": "earth", "commodity": "lh2", "delta_tonnes": 16.0},
    ], f"batch {n}: starter + Compute-2 + fuel")
    need_ok(rows, f"b{n} buy")
    starter, kit = rows[0]["created_id"], rows[1]["created_id"]
    need_ok(await batch(ex, ing, store, f"{p}-prep", [
        {"kind": "refuel_assembly", "assembly_id": starter, "lox_tonnes": 414.07, "lch4_tonnes": 90.2, "lh2_tonnes": 15.73},
        {"kind": "bind_flight_software", "assembly_id": starter, "phase": "ascent", "program_id": ASCENT_GNC},
    ], f"batch {n}: fuel + bind ascent"), f"b{n} prep")
    while not rows_for(store, f"{p}-launch"):
        wx = (await client.whoami())["home_spaceport"]["weather"]
        if wx["clearance"] == "clear":
            break
        log.info("weather %s; holding", wx["clearance"])
        await asyncio.sleep(5)
    need_ok(await batch(ex, ing, store, f"{p}-launch", [
        {"kind": "launch_transit", "assembly_id": starter, "destination_node": DEST,
         "launch_azimuth_deg": AZIMUTH, "kits": [kit]}], f"batch {n}: launch", ticks=20), f"b{n} launch")
    for _ in range(120):
        await ing.backfill()
        a = store.conn.execute("SELECT node_id, in_transit FROM assemblies WHERE assembly_id=?", (starter,)).fetchone()
        if a and a["node_id"] == DEST and not a["in_transit"]:
            break
        await asyncio.sleep(2.5)
    else:
        sys.exit(f"b{n}: starter did not arrive")
    label = f"cmp-{n}"
    need_ok(await batch(ex, ing, store, f"{p}-deploy", [
        {"kind": "deploy_kit", "kit_id": kit, "label": label},
        {"kind": "bind_site_autonomy", "assembly_id": label, "program_id": edge},
    ], f"batch {n}: deploy + bind"), f"b{n} deploy")
    await batch(ex, ing, store, f"{p}-scrap", [{"kind": "scrap_assembly", "assembly_id": starter}],
                f"batch {n}: scrap starter for parts")
    log.info("batch %d deployed as %s", n, label)


def compute_rev(store: Store) -> float:
    row = store.conn.execute("SELECT raw FROM telemetry ORDER BY tick DESC LIMIT 1").fetchone()
    return json.loads(row["raw"]).get("orbital_compute_revenue_usd", 0.0) if row else 0.0


async def main(dry_run: bool) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    cfg = load_config()
    store = Store(cfg.db_path)
    async with SpaceRaceClient(cfg) as client:
        ex = Executor(client, store)
        ing = Ingestor(client, store)
        if dry_run:
            who = await client.whoami()
            ok, why = await market_ok(client)
            fixer = store.conn.execute("SELECT data FROM assemblies WHERE assembly_id=?", (FIXER,)).fetchone()
            print(f"cash ${who['cash_usd']:,.0f}; batch fires at ${FLOOR + BATCH_EST:,.0f}; market ok={ok} ({why}); "
                  f"fixer {json.loads(fixer['data']).get('health') if fixer else 'MISSING'}")
            return
        edge = await ensure_program(ex, ing, store)
        n = 1
        while n <= MAX_BATCHES:
            if rows_for(store, f"{ORIGIN}-b{n}-scrap") and finished(rows_for(store, f"{ORIGIN}-b{n}-scrap")):
                n += 1
                continue
            started = bool(rows_for(store, f"{ORIGIN}-b{n}-buy"))
            while not started:
                who = await client.whoami()
                ok, why = await market_ok(client)
                fixer = store.conn.execute("SELECT data FROM assemblies WHERE assembly_id=?", (FIXER,)).fetchone()
                fixer_ok = bool(fixer) and json.loads(fixer["data"]).get("health", 0) > 0.5
                log.info(f"b{n}: cash ${who['cash_usd']:,.0f} (need ${FLOOR + BATCH_EST:,.0f}) {why} fixer_ok={fixer_ok}")
                if not ok or not fixer_ok:
                    await asyncio.sleep(30)
                    continue
                if who["cash_usd"] - BATCH_EST >= FLOOR:
                    break
                await asyncio.sleep(15)
            rev0 = compute_rev(store)
            await fly_batch(n, client, ex, ing, store, edge)
            if n == 1:
                for _ in range(15):
                    await asyncio.sleep(2.5)
                    await ing.backfill()
                if compute_rev(store) <= rev0:
                    sys.exit("STOP: first compute batch shows no revenue after 15 ticks")
                log.info(f"compute revenue confirmed: +${compute_rev(store) - rev0:,.0f} since batch 1 deploy")
            n += 1
        log.info("reached MAX_BATCHES; stopping for review")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    asyncio.run(main(ap.parse_args().dry_run))
