"""Orchestrator CLI.

    python -m orchestrator once [--dry-run]   # one Commander -> Critic -> Verifier -> Executor cycle
    python -m orchestrator run [--every 100]  # loop every N seconds
    python -m orchestrator pending            # spend proposals awaiting human approval
    python -m orchestrator log [N]            # last N decisions with verdicts (lineage)
"""

from __future__ import annotations

import asyncio
import json
import sys
import time

from .core import lineage, run_cycle


def _print_report(rep: dict) -> None:
    print(f"\n=== cycle {rep['cycle']} ===\nSITUATION: {rep['situation']}")
    for d in rep["decisions"]:
        print(f"  [{d['status']}] {d['company']}/{d['playbook']} — {d['rationale']}")
        if d["verifier"]:
            print(f"      verifier: {d['verifier']}")
        print(f"      critic: {d['critic']}")
    print("WATCH:", rep.get("watch_items"))
    u = rep.get("usage", {})
    print("usage:", {k: (v.get("model"), v.get("in"), v.get("out")) for k, v in u.items() if v})


def main(argv: list[str]) -> None:
    cmd = argv[0] if argv else "once"
    if cmd == "once":
        _print_report(asyncio.run(run_cycle(dry_run="--dry-run" in argv)))
    elif cmd == "run":
        every = float(argv[argv.index("--every") + 1]) if "--every" in argv else 100.0
        while True:
            try:
                _print_report(asyncio.run(run_cycle()))
            except Exception as exc:  # keep the loop alive; log and continue
                print(f"cycle error: {exc!r}", flush=True)
            sys.stdout.flush()
            time.sleep(every)
    elif cmd == "pending":
        for r in lineage().execute("SELECT id, company, proposal FROM decisions WHERE status='awaiting_human_approval' ORDER BY id DESC"):
            p = json.loads(r["proposal"])
            print(f"#{r['id']} {r['company']}: ${p['spend_cost_usd']:,.0f} — {p['spend_plan']}\n    why: {p['rationale']}")
    elif cmd == "log":
        n = int(argv[1]) if len(argv) > 1 else 15
        for r in lineage().execute("SELECT d.id, c.tick, d.company, d.playbook, d.status, d.critic_reason, d.verifier FROM decisions d "
                                   "JOIN cycles c ON c.id=d.cycle_id ORDER BY d.id DESC LIMIT ?", (n,)):
            print(f"#{r['id']} t{r['tick']} {r['company']}/{r['playbook']} -> {r['status']} | verifier {r['verifier']} | critic: {r['critic_reason'][:100]}")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
