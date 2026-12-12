"""License seller: accepts buyers' software_license contracts for our program.

Accepts ONLY when all hold:
  * we are the counterparty and the contract is still a proposal
  * terms.kind == software_license and terms.program_id == PROGRAM_ID
  * escrowed payment >= MIN_PRICE (the buyer pays us; we spend nothing)
Anything else is logged and left alone.

    python -m missions.license_seller
"""

from __future__ import annotations

import asyncio
import json
import logging

from ground.client import SpaceRaceClient
from ground.config import load_config
from ground.db import Store
from ground.executor import Executor, Rejected
from ground.guard import SELLER_ORIGIN

PROGRAM_ID = "gnc-37568"
MIN_PRICE = 50_000.0
POLL_S = 5.0
log = logging.getLogger("seller")


def _num(x) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def evaluate(c: dict, me: str) -> tuple[bool, str]:
    terms = c.get("terms") or {}
    status = str(c.get("status", "")).lower()
    counterparty = c.get("counterparty_id") or c.get("counterparty") or c.get("seller_id")
    payment = _num(c.get("payment") or c.get("payment_usd") or c.get("escrowed_payment"))
    if counterparty and counterparty != me:
        return False, f"not addressed to us ({counterparty})"
    if status and status not in ("proposed", "pending", "open", "offered"):
        return False, f"status {status}"
    if terms.get("kind") != "software_license":
        return False, f"terms kind {terms.get('kind')}"
    if terms.get("program_id") != PROGRAM_ID:
        return False, f"program {terms.get('program_id')}"
    if payment < MIN_PRICE:
        return False, f"payment {payment:.0f} < {MIN_PRICE:.0f}"
    return True, f"accept: {payment:.0f} for {PROGRAM_ID}"


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    cfg = load_config()
    store = Store(cfg.db_path)
    seen: set[str] = set()
    async with SpaceRaceClient(cfg) as client:
        me = (await client.whoami())["company_id"]
        ex = Executor(client, store)
        log.info("selling %s at >= $%.0f as %s", PROGRAM_ID, MIN_PRICE, me)
        while True:
            try:
                body = await client.p2p_contracts()
                for c in body.get("contracts") or []:
                    cid = c.get("id") or c.get("contract_id")
                    if not cid or cid in seen:
                        continue
                    seen.add(cid)
                    ok, why = evaluate(c, me)
                    store.log("license_offer", {"contract": c, "decision": why})
                    log.info("contract %s: %s", cid, why)
                    if not ok:
                        continue
                    try:
                        r = await ex.submit([{"kind": "accept_p2p_contract", "contract_id": cid}],
                                            origin=SELLER_ORIGIN, reason=why, key=f"license-accept-{cid}")
                        log.info("accept %s -> %s", cid, r["status"])
                    except Rejected as rej:
                        log.error("guard refused %s: %s", cid, rej.reasons)
            except Exception as exc:  # keep selling through transient errors
                log.warning("poll failed: %s", exc)
            await asyncio.sleep(POLL_S)


if __name__ == "__main__":
    asyncio.run(main())
