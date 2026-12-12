"""Wait for clear weather, launch, then deploy kits + bind autonomy + scrap the stage on arrival.

Reads the recorder DB only (no metered calls). Usage: python3 launch_when_clear.py
"""
import json
import sqlite3
import sys
import time

from act import DB, post

ROCKET = "asm-39806"
DEST = "leo_return"
AZ = 131.0
KITS = [("kit-39807", "geo-a"), ("kit-39808", "leo-a"), ("kit-39809", "fixer-l")]
CARGO = {}
PROGRAM = "edge-37321"
MAX_SHEAR = 16.0


def q(sql, args=()):
    db = sqlite3.connect(DB)
    try:
        return db.execute(sql, args).fetchall()
    finally:
        db.close()


def pulse():
    r = q("select tick, data from packets where kind='telemetry_pulse' order by seq desc limit 1")
    return r[0][0], json.loads(r[0][1])


def since(seq):
    return [(s, t, k, json.loads(d)) for s, t, k, d in
            q("select seq, tick, kind, data from packets where seq>? and kind!='telemetry_pulse' order by seq", (seq,))]


def act(key, actions):
    code, body = post("/v1/company/actions", {"actions": actions, "idempotency_key": key})
    print("POST", key, code, body, flush=True)


def main():
    deadline = time.time() + 570
    attempt = 0
    launched_seq = None
    while time.time() < deadline:
        tick, p = pulse()
        wx = p["home_weather"]
        if launched_seq is None:
            if wx["clearance"] == "clear" and wx["wind_shear_ms"] < MAX_SHEAR:
                attempt += 1
                launched_seq = q("select max(seq) from packets")[0][0]
                print(f"tick {tick}: clear, shear {wx['wind_shear_ms']:.1f} -> launching", flush=True)
                act(f"sb-launch-14-try{attempt}-t{tick}", [{
                    "kind": "launch_transit", "assembly_id": ROCKET, "destination_node": DEST,
                    "launch_azimuth_deg": AZ, "kits": [k for k, _ in KITS], "cargo": CARGO}])
            time.sleep(2)
            continue
        arrived = False
        for s, t, kind, d in since(launched_seq):
            text = d.get("summary") or d.get("message") or d.get("diagnostic") or ""
            if kind in ("action_receipt", "event"):
                print(f"[{t}] {kind} ok={d.get('ok')} {text}"[:500], flush=True)
            if kind == "action_receipt" and d.get("ok") is False and "repair" not in text:
                if "WEATHER" in text:
                    launched_seq = None
                    break
                print("LAUNCH FAILED - stopping", flush=True)
                return 1
            if kind == "event" and "arrived at " + DEST in text:
                arrived = True
        if launched_seq is None:
            time.sleep(2)
            continue
        if arrived:
            actions = [{"kind": "deploy_kit", "kit_id": k, "label": lab} for k, lab in KITS]
            actions += [{"kind": "bind_site_autonomy", "assembly_id": lab, "program_id": PROGRAM} for _, lab in KITS]
            act("sb-deploy-14", actions)
            time.sleep(5)
            for s, t, kind, d in since(launched_seq):
                text = d.get("summary") or d.get("message") or ""
                print(f"[{t}] {kind} ok={d.get('ok')} {text} {d.get('created_id') or ''}"[:500], flush=True)
            return 0
        time.sleep(2)
    print("TIMEOUT", flush=True)
    return 2


if __name__ == "__main__":
    sys.exit(main())
