import sqlite3, json, sys, time
from act import DB, post
STAGE = sys.argv[1]
db = sqlite3.connect(DB)
ids = [json.loads(d)["created_id"] for (d,) in db.execute("select data from packets where kind='action_receipt' and (data like '%as ''mr-c''%' or data like '%as ''mr-d''%') order by seq")]
acts = []
for a in ids: acts.append({"kind": "transfer_propellant", "from_assembly_id": STAGE, "to_assembly_id": a, "lox_tonnes": 15.6, "lh2_tonnes": 2.55})
for a in ids: acts.append({"kind": "refuel_assembly", "assembly_id": a, "lox_tonnes": 3.65, "lh2_tonnes": 1.2})
print(",".join(ids)); print(post("/v1/company/actions", {"idempotency_key": "sb-fill-8", "actions": acts}), file=sys.stderr)
