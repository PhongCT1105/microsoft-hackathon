"""Fire launch_transit for one assembly on a tick where the Lambert cost is low. Usage: meo_transfer.py ASM MAXDV T_END"""
import json, sys, time, urllib.request, sqlite3
from lambert import rv, lambert, norm, sub
from act import DB, post
ASMS, MAXDV, T_END = sys.argv[1].split(","), float(sys.argv[2]), int(sys.argv[3])
N = {n["id"]: n["orbital_elements"] for n in json.load(open("state/docs2/cat.json"))["nodes"] if n.get("orbital_elements")}
def now():
    return json.load(urllib.request.urlopen("https://space-race.durableintel.com/v1/health", timeout=5))["tick"]
def best(tick):
    th = tick * 8.64; r1, v1 = rv(N["leo_return"], th); b = None
    for k in range(60, 500):
        tof = k * 0.02; r2, v2 = rv(N["meo_ring"], th + tof)
        s = lambert(r1, r2, tof * 3600, False)
        if s:
            d = norm(sub(s[0], v1)) + norm(sub(v2, s[1]))
            if not b or d < b[0]: b = (d, round(tof, 2))
    return b
t0 = now(); table = {}
for t in range(t0 + 3, T_END):
    b = best(t)
    if b and b[0] < MAXDV: table[t] = b
print("now", t0, "windows", {k: (round(v[0], 2), v[1]) for k, v in table.items()}, flush=True)
def receipts(after_seq):
    db = sqlite3.connect(DB); r = db.execute("select seq,tick,data from packets where seq>? and kind in ('action_receipt','event') order by seq", (after_seq,)).fetchall(); db.close(); return r
db = sqlite3.connect(DB); seq0 = db.execute("select max(seq) from packets").fetchone()[0]; db.close()
fired = set()
while True:
    t = now()
    if t >= T_END: print("no window used"); sys.exit(2)
    if t + 1 in table and t + 1 not in fired:
        fired.add(t + 1); dv, tof = table[t + 1]
        print(f"tick {t}: firing for {t+1} dv={dv:.2f} tof={tof}", post("/v1/company/actions", {"idempotency_key": f"meo-{'-'.join(ASMS)}-{t+1}", "actions": [{"kind": "launch_transit", "assembly_id": a, "destination_node": "meo_ring", "tof_hours": tof, "transfer_mode": "lambert"} for a in ASMS]}), flush=True)
        time.sleep(9)
        for s, tk, d in receipts(seq0):
            d = json.loads(d); txt = d.get("summary") or d.get("message") or ""
            hit = [a for a in ASMS if a in txt]
            if hit and "cryo_ullage" not in txt:
                print(f"[{tk}] ok={d.get('ok')} {txt[:420]}", flush=True)
                if d.get("ok") is True and "departure" in txt: ASMS.remove(hit[0])
            if not ASMS: sys.exit(0)
            seq0 = max(seq0, s)
    time.sleep(0.6)
