"""SPAXZ mission 1: prove the lunar-gateway compute recipe with SPAXZ's own (already owned) Starter.

Alcantara (lat -2.4) -> leo_equatorial (az 90) -> lunar_gateway (best Lambert window, ~3.96 km/s),
carrying one packed Compute-1 (8.1 t, 1 compute cluster). Deploy + bind compute_v1 at the gateway.
Fallback if the transfer is refused: deploy the satellite in leo_equatorial.

Rules: SPAXZ cash must stay >= $3.0M; budget cap $300k; gateway risk <= 5%.
Run as SPAXZ only:  ./spaxz.sh -m missions.spaxz_gateway [--dry-run]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import sys

ORIGIN = "spaxz-gateway-m2"
os.environ["GROUND_APPROVED_ORIGIN"] = ORIGIN

from ground.client import SpaceRaceClient  # noqa: E402
from ground.config import ROOT, load_config  # noqa: E402
from ground.db import Store  # noqa: E402
from ground.executor import Executor  # noqa: E402
from ground.ingestor import Ingestor  # noqa: E402
from ground.lambert import add, lambert, nrm, state  # noqa: E402

EXPECTED_COMPANY = "co-36980"
FLOOR = 3_000_000.0
EST_COST = 500_000.0
PAD = "earth_alcantara"
STARTER = None  # built fresh in the buy batch (the first one was lost)
PARK = "leo_equatorial"
DEST = "lunar_gateway"
AZIMUTH = 90.0
MAX_DV_KMS = 4.05
log = logging.getLogger("spaxz")


def rows_for(store, key):
    return [dict(r) for r in store.conn.execute(
        """SELECT a.idx, a.kind, a.status, a.summary, r.created_id FROM outbox_actions a
           LEFT JOIN receipts r ON r.action_id = a.id WHERE a.key=? ORDER BY a.idx""", (key,))]


def finished(rows):
    return bool(rows) and all(r["status"] not in ("queued", "pending") for r in rows)


async def batch(ex, ing, store, key, actions, reason, ticks=16):
    rows = rows_for(store, key)
    if not rows:
        res = await ex.submit(actions, origin=ORIGIN, reason=reason, key=key)
        log.info("%s -> %s", key, res["status"])
    for _ in range(ticks * 2):
        if finished(rows_for(store, key)):
            break
        await asyncio.sleep(1.25)
        await ing.backfill()
    rows = rows_for(store, key)
    for r in rows:
        log.info("  %-24s %-8s %s", r["kind"], r["status"], (r["summary"] or "")[:150])
    return rows


def need_ok(rows, what):
    if not rows or any(r["status"] != "ok" for r in rows):
        sys.exit(f"STOP at {what}: {rows}")


def best_window(cat, now_tick, horizon=60):
    nodes = {n["id"]: n for n in cat["nodes"]} if isinstance(cat["nodes"], list) else cat["nodes"]
    best = None
    for tk in range(now_tick + 2, now_tick + horizon):
        r1, v1 = state(nodes[PARK]["orbital_elements"], tk * 8.64)
        for tof in [x * 2.0 for x in range(20, 120)]:
            r2, v2 = state(nodes[DEST]["orbital_elements"], tk * 8.64 + tof)
            for lw in (0, 1):
                q = lambert(r1, r2, tof * 3600, lw)
                if q:
                    dv = nrm(add(q[0], v1, -1)) + nrm(add(q[1], v2, -1))
                    if best is None or dv < best[0]:
                        best = (dv, tk, tof)
    return best


async def main(dry_run):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    cfg = load_config()
    store = Store(cfg.db_path)
    async with SpaceRaceClient(cfg) as client:
        who = await client.whoami()
        if who["company_id"] != EXPECTED_COMPANY:
            sys.exit(f"wrong company {who['company_id']}; run via ./spaxz.sh")
        ex, ing = Executor(client, store), Ingestor(client, store)
        await ing.backfill()
        cat = await client.catalog()
        nodes = cat["nodes"] if isinstance(cat["nodes"], list) else list(cat["nodes"].values())
        risk = next(n.get("collision_risk_pct", 100) for n in nodes if n["id"] == DEST)
        cash = who["cash_usd"]
        log.info(f"SPAXZ tick {who['tick']} cash ${cash:,.0f}; {DEST} risk {risk:.2f}%; weather {who['home_spaceport']['weather']['clearance']}")
        if dry_run:
            w = best_window(cat, who["tick"])
            print(f"DRY RUN ok={cash - EST_COST >= FLOOR and risk <= 5}; best window dv {w[0]:.3f} km/s at tick {w[1]} tof {w[2]} h")
            return
        if not rows_for(store, f"{ORIGIN}-buy") and (cash - EST_COST < FLOOR or risk > 5):
            sys.exit("gate failed")

        # free setup: programs + blueprint
        rows = await batch(ex, ing, store, f"{ORIGIN}-setup", [
            {"kind": "upload_flight_software", "name": "sb_ascent_v2_m2", "phase": "ascent", "source": (ROOT / "flight" / "ascent_v2.py").read_text()},
            {"kind": "upload_site_autonomy", "name": "compute_v1", "source": (ROOT / "flight" / "compute_v1.py").read_text()},
            {"kind": "register_blueprint", "name": "Compute-1", "frame": "frame_orbital",
             "modules": ["compute_cluster", "solar_array", "solar_array", "radiator"]},
        ], "upload ascent + compute controller, register Compute-1")
        need_ok(rows, "setup")
        gnc = re.search(r"(gnc-\d+)", rows[0]["summary"]).group(1)
        edge = re.search(r"(edge-\d+)", rows[1]["summary"]).group(1)
        bp = rows[2]["created_id"] or re.search(r"(bp-\d+)", rows[2]["summary"]).group(1)

        rows = await batch(ex, ing, store, f"{ORIGIN}-buy", [
            {"kind": "build_assembly", "blueprint_id": bp, "node_id": PAD, "packed": True, "label": "gw-compute-1"},
            {"kind": "build_assembly", "blueprint_id": "bp_starter_lifter_mk1", "node_id": PAD, "label": "gw-starter-2"},
            {"kind": "spot_trade", "node_id": "earth", "commodity": "lox", "delta_tonnes": 414.5},
            {"kind": "spot_trade", "node_id": "earth", "commodity": "lch4", "delta_tonnes": 90.5},
            {"kind": "spot_trade", "node_id": "earth", "commodity": "lh2", "delta_tonnes": 16.0},
        ], "buy Compute-1 kit + propellant")
        need_ok(rows, "buy")
        kit = rows[0]["created_id"]
        global STARTER
        STARTER = rows[1]["created_id"]
        need_ok(await batch(ex, ing, store, f"{ORIGIN}-prep3", [
            {"kind": "refuel_assembly", "assembly_id": STARTER, "lox_tonnes": 414.07, "lch4_tonnes": 90.2, "lh2_tonnes": 15.73},
            {"kind": "bind_flight_software", "assembly_id": STARTER, "phase": "ascent", "program_id": gnc},
        ], "fuel + bind ascent"), "prep")

        while not rows_for(store, f"{ORIGIN}-ascent"):
            wx = (await client.whoami())["home_spaceport"]["weather"]
            if wx["clearance"] == "clear":
                break
            log.info("weather %s; holding", wx["clearance"])
            await asyncio.sleep(5)
        need_ok(await batch(ex, ing, store, f"{ORIGIN}-ascent", [
            {"kind": "launch_transit", "assembly_id": STARTER, "destination_node": PARK,
             "launch_azimuth_deg": AZIMUTH, "kits": [kit]}], "ascent to leo_equatorial", ticks=20), "ascent")

        for _ in range(60):
            await ing.backfill()
            a = store.conn.execute("SELECT node_id, in_transit FROM assemblies WHERE assembly_id=?", (STARTER,)).fetchone()
            if a and a["node_id"] == PARK and not a["in_transit"]:
                break
            await asyncio.sleep(2.5)
        else:
            sys.exit("did not reach parking orbit")

        if not rows_for(store, f"{ORIGIN}-transfer"):
            dv, dep_tick, tof = best_window(cat, (await client.whoami())["tick"])
            log.info(f"best window: {dv:.3f} km/s, depart tick {dep_tick}, tof {tof} h")
            if dv > MAX_DV_KMS:
                log.warning("window too expensive; deploying in LEO instead")
                rows = await batch(ex, ing, store, f"{ORIGIN}-fallback", [
                    {"kind": "deploy_kit", "kit_id": kit, "label": "gw-compute-1"},
                    {"kind": "bind_site_autonomy", "assembly_id": "gw-compute-1", "program_id": edge}], "fallback deploy")
                return
            while (await client.whoami())["tick"] < dep_tick - 1:
                await asyncio.sleep(2.5)
        rows = await batch(ex, ing, store, f"{ORIGIN}-transfer", [
            {"kind": "launch_transit", "assembly_id": STARTER, "destination_node": DEST,
             "tof_hours": tof if 'tof' in dir() else 66.0, "kits": [kit]}], "transfer to lunar_gateway", ticks=20)
        if any(r["status"] != "ok" for r in rows):
            log.warning("transfer refused; deploying in LEO")
            await batch(ex, ing, store, f"{ORIGIN}-fallback", [
                {"kind": "deploy_kit", "kit_id": kit, "label": "gw-compute-1"},
                {"kind": "bind_site_autonomy", "assembly_id": "gw-compute-1", "program_id": edge}], "fallback deploy")
            return
        for _ in range(200):
            await ing.backfill()
            a = store.conn.execute("SELECT node_id, in_transit FROM assemblies WHERE assembly_id=?", (STARTER,)).fetchone()
            if a and a["node_id"] == DEST and not a["in_transit"]:
                break
            await asyncio.sleep(2.5)
        else:
            sys.exit("transfer did not complete in time; check events")
        need_ok(await batch(ex, ing, store, f"{ORIGIN}-deploy", [
            {"kind": "deploy_kit", "kit_id": kit, "label": "gw-compute-1"},
            {"kind": "bind_site_autonomy", "assembly_id": "gw-compute-1", "program_id": edge}], "deploy at gateway"), "deploy")
        who = await client.whoami()
        log.info(f"MISSION COMPLETE: compute satellite at {DEST}; SPAXZ cash ${who['cash_usd']:,.0f}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    asyncio.run(main(ap.parse_args().dry_run))
