"""Scrap the three medium-ring units that are past repair just before they become wrecks (<=10% health)."""
import sqlite3, json, time, sys
from act import DB, post
IDS = {"asm-39014", "asm-39119", "asm-39120"}; done = set()
while IDS - done:
    try:
        db = sqlite3.connect(DB); t, d = db.execute("select tick,data from packets where kind='telemetry_pulse' order by seq desc limit 1").fetchone(); db.close()
        A = {a["assembly_id"]: a for a in json.loads(d)["assemblies"]}
        hit = [i for i in IDS - done if i in A and A[i]["health"] <= 0.10]
        gone = [i for i in IDS - done if i not in A]
        done.update(gone)
        if hit:
            print(f"tick {t}: scrap {hit}", post("/v1/company/actions", {"idempotency_key": f"scrap-doomed-{t}", "actions": [{"kind": "scrap_assembly", "assembly_id": i} for i in hit]})[0], flush=True)
            done.update(hit)
    except Exception as e:
        print("err", e, flush=True)
    time.sleep(2)
