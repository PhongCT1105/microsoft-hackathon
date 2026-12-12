"""Pack medium-ring satellites into stored kits before they fall under the 50% repack cutoff."""
import sqlite3, json, time, sys
from act import DB, post
TH = 0.585; done = set()
while True:
    try:
        db = sqlite3.connect(DB); t, d = db.execute("select tick,data from packets where kind='telemetry_pulse' order by seq desc limit 1").fetchone(); db.close()
        A = [a for a in json.loads(d)["assemblies"] if a["node_id"] == "meo_ring"]
        hit = [a for a in A if 0.5 <= a["health"] <= TH and a["assembly_id"] not in done]
        if hit:
            r = post("/v1/company/actions", {"idempotency_key": f"repack-guard-{t}", "actions": [{"kind": "repack_assembly", "assembly_id": a["assembly_id"]} for a in hit]})
            print(f"tick {t}: repack {[(a['label'], a['health']) for a in hit]} -> {r[0]}", flush=True)
            done.update(a["assembly_id"] for a in hit)
        if not [a for a in A if a["health"] > TH]: 
            print(f"tick {t}: nothing left above threshold; exiting", flush=True); sys.exit(0)
    except Exception as e:
        print("err", e, flush=True)
    time.sleep(2)
