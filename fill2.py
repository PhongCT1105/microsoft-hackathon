"""After arrival: split the stage's actual leftover between tugs at 6:1, top up from cargo, fire transfers, scrap stage."""
import sqlite3, json, sys, time
from act import DB, post
STAGE, LABELS = sys.argv[1], sys.argv[2].split(",")
def q(sql, a=()):
    db = sqlite3.connect(DB); r = db.execute(sql, a).fetchall(); db.close(); return r
def pulse():
    t, d = q("select tick,data from packets where kind='telemetry_pulse' order by seq desc limit 1")[0]
    return t, {a["assembly_id"]: a for a in json.loads(d)["assemblies"]}
def send(key, acts):
    print(key, post("/v1/company/actions", {"idempotency_key": key, "actions": acts}), flush=True)
def show(seq0):
    for s, t, d in q("select seq,tick,data from packets where seq>? and kind='action_receipt' order by seq", (seq0,)):
        d = json.loads(d); print(f"  [{t}] ok={d.get('ok')} {(d.get('summary') or '')[:260]}", flush=True)
ids = []
for lab in LABELS:
    ids.append(json.loads(q("select data from packets where kind='action_receipt' and data like ? order by seq desc limit 1", (f"%as '{lab}'%",))[0][0])["created_id"])
print("tugs", ids, flush=True)
seq0 = q("select max(seq) from packets")[0][0]
frac = 0.97
for attempt in range(5):
    t, A = pulse()
    need = [i for i in ids if A.get(i, {}).get("fuel_t", 0) < 15 and A.get(i, {}).get("node_id") == "leo_return"]
    left = A.get(STAGE, {}).get("fuel_t", 0)
    if not need or left < 2: break
    per = left * frac / len(need); lh2 = round(per / 7.0 * 0.99, 2); lox = round(lh2 * 6.0, 2)
    send(f"fill2-{STAGE}-{attempt}", [{"kind": "transfer_propellant", "from_assembly_id": STAGE, "to_assembly_id": i, "lox_tonnes": lox, "lh2_tonnes": lh2} for i in need])
    time.sleep(7); frac -= 0.05
show(seq0); seq0 = q("select max(seq) from packets")[0][0]
t, A = pulse(); acts = []
for i in ids:
    f = A.get(i, {}).get("fuel_t", 0)
    if f < 21.6 and A.get(i, {}).get("node_id") == "leo_return":
        lh2 = round(min(0.6, (22.0 - f) / 7.0), 2)
        acts.append({"kind": "refuel_assembly", "assembly_id": i, "lox_tonnes": round(lh2 * 6, 2), "lh2_tonnes": lh2})
acts += [{"kind": "launch_transit", "assembly_id": i, "destination_node": "meo_ring", "tof_hours": 2.98, "transfer_mode": "lambert"} for i in ids]
send(f"fill2-go-{STAGE}", acts); time.sleep(9); show(seq0); seq0 = q("select max(seq) from packets")[0][0]
t, A = pulse()
stuck = [i for i in ids if A.get(i, {}).get("node_id") == "leo_return" and not A.get(i, {}).get("in_transit")]
print("tick", t, "still in low orbit:", stuck, {i: A.get(i, {}).get("fuel_t") for i in ids}, flush=True)
if not stuck:
    send(f"fill2-scrap-{STAGE}", [{"kind": "scrap_assembly", "assembly_id": STAGE}]); time.sleep(6); show(seq0)
