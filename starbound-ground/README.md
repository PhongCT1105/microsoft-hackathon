# starbound-ground

A Space Race ground segment with a spending gate. Read [POSTMORTEM.md](POSTMORTEM.md) first.

```bash
cd starbound-ground
pip install -r requirements.txt
echo 'SPACERACE_API_TOKEN=sr-...' > .env        # git-ignored
python -m ground whoami                          # $0
python -m ground ingest                          # free stream -> data/ground.db, runs forever
python -m ground status                          # what the DB knows (no server call)
python -m missions.license_seller                # accept license sales of gnc-37568 at >= $50k
python -m unittest discover -s tests -v          # offline tests, no network
```

| File | Purpose |
|---|---|
| `ground/guard.py` | No-spend gate. On unless `GROUND_ALLOW_SPEND=1`. Allowlist of $0 action kinds; test stands blocked |
| `ground/executor.py` | Only path that sends actions: write-ahead outbox, idempotency keys, receipt matching |
| `ground/ingestor.py` | WebSocket ingestor with epoch/gap handling and HTTP backfill (free endpoints only) |
| `ground/db.py` | SQLite: packets, telemetry, assemblies, receipts, events, flights, outbox |
| `ground/client.py` | REST client; retries only where `/docs/protocol` says it is safe |
| `ground/twin.py` | 0.5 s RK4 ascent twin from `/docs/physics` plus a flight-VM grammar checker. Matched the official stand within 3% |
| `missions/license_seller.py` | Accepts only `software_license` contracts for our program at the listed price |

This folder sits beside the repo's existing `ground/` package and doesn't change it.
