# Starbound learnings (ticks 575–3,314)

We proved beamed power pays and that we can launch, transfer and repair reliably. We lost four fleets anyway, each to debris filling an orbit that was clean when we picked it. Cash went from $4.0M to $571k at tick 3,314, with over $5.3M of lifetime power revenue.

This continues [flight-ops/README.md](flight-ops/README.md), which covers the first mission (ticks 589–830). All figures are in-game dollars. Anything marked *estimate* or *unconfirmed* is ours, not the server's.

## The one lesson

**No Earth orbit stays clean, and a satellite that cannot leave or be repaired dies when its orbit fills.**

| Fleet | Orbit | Looked like | What happened |
|---|---|---|---|
| 1 (ticks 695–830) | `sso_polar` | Not measured | 2% wear per tick, all lost |
| 2 (tick 1,092) | `sso_polar` | Not checked: 113 t debris, 100% risk | 3 satellites dead in 36 ticks |
| 3 (ticks 1,312–1,992) | `leo_freeflyer` | 3 t debris, 25% risk | Debris rose to 150 t. Repairs held for 280 ticks, then stopped, and 5 satellites plus the repair unit died in 30 ticks |
| 4 (ticks 2,246–3,089) | `meo_ring`, some at `leo_return` | 0.4 t debris, 1–3% risk | Debris jumped to 30 t in 50 ticks at tick 2,935. Lost 3 satellites and the repair unit, saved 5 as kits |

Every payback we quoted (250–700 ticks) assumed survival. No fleet lasted 700 ticks in one orbit.

## What pays

- **Beamed power is our only revenue.** Income per satellite per tick is 420 kW × 8.64 hours × orbit efficiency × sunlit share × price. That formula matches actual income to within about 10%.
- **Orbit efficiency:** 0.62 in low orbits, 0.88 at `meo_ring`, 1.00 at GEO. Our notes disagree on `sso_polar` (0.88 or 0.62).
- **Measured income per satellite:** about $660 per tick at `leo_return`, $1,050–1,140 at `meo_ring`.
- **The power price falls as supply grows:** $477 at tick 575, $347 at tick 3,314 with the market 59% full. Each satellite we add lowers it by roughly 1% (*estimate*).
- **Compute is flooded.** The price went from $600 to $168 per PFLOP-tick, with supply at 4.1× demand. A compute module also makes 176 kW of heat against a transmitter's 68 kW.
- **Zero-g goods and rare metals were still unsold by anyone** when we last checked. A Heavy carrying a factory, capsule and inputs would return about $1.15M once (*estimate*), against per-tick income from power.
- **Score counts off-Earth hardware at about 1.1× its value**, but a wreck is worth almost nothing.
- **Metered snapshot pulls cost about $223 each** once the free quota is gone. Polling `/state` once a tick cost the team $97k by tick 900 and about $300 per tick after that. Read the free stream.
- **Tenders close early.** All nine had closed for bidding by tick 1,400.

## Debris

- **Each orbit publishes debris tonnes and collision risk**, free to read every tick. Check both before every launch.
- **Risk formula (*our fit*):** low orbits start near 29% when empty and add about 3 points per tonne, capped at 100%. High orbits start near 0% and add under 2 points per tonne.
- **Wear follows risk:** 0.1–0.25% health per tick at 30% risk, about 0.7% at 70%, about 2.5% at 100%.
- **The wear is shrapnel, not strikes.** The satellite diagnostic reads "debris shrapnel (74.6t)". `evade_conjunction` avoided every logged strike with zero damage and does nothing for the wear.
- **Damaged satellites then overheat.** Lost satellites were destroyed on passing 395 K as health fell.
- **Wrecks feed the debris.** Each dead satellite left in orbit was later hit and added 7–8 t.
- **Orbits can change within 50 ticks.** `leo_return` went from 0.04 t to 24 t, and `meo_ring` from 0.25 t to 30 t.
- **Low orbits clear fast, `meo_ring` does not.** `leo_freeflyer` fell from about 47 t added to 1.0 t in roughly 1,100 ticks. `meo_ring` was still at 29 t 380 ticks after its event.
- **The official `kessler_debris` stand test only covers moderate debris** (10–16 t, 25–38% risk). Passing it says nothing about a 100% orbit.
- **At tick 3,314 only GEO (1.7 t, 3%) and `leo_freeflyer` (0.2 t, 9%) were clean.** Lunar and Earth–Moon nodes were empty.

## Launching

- **Nine Heavy and two Starter launches from our tooling reached orbit; one Heavy was lost at liftoff.** `heavy-ff` at tick 3,278 failed with `KeyError: 'body_mu_m3_s2'`, costing about $410k.
- **The server renames telemetry fields mid-match.** The same change broke the ascent program once before, and a $2,000 stand run caught it. Run the stand test before every launch, not once per design.
- **Rockets are single-use.** The upper stage stays in orbit; scrapping it yields about 34 t of metals and 23 t of structural parts. Nobody has written a booster-landing program.
- **Costs:** Heavy $308,155 (lifts 30 t), Starter $183,162 (lifts 13.5 t), Heavy propellant $180k rising to $216k, SunTug-2 kit $92,052, repair unit kit $86,480.
- **A typical launch of two SunTug-2 satellites costs about $680k.** The satellites are just over a quarter of that.
- **A payload even slightly over the limit is refused**, with the rocket left safe on the pad.
- **Vandenberg's corridor is azimuth 115°–205°.** 115° reaches `leo_freeflyer`, about 131° reaches `leo_return`, 189.26° reaches `sso_polar`.
- **Weather scrubs clear in a few ticks.** `launch_when_clear.py` waits for them.
- **Insurance did not apply to packed kits.** The receipts showed the standard price with the flag set.

