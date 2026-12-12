"""On arrival: split stage fuel by per-tug targets at 6:1, top up from inventory, fire transits (with cargo), scrap stage.
usage: fill3.py STAGE label:target[:cargojson] ..."""
import sqlite3, json, sys, time, os
DEST = os.environ.get("DEST", "meo_ring"); TOF = float(os.environ.get("TOF", "2.98"))
from act import DB, post
STAGE = sys.argv[1]; SPEC = []
for a in sys.argv[2:]:
    p = a.split(":", 2); SPEC.append((p[0], float(p[1]), json.loads(p[2]) if len(p) > 2 else None))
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
ID = {lab: json.loads(q("select data from packets where kind='action_receipt' and data like ? order by seq desc limit 1", (f"%as '{lab}'%",))[0][0])["created_id"] for lab, _, _ in SPEC}
print("ids", ID, flush=True)
seq0 = q("select max(seq) from packets")[0][0]
tot = sum(t for _, t, _ in SPEC); frac = 0.97
for attempt in range(4):
    t, A = pulse(); left = A.get(STAGE, {}).get("fuel_t", 0)
    if left < 3 or all(A.get(ID[l], {}).get("fuel_t", 0) > 10 for l, _, _ in SPEC): break
    acts = []
    for lab, tgt, _ in SPEC:
        lh2 = round(min(left * frac * tgt / tot, tgt) / 7.0 * 0.99, 2)
        acts.append({"kind": "transfer_propellant", "from_assembly_id": STAGE, "to_assembly_id": ID[lab], "lox_tonnes": round(lh2 * 6, 2), "lh2_tonnes": lh2})
    send(f"fill3-{STAGE}-{attempt}", acts); time.sleep(7); frac -= 0.05
show(seq0); seq0 = q("select max(seq) from packets")[0][0]
t, A = pulse(); acts = []
for lab, tgt, _ in SPEC:
    f = A.get(ID[lab], {}).get("fuel_t", 0)
    if f < tgt - 0.2:
        lh2 = round((tgt - f) / 7.0, 2); acts.append({"kind": "refuel_assembly", "assembly_id": ID[lab], "lox_tonnes": round(lh2 * 6, 2), "lh2_tonnes": lh2})
for lab, tgt, cargo in SPEC:
    a = {"kind": "launch_transit", "assembly_id": ID[lab], "destination_node": DEST, "tof_hours": TOF, "transfer_mode": "lambert"}
    if cargo: a["cargo"] = cargo
    acts.append(a)
send(f"fill3-go-{STAGE}", acts); time.sleep(9); show(seq0)
t, A = pulse()
print("tick", t, {l: (A.get(ID[l], {}).get("node_id"), A.get(ID[l], {}).get("fuel_t")) for l, _, _ in SPEC}, flush=True)
