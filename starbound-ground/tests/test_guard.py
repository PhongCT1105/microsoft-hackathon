"""Offline tests: the spending gate, the seller's rules and the outbox. No network."""

import asyncio
import os
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from ground.client import SpaceRaceClient  # noqa: E402
from ground.config import Config  # noqa: E402
from ground.db import Store  # noqa: E402
from ground.executor import Executor, Rejected  # noqa: E402
from ground.guard import no_spend_verifier  # noqa: E402
from missions.license_seller import evaluate  # noqa: E402

ME = "co-36931"


def offer(**kw):
    base = {"id": "c1", "status": "proposed", "counterparty_id": ME,
            "terms": {"kind": "software_license", "program_id": "gnc-37568"}, "payment": 50000}
    base.update(kw)
    return base


class GuardTest(unittest.TestCase):
    def setUp(self):
        os.environ.pop("GROUND_ALLOW_SPEND", None)

    def test_spending_kinds_blocked(self):
        for kind in ("spot_trade", "launch_transit", "build_assembly", "deploy_kit", "draw_credit",
                     "submit_rfp_bid", "propose_p2p_contract", "post_market_order", "repair_assembly"):
            self.assertTrue(no_spend_verifier([{"kind": kind}], None), kind)

    def test_free_kinds_allowed(self):
        for kind in ("upload_flight_software", "publish_service_listing", "set_policy", "cancel_listing"):
            self.assertEqual(no_spend_verifier([{"kind": kind}], None), [], kind)

    def test_accept_only_from_seller(self):
        a = [{"kind": "accept_p2p_contract", "contract_id": "x"}]
        self.assertTrue(no_spend_verifier(a, None, "cli"))
        self.assertEqual(no_spend_verifier(a, None, "license-seller"), [])
        self.assertTrue(no_spend_verifier([{"kind": "spot_trade"}], None, "license-seller"))

    def test_override(self):
        os.environ["GROUND_ALLOW_SPEND"] = "1"
        self.assertEqual(no_spend_verifier([{"kind": "spot_trade"}], None), [])

    def test_executor_and_stand_refuse_before_network(self):
        cfg = Config(api_url="http://127.0.0.1:9", token="x",
                     db_path=pathlib.Path(tempfile.mkdtemp()) / "t.db")

        async def run():
            async with SpaceRaceClient(cfg) as c:
                ex = Executor(c, Store(cfg.db_path))
                with self.assertRaises(Rejected):
                    await ex.submit([{"kind": "spot_trade", "node_id": "earth", "commodity": "lox",
                                      "delta_tonnes": 1}])
                with self.assertRaises(PermissionError):
                    await c.flight_stand({})
        asyncio.run(run())


class SellerTest(unittest.TestCase):
    def test_rules(self):
        self.assertTrue(evaluate(offer(), ME)[0])
        self.assertFalse(evaluate(offer(payment=12000), ME)[0])
        self.assertFalse(evaluate(offer(terms={"kind": "software_license", "program_id": "gnc-1"}), ME)[0])
        self.assertFalse(evaluate(offer(terms={"kind": "haulage"}, payment=900000), ME)[0])
        self.assertFalse(evaluate(offer(counterparty_id="co-1"), ME)[0])
        self.assertFalse(evaluate(offer(status="active"), ME)[0])


class OutboxTest(unittest.TestCase):
    def test_ingest_idempotent_and_receipt_matching(self):
        s = Store(pathlib.Path(tempfile.mkdtemp()) / "t.db")
        s.conn.execute("INSERT INTO outbox(key, created_at, submitted_tick, origin, status) VALUES('k',0,10,'t','queued')")
        s.conn.execute("INSERT INTO outbox_actions(key, idx, kind, action, status) VALUES('k',0,'set_policy','{}','queued')")
        pkt = {"seq": 5, "tick": 11, "kind": "action_receipt", "data": {"ok": True, "summary": "done"}}
        self.assertEqual(s.ingest(0, [pkt]), 1)
        self.assertEqual(s.ingest(0, [pkt]), 0)  # duplicate ignored
        row = s.conn.execute("SELECT status, summary FROM outbox_actions WHERE key='k'").fetchone()
        self.assertEqual((row["status"], row["summary"]), ("ok", "done"))
        self.assertEqual(s.cursor(), (0, 5))


if __name__ == "__main__":
    unittest.main()