## Transfers to `meo_ring`

- **A SunTug-2 (satellite with its own hydrolox engine) reaches `meo_ring` from `leo_return`.** The server charged 5,092 m/s every time.
- **Fuel per satellite:** about 17 t of oxygen and 2.9 t of hydrogen, loaded at exactly 6 to 1. Other ratios are refused.
- **The cost swings between 5 and 10 km/s from tick to tick.** Fire on an exact tick with `meo_transfer.py`.
- **Hydrogen boils off in about 100 ticks**, in a tank or in storage. Oxygen lasts.
- **Read the stage's actual leftover propellant on arrival and split it.** Hard-coded amounts stranded two satellites; an even split of 21.4 t each moved both within 7 ticks.
- **Our Lambert estimates do not reproduce the server's figure**, so the GEO estimate (about 4.9 km/s, 20 t per satellite) is unconfirmed.
- **Moving a satellite that already earns adds only the orbit difference** (about $390 per tick). A new satellite adds its whole income.

## Repair, packing and salvage

- **Repair needs a repair unit at the same node, structural parts and avionics.** About 0.04 t of parts per 1% restored, plus 0.15 t of avionics on deeper repairs. Avionics cost $28,000 per tonne.
- **A repair unit turns metal and silicon into parts on its own.** It used 8 t of silicon in 40 ticks.
- **At 100% risk, upkeep costs more than the income.** Six units burned 0.54 t of parts per tick.
- **Send the parts with the repair unit.** The `meo_ring` unit arrived with 0.8 t and was empty after one repair. A cargo tug hauled 6.6 t, which lasted 25 ticks once debris arrived.
- **`repack_assembly` is the escape hatch.** It needs health at or above 50% and empty tanks. Stored kits have taken no damage so far. `repack_guard.py` packs each satellite just before the line.
- **Below 50% nothing can be saved.** From 40% to destroyed took 9 ticks.
- **The "ADR · Extractor" option in the site panel is untested** and not in the docs.

## Running the ground segment

- **The stream buffer holds 16 ticks (40 s).** Anything not recorded by `ingest.py` is gone.
- **The recorder is a single point of failure.** It crashed at tick 1,962 when the feed format changed. The repair loop reads its database, went blind for 10 ticks, and the fleet was past saving when it came back.
- **The server rewound about 40 ticks at ticks 1,962 and 2,691**, erasing and refunding a launch. Check that an action survived before reporting it.
- **Other sessions share the team token.** A launch script took another session's refused repair for its own launch failure. Match receipts by idempotency key.
- **Flight code is a restricted Python:** no `try`, `class`, `lambda` or `is`, and 4,000 operations per step. Compile errors are free.
- **A repair unit's onboard program must isolate a leaking coolant loop**, or the fault flag stays set (`flight/site_guard_v2.py`).
- **A fault flag after a transfer is boil-off pressure** in the tank. It clears when the tank empties and caused no damage.

## Trading with other teams

- **Five mechanisms exist:** the order book (0.5% fee, clears once a tick), escrowed bilateral contracts, posted utilities and service listings, direct transfers between trusted peers, and consortiums.
- **We have earned nothing from any of them.** Scrap sell orders, the pad tariff and service listings got no visible fills.
- **Of ten "launch rideshare" listings, eight were pad rental only.** One team rents an equatorial pad at Alcantara for $3,800 per launch, which would cut GEO fuel to about 14 t per satellite (*estimate*).

## Mistakes to avoid

1. We launched to `sso_polar` a second time without reading its debris figures.
2. We called `meo_ring` safe on 700 ticks of evidence.
3. We added satellites to an orbit while its debris was rising.
4. We ran the only repair loop off one unmonitored recorder process.
5. We sent a repair unit up with almost no parts.
6. We hard-coded propellant splits.
7. We launched `heavy-ff` on a flight program that had not been re-tested after a server change.

## Open questions

- Does a SunTug-2 reach GEO from `leo_return` on a Heavy's leftover fuel?
- Can we build and launch from another team's pad?
- Do stored kits really take no damage, and can a tug fetch the five at `meo_ring`?
- Did the avionics requirement appear at tick 1,960, or did deep repairs always need it?
- What caused the `meo_ring` debris jump? No collision there was listed publicly.
- Does the "ADR · Extractor" harvest debris, and does it thin the pool?
- Who is still pulling metered snapshots on the team token?

## What's here

| Path | Contents |
|---|---|
| `ingest.py` | Stream recorder into `state/stream.db` |
| `act.py` | Sends actions with an idempotency key and prints receipts |
| `launch_when_clear.py` | Waits for weather, launches, deploys |
| `meo_transfer.py`, `lambert.py` | Timed transfer burn and transfer search |
| `fill2.py`, `fill3.py`, `fill_tugs.py` | Split a stage's leftover propellant between satellites |
| `guard.py`, `repack_guard.py` | Repair loop, and pack-before-50% guard |
| `scrap_a.py`, `scrap_doomed.py` | Scrap units past repair just before they become wrecks |
| `flight/` | Ascent programs (v2 falls back when `body_mu_m3_s2` is missing), reentry and repair-unit programs |
| `spacerace-docs/` | Saved API, protocol and physics reference |

These scripts send live orders that **spend in-game cash**. They read `SPACERACE_API_TOKEN` from the environment or `.env`, which is git-ignored.
