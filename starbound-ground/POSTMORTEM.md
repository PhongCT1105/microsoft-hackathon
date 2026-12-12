# Starbound cash post-mortem (ticks 526–1173)

All figures are in-game dollars, taken from our own stream recording (every
`action_receipt`, `telemetry_pulse` and `event` packet since tick 526) and the
unredacted leaderboard row.

## Where the money went

Cash went from $4.00M to $2.27M (−$1.73M). NEV is $2.32M, rank 41 of 44–47.

| Amount | What |
|---|---|
| −$616k | Two Heavy-A builds ("Heavy-1" tick 695, "heavy-2" tick 1076), $308k each |
| −$468k | Propellant for those two launches and the Starter Lifter launch |
| −$510k | Five SunSat-1 kits ($102k each): two at tick 711, three at tick 1086 |
| −$78k | RepairBot kit (tick 787) |
| −$130k and rising | Metered "DSN downlink" fees (see below) |
| −$8k | HITL stand runs |
| +$137k | Beamed-power income from the SunSats before they died |

**Every craft was lost.** Heavy-1 and heavy-2 were scrapped in orbit. All five
SunSats and the RepairBot reached 0% health, overheated (398–412 K) and
shattered. Their debris destroyed the Starter Lifter at tick 830. We own 0
assemblies.

## Rule 1: do not put anything else in `sso_polar`

- Every SunSat lost about 2% health per tick **from the first tick after
  deployment**. That includes the first batch, which went up before any of our
  debris existed. Income fell in step with health.
- At about 2%/tick a $102k SunSat lives about 50 ticks and earns $20k–40k.
  Each attempt loses about $800k.
- The second launch (tick 1076) repeated the first mission exactly, after
  `flight-ops/README.md` had already listed "we chose the orbit before measuring
  wear there" as mistake #1.
- `sso_polar` now also holds about 50 t of our own debris.

The idea itself works: two healthy SunSats earned about **$2,700 per tick**, so a
satellite that survives repays its kit in under 100 ticks. The fix is
**durability first**. Fly **one** satellite to a different orbit, measure wear
for 20+ ticks, then scale up.

Cheaper ways in than a $308k Heavy-A:
- **Rideshare.** Team co-36899 lists launch rideshares at $4,500 (Mojave and
  Plesetsk) and a robotic repair hub plus power grid at `leo_return`. Repair
  needs a co-located robot, so a hub like that matters.
- **One satellite per test.** Stop flying three at a time.

## Rule 2: the per-tick drain comes from metered calls, not from flights

- The drain shows up as about $350 per charge, 1–3 charges per tick (about
  $470/tick, about $680k per wall-clock hour). It kept going while we owned zero
  assemblies.
- We paused our recorder for 10 ticks and the charges continued, so it is not
  the free stream (`/ws/company/stream`, `/v1/company/stream`).
- No script in this repo calls `/v1/company/telemetry` or `/state`.
- Excess compact snapshots cost $150–$5,000 each (2 free per 16 ticks).
  **Likely source:** Claude Code sessions using the hosted `spacerace` MCP from
  `.mcp.json`, whose telemetry and state tools hit those metered endpoints on
  every call.

**Fix:** stop using the hosted MCP's company-state or telemetry tools during the
match. Read state from a recorder database instead (`.spacerace/*.sqlite` or
`starbound-ground/data/ground.db`), which costs nothing.

## Rule 3: one executor, with a spending gate

Two independent programs have been sending actions with the same token. Nothing
stopped a repeat of a failed mission. `starbound-ground/` adds:

- **`ground/guard.py`, a no-spend gate, on by default.** Only $0 action kinds can
  be sent: software upload and bind, policy changes, cancels, listings, comms.
  Buying, building, launching, kits, credit, bids, escrowed contracts and orders,
  repairs and test stands are refused before they leave the machine. Set
  `GROUND_ALLOW_SPEND=1` deliberately to spend.
- **`ground/executor.py`, a write-ahead outbox.** Batches are recorded before
  they are sent, use deterministic idempotency keys and are matched to their
  receipts, so a crash or retry can't double-buy.
- **`missions/license_seller.py`.** It auto-accepts only `software_license`
  contracts for our listed ascent program at $50k or more. That is the only
  contract it can accept.

## Revenue we have now

- Listing `lst-37595`: Starbound Ascent Mk1 (`gnc-37568`) at $50k. It passed the
  official $2k HITL flight stand on the first try (189×240 km, Max-Q 36 kPa,
  27 t margin) and reaches orbit from all 50 spaceports in the twin. Its source is
  deliberately **not** in this public repo.
- Another listing from our company, `lst-37569`, offers `gnc-37333` at $12k.
  Two listings at different prices compete with each other. Pick one price.
  Competitors list ascent programs at $15k and $150k.
