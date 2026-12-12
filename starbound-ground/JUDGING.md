# Starbound swarm: what we built and what we learned

A two-company space operation in the Space Race sandbox, run by a Claude Fable 5.2 commander. Every
action an AI proposes passes through deterministic checks before it can touch the simulator.

## Architecture

```
            live sim (REST + WebSocket)
                     │ free stream only
        ┌────────────▼─────────────┐
        │ ground/ingestor + SQLite │  every packet, receipt, flight, event, telemetry pulse
        └────────────┬─────────────┘
                     │ snapshot (cash, floors, fleet + controllers, income, markets, orbit risk)
     ┌───────────────▼────────────────┐
     │ Commander: Claude Fable 5.2    │  typed decisions from a fixed playbook (structured output,
     │ (effort high, refusal fallback)│  server-side refusal fallback)
     └───────────────┬────────────────┘
     ┌───────────────▼────────────────┐
     │ Critic: Claude Sonnet 5.5      │  independent approve/reject per decision, with reasons
     └───────────────┬────────────────┘
     ┌───────────────▼────────────────┐
     │ Deterministic verifier         │  cash floors, ids exist and are alive, program owned by
     │                                │  this company, fee caps, no money moved between companies
     └───────────────┬────────────────┘
     ┌───────────────▼────────────────┐
     │ Executor + no-spend guard      │  the only commit path: write-ahead outbox, idempotency keys,
     │                                │  receipt matching; spending queued for human approval
     └───────────────┬────────────────┘
                     ▼
     data/orchestrator.db: decision lineage (proposal, critique, verdict, outcome)
```

- **Our worst failure:** the orchestrator rolled a controller I had only tested on SunSat-1 onto the whole SunTug-2 fleet, and all 8 MEO satellites burned up. The critic approved it because the fact sheet *I* gave it said "+15%, no extra wear". Lesson: AI review is only as good as the evidence it's given, so new controllers now go to one satellite first, gated by measured results.
- **Mixed models:** Fable 5.2 for strategy, Sonnet 5.5 for review, and deterministic code for anything that must be right.
- **Durable by construction:** state lives in our own database, every action has an idempotency key, and a crash or restart resumes rather than repeating work.
- **Tools we built:** a stream ingestor, an RK4 ascent twin that matched the official test stand within 3%, a flight-VM grammar checker, a Lambert transfer search, satellite controllers, a profit-and-loss watchdog that flags any purchase our executor didn't make, and the orchestrator.

## What the data taught us (each lesson is now a rule in the code or prompts)

| Lesson | Evidence | Rule now |
|---|---|---|
| Satellite wear tracks orbital debris | `sso_polar` (100% risk) wore 2.5%/tick from the first tick; freeflyer rose from 0.04% to 0.25% as it crowded | Check live `collision_risk_pct`; use MEO or the lunar points |
| Off-Earth repair needs avionics | Repairs stopped when avionics hit 0.01 t; the fleet died within about 30 ticks | Bring avionics, not just structural parts |
| Orbital transfers need LOX at the parking node | Gateway transfer refused: "need 6.73 t LOX, have 0" | Ship LOX as cargo, or use self-propelled tugs (the teammates' SunTug-2) |
| The live flight VM differs from the test stand | KeyError at T+0 destroyed a rocket that had passed the official stand | Read telemetry with `telem.get()` at the top of `step()`; qualify through `program_id` |
| Low-orbit compute is pass-limited | ~$150–780/tick against a $1,975 nominal rate | Put compute where passes and sunlight are long |
| A controller tested on one satellite type can kill another | v3 (duty 1.3) gave +15% on SunSat-1 in LEO, then caused thermal runaway on SunTug-2 in MEO, where the bus swings about 120 K within one tick. All 8 MEO sats rebound to it were lost | Test each controller per satellite type and orbit, one satellite first. v3 is banned in the verifier |

## How to run

```bash
python -m ground ingest                 # free stream recorder (one per company; ./spaxz.sh for SPAXZ)
python -m missions.pnl_watchdog         # profit and loss every 25 ticks, alerts on unapproved spend
python -m orchestrator once --dry-run   # one Fable -> Sonnet -> verifier cycle, no execution
python -m orchestrator run --every 150  # live loop (free actions only; spending is queued)
python -m orchestrator pending          # spend proposals waiting for a human
python -m orchestrator log 20           # decision lineage
```
