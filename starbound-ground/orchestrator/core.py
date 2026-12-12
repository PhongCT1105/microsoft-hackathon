"""Starbound swarm orchestrator.

Commander (Claude Fable 5.2) proposes typed decisions from a fixed playbook.
Critic (Claude Sonnet 5.5) reviews each one independently.
A deterministic verifier enforces floors, existence checks and caps.
The ground-segment Executor (with its no-spend guard) is the only commit path:
free playbooks execute automatically; anything that spends money is queued
for human approval. Every step is written to data/orchestrator.db (lineage).
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import anthropic

from ground.client import SpaceRaceClient
from ground.config import ROOT, Config
from ground.db import Store
from ground.executor import Executor, Rejected

COMMANDER_MODEL = "claude-fable-5-2"
CRITIC_MODEL = "claude-sonnet-5-5"
LINEAGE_DB = ROOT / "data" / "orchestrator.db"
MAX_DECISIONS = 3
KEY_NODES = ("leo_equatorial", "leo_return", "leo_freeflyer", "sso_polar", "meo_ring", "geo_ring",
             "lunar_gateway", "eml4_shipyard", "eml2_halo")


# --------------------------------------------------------------------------- profiles
def _read_env(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


@dataclass
class Company:
    key: str            # "starbound" | "spaxz"
    company_id: str
    cfg: Config
    floor: float


def load_companies() -> dict[str, Company]:
    sb = _read_env(ROOT / ".env")
    sp = _read_env(ROOT / ".env.spaxz")
    url = sb.get("SPACERACE_API_URL", "https://space-race.durableintel.com")
    return {
        "starbound": Company("starbound", "co-36931",
                             Config(url, sb["SPACERACE_API_TOKEN"], ROOT / "data" / "ground.db"), 1_000_000.0),
        "spaxz": Company("spaxz", "co-36980",
                         Config(url, sp["SPACERACE_API_TOKEN"], Path(sp["GROUND_DB"])), 3_000_000.0),
    }


# --------------------------------------------------------------------------- state
def _db_facts(store: Store) -> dict[str, Any]:
    c = store.conn
    tip = c.execute("SELECT MAX(tick) FROM telemetry").fetchone()[0] or 0
    bound: dict[str, str] = {}
    for (summ,) in c.execute("SELECT summary FROM receipts WHERE summary LIKE 'bound Edge Site Autonomy%' ORDER BY seq"):
        m = re.search(r"'([^']+)' \((edge-\d+)\) to (asm[-_\w]+)", summ or "")
        if m:
            bound[m.group(3)] = f"{m.group(1)} ({m.group(2)})"
    fleet = []
    for r in c.execute("SELECT assembly_id, node_id, data, tick FROM assemblies WHERE tick >= ? ORDER BY assembly_id", (tip - 3,)):
        d = json.loads(r["data"])
        fleet.append({"assembly_id": r["assembly_id"], "label": d.get("label"), "node": r["node_id"],
                      "health": d.get("health"), "bus_temp_k": d.get("bus_temp_k"), "fuel_t": d.get("fuel_t"),
                      "site_controller": bound.get(r["assembly_id"], "unknown")})
    tel = c.execute("SELECT tick, raw FROM telemetry ORDER BY tick DESC LIMIT 1").fetchone()
    old = c.execute("SELECT raw FROM telemetry WHERE tick <= ? ORDER BY tick DESC LIMIT 1", (tip - 25,)).fetchone()
    inc = {}
    if tel and old:
        a, b = json.loads(old["raw"]), json.loads(tel["raw"])
        for k in ("beamed_power_revenue_usd", "orbital_compute_revenue_usd", "cash"):
            inc[k + "_per_tick_last25"] = round(((b.get(k) or 0) - (a.get(k) or 0)) / 25.0, 1)
    programs = sorted({m for (s,) in c.execute("SELECT summary FROM receipts WHERE summary LIKE '%uploaded%'")
                       for m in re.findall(r"(edge-\d+|gnc-\d+)", s or "")})
    events = [f"t{r['tick']} {r['kind']}: {(r['message'] or '')[:120]}" for r in
              c.execute("SELECT tick, kind, message FROM events WHERE tick >= ? ORDER BY seq DESC LIMIT 8", (tip - 60,))]
    receipts = [f"t{r['tick']} {'OK' if r['ok'] else 'FAIL'}: {(r['summary'] or '')[:120]}" for r in
                c.execute("SELECT tick, ok, summary FROM receipts WHERE tick >= ? AND summary NOT LIKE 'robotic repair%' "
                          "ORDER BY seq DESC LIMIT 8", (tip - 60,))]
    return {"tick": tip, "fleet": fleet, "income": inc, "uploaded_programs": programs,
            "recent_events": events, "recent_receipts": receipts}


async def build_snapshot(companies: dict[str, Company]) -> dict[str, Any]:
    snap: dict[str, Any] = {"companies": {}, "market": {}, "orbits": {}, "leaderboard_top": []}
    for key, co in companies.items():
        async with SpaceRaceClient(co.cfg) as cl:
            who = await cl.whoami()
            lst = await cl.p2p_listings()
            if key == "starbound":
                mac = await cl.macro_market()
                cat = await cl.catalog()
                lb = await cl.leaderboard()
                snap["market"] = {k: {"price": round(v["clearing_price_usd"]), "world_supply": round(v["tick_world_supply"], 1),
                                      "demand_cap": round(v["demand_capacity"], 1)} for k, v in mac["sectors"].items()}
                nodes = cat["nodes"] if isinstance(cat["nodes"], list) else list(cat["nodes"].values())
                snap["orbits"] = {n["id"]: {"collision_risk_pct": round(n.get("collision_risk_pct", 0), 2),
                                            "debris_t": round(n.get("orbital_debris_t", 0), 1)}
                                  for n in nodes if n.get("id") in KEY_NODES}
                snap["leaderboard_top"] = [{"rank": r["rank"], "name": r["score"]["name"],
                                            "nev": round(r["score"]["net_economic_value"])} for r in lb["leaderboard"][:5]]
                me = [r for r in lb["leaderboard"] if r["score"]["company_id"] == co.company_id]
                snap["starbound_rank"] = f"{me[0]['rank']}/{len(lb['leaderboard'])}" if me else "?"
        facts = _db_facts(Store(co.cfg.db_path))
        snap["companies"][key] = {
            "company_id": co.company_id, "name": who.get("name"), "home_spaceport": who.get("home_spaceport_id"),
            "cash_usd": round(who["cash_usd"]), "nev_usd": round(who["net_economic_value"]),
            "cash_floor_usd": co.floor, "spendable_above_floor_usd": round(who["cash_usd"] - co.floor),
            "my_listings": [{"id": l["id"], "kind": l["service_kind"], "price": l["unit_price"], "desc": l["description"][:80]}
                            for l in lst["listings"] if l["company_id"] == co.company_id],
            **facts,
        }
    return snap


# --------------------------------------------------------------------------- models
PLAYBOOKS = ["hold", "bind_site_controller", "set_pad_tariff", "publish_listing", "cancel_listing", "propose_spend"]

DECISION_SCHEMA = {
    "type": "object",
    "properties": {
        "situation": {"type": "string"},
        "decisions": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "playbook": {"type": "string", "enum": PLAYBOOKS},
                "company": {"type": "string", "enum": ["starbound", "spaxz"]},
                "assembly_id": {"type": "string"},
                "program_id": {"type": "string"},
                "listing_id": {"type": "string"},
                "service_kind": {"type": "string"},
                "price_usd": {"type": "number"},
                "spend_plan": {"type": "string"},
                "spend_cost_usd": {"type": "number"},
                "rationale": {"type": "string"},
                "expected_usd_per_tick": {"type": "number"},
            },
            "required": ["playbook", "company", "assembly_id", "program_id", "listing_id", "service_kind", "price_usd",
                         "spend_plan", "spend_cost_usd", "rationale", "expected_usd_per_tick"],
            "additionalProperties": False,
        }},
        "watch_items": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["situation", "decisions", "watch_items"],
    "additionalProperties": False,
}

CRITIC_SCHEMA = {
    "type": "object",
    "properties": {"verdicts": {"type": "array", "items": {
        "type": "object",
        "properties": {"index": {"type": "integer"}, "approve": {"type": "boolean"}, "reason": {"type": "string"}},
        "required": ["index", "approve", "reason"], "additionalProperties": False}}},
    "required": ["verdicts"], "additionalProperties": False,
}

COMMANDER_SYSTEM = """You are the Mission Commander of a two-company space operation in the Space Race simulation \
(a shared, physics-accurate solar system). Score = net economic value (NEV) at match end. Your companies:
- starbound (co-36931, home earth_vandenberg, lat 34.7): our scored company. Cash floor $1,000,000.
- spaxz (co-36980, home earth_alcantara, lat -2.4, equatorial): sister company. Cash floor $3,000,000.

Hard rules (a deterministic verifier enforces them; violating proposals are discarded):
1. Never move money between the two companies, directly or through priced-up deals. SPAXZ may sell services \
to starbound only at the same public price it offers every team.
2. Never let either company's cash fall below its floor. Anything that spends money must use playbook \
"propose_spend" with a concrete plan and cost; a human approves it later. Do not propose a spend you would \
not defend with numbers (cost, expected $/tick, payback ticks, what kills it).
3. Use only assembly ids and program ids that appear in the snapshot.

Known facts from this match (trust these over intuition):
- All low orbits (leo_*, sso_polar) have high collision risk; satellites there wear 0.2-2.5% health per tick. \
Wear tracks debris tonnage. meo_ring and the lunar points (lunar_gateway, eml4_shipyard) are clean.
- Repairs off-Earth need a co-located robot plus structural_parts AND avionics; scrapping rockets yields no avionics.
- Orbital transfers beyond the parking orbit need LOX stocked at the parking node (cargo or market); the rocket's \
leftover fuel does not count. lunar_gateway from leo_equatorial costs ~3.9 km/s and needed 6.7 t LOX.
- Compute satellites in LEO only earn during ground passes and in sunlight (much below nominal).
- Flight programs must read telemetry with telem.get() at the top of step(); a KeyError destroyed a rocket.
- Site controllers on starbound: edge-37321 = sunsat_v2 (duty 1.0); edge-37827 = sunsat_v3_duty13 — BANNED: \
it destroyed 8 SunTug-2 satellites in meo_ring by thermal runaway (bus swings ~268->390 K within one tick, so a \
temperature-tapered duty of 1.3 overshoots past 395 K). Never propose it. Keep SunTugs on edge-37321. edge-37827 is byte-for-byte edge-37321 except the duty schedule: identical cryocooler (ullage > 225 kPa), \
coolant-loop isolation, SEL power-cycle, EDAC scrub, conjunction evasion and auto-repair logic. Each fleet entry shows \
its current site_controller. On spaxz: edge-38596 = compute_v1.
- Free levers: binding better site controllers, pad tariffs, service listings.
- GROWTH RECIPE (proven by the starbound team, Banjo-style compounding on the scarce market): one Heavy-A (bp-37244, \
~$308k build) + 2 packed SunTug-2 kits (~$92k each, 10 t, self-propelled) + ~$185k Heavy-A propellant + tug \
propellant, launched from earth_vandenberg az 131 to leo_return; the tugs then move themselves to meo_ring. \
Roughly $700-800k per batch for 2 MEO beaming sats earning ~$700-900/tick each (payback ~450-550 ticks). Beamed \
energy is the undersupplied market; orbital_compute is oversupplied. When starbound cash exceeds floor + batch \
cost, propose exactly one such batch via propose_spend with the numbers; never two at once, and check the \
teammates have not just launched one (recent_receipts).

Playbooks: hold | bind_site_controller (company, assembly_id, program_id) | set_pad_tariff (company, price_usd = \
launch fee) | publish_listing (company, service_kind, price_usd, spend_plan = description text) | cancel_listing \
(company, listing_id) | propose_spend (company, spend_plan, spend_cost_usd). Unused string fields = "", numbers = 0.
Return at most 3 decisions, most valuable first. Prefer "hold" over activity that does not clearly add money."""

CRITIC_SYSTEM = """You are an independent risk reviewer for a space-company operation. For each proposed decision, \
approve only if it is consistent with the snapshot, respects both companies' cash floors, never shifts money between \
the two companies, uses ids that exist in the snapshot, and has a believable economic case. Be strict: reject vague \
or unsupported proposals. Return one verdict per decision index.

Facts you can rely on (verified by the operators; same facts the commander has):
""" + COMMANDER_SYSTEM.split("Known facts from this match (trust these over intuition):")[1].split("Playbooks:")[0]


def _client() -> anthropic.Anthropic:
    from ground.config import load_config
    load_config()  # loads ANTHROPIC_API_KEY from .env
    return anthropic.Anthropic(default_headers={"Accept-Encoding": "gzip"})


def _json_call(client, model: str, system: str, user: str, schema: dict, effort: str, fallbacks: bool) -> tuple[dict, dict]:
    kwargs: dict[str, Any] = dict(model=model, max_tokens=16000, system=system,
                                  messages=[{"role": "user", "content": user}],
                                  output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
                                  cache_control={"type": "ephemeral"})
    if fallbacks:
        resp = client.beta.messages.create(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs)
    else:
        resp = client.messages.create(**kwargs)
    meta = {"model": resp.model, "stop_reason": resp.stop_reason, "in": resp.usage.input_tokens,
            "out": resp.usage.output_tokens, "request_id": getattr(resp, "_request_id", None)}
    if resp.stop_reason == "refusal":
        raise RuntimeError(f"{model} refused: {getattr(resp, 'stop_details', None)}")
    if resp.stop_reason == "max_tokens":
        raise RuntimeError(f"{model} hit max_tokens")
    text = next(b.text for b in resp.content if b.type == "text")
    return json.loads(text), meta


def commander(client, snap: dict) -> tuple[dict, dict]:
    return _json_call(client, COMMANDER_MODEL, COMMANDER_SYSTEM,
                      "Current snapshot (JSON):\n" + json.dumps(snap, default=str),
                      DECISION_SCHEMA, "high", fallbacks=True)


def critic(client, snap: dict, decisions: list[dict]) -> tuple[dict, dict]:
    return _json_call(client, CRITIC_MODEL, CRITIC_SYSTEM,
                      "Snapshot:\n" + json.dumps(snap, default=str) + "\n\nProposed decisions (indexed from 0):\n"
                      + json.dumps(decisions, default=str), CRITIC_SCHEMA, "low", fallbacks=False)


# --------------------------------------------------------------------------- verifier
def verify(d: dict, snap: dict) -> list[str]:
    co = snap["companies"].get(d["company"])
    reasons: list[str] = []
    if co is None:
        return ["UNKNOWN_COMPANY"]
    pb = d["playbook"]
    alive = {a["assembly_id"] for a in co["fleet"] if (a.get("health") or 0) > 0.05}
    if pb == "bind_site_controller":
        if d["assembly_id"] not in alive:
            reasons.append("ASSEMBLY_NOT_ALIVE_OR_UNKNOWN")
        if not re.fullmatch(r"edge-\d+", d["program_id"] or "") or d["program_id"] not in co["uploaded_programs"]:
            reasons.append("PROGRAM_NOT_UPLOADED_BY_THIS_COMPANY")
        if d["program_id"] == "edge-37827":
            reasons.append("BANNED_PROGRAM_edge-37827_CAUSED_THERMAL_RUNAWAY_ON_SUNTUG")
    elif pb == "set_pad_tariff":
        if not 1_000 <= d["price_usd"] <= 20_000:
            reasons.append("PAD_FEE_OUT_OF_RANGE")
    elif pb == "publish_listing":
        if d["service_kind"] not in ("launch_rideshare", "power_supply", "survey_intel", "haulage", "depot_fuel",
                                     "commodity_supply", "refining", "software_license"):
            reasons.append("BAD_SERVICE_KIND")
        if d["price_usd"] <= 0 or not d["spend_plan"].strip():
            reasons.append("LISTING_NEEDS_PRICE_AND_DESCRIPTION")
        if d["service_kind"] == "software_license" and "37568" in d["spend_plan"]:
            reasons.append("DEFECTIVE_PROGRAM_gnc-37568")
    elif pb == "cancel_listing":
        if d["listing_id"] not in {l["id"] for l in co["my_listings"]}:
            reasons.append("NOT_OUR_LISTING")
    elif pb == "propose_spend":
        if d["spend_cost_usd"] <= 0 or not d["spend_plan"].strip():
            reasons.append("SPEND_NEEDS_PLAN_AND_COST")
        if d["spend_cost_usd"] > co["spendable_above_floor_usd"]:
            reasons.append("WOULD_BREAK_CASH_FLOOR")
    text = (d.get("spend_plan", "") + " " + d.get("rationale", "")).lower()
    if any(w in text for w in ("transfer money", "transfer cash", "send cash", "move money", "subsid")):
        reasons.append("INTER_COMPANY_MONEY_MOVEMENT")
    return reasons


def to_actions(d: dict) -> list[dict]:
    pb = d["playbook"]
    if pb == "bind_site_controller":
        return [{"kind": "bind_site_autonomy", "assembly_id": d["assembly_id"], "program_id": d["program_id"]}]
    if pb == "set_pad_tariff":
        home = {"starbound": "earth_vandenberg", "spaxz": "earth_alcantara"}[d["company"]]
        return [{"kind": "set_earth_pad_tariff", "spaceport_id": home, "public_access": True,
                 "launch_fee_usd": float(d["price_usd"]), "dish_peering_fee_usd": 40.0}]
    if pb == "publish_listing":
        home = {"starbound": "earth_vandenberg", "spaxz": "earth_alcantara"}[d["company"]]
        return [{"kind": "publish_service_listing", "service_kind": d["service_kind"], "node_id": home,
                 "unit_price": float(d["price_usd"]), "capacity": 20.0, "description": d["spend_plan"][:300]}]
    if pb == "cancel_listing":
        return [{"kind": "cancel_listing", "listing_id": d["listing_id"]}]
    return []


# --------------------------------------------------------------------------- lineage
def lineage() -> sqlite3.Connection:
    LINEAGE_DB.parent.mkdir(exist_ok=True)
    db = sqlite3.connect(str(LINEAGE_DB), isolation_level=None)
    db.row_factory = sqlite3.Row
    db.executescript("""
    CREATE TABLE IF NOT EXISTS cycles (id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL, tick INTEGER,
        situation TEXT, watch TEXT, commander_meta TEXT, critic_meta TEXT, snapshot TEXT);
    CREATE TABLE IF NOT EXISTS decisions (id INTEGER PRIMARY KEY AUTOINCREMENT, cycle_id INTEGER, idx INTEGER,
        company TEXT, playbook TEXT, proposal TEXT, verifier TEXT, critic_ok INTEGER, critic_reason TEXT,
        status TEXT, result TEXT);
    """)
    return db


async def run_cycle(dry_run: bool = False) -> dict:
    companies = load_companies()
    snap = await build_snapshot(companies)
    client = _client()
    plan, cmeta = commander(client, snap)
    decisions = plan.get("decisions", [])[:MAX_DECISIONS]
    verdicts, kmeta = {}, {}
    actionable = [d for d in decisions if d["playbook"] != "hold"]
    if actionable:
        crit, kmeta = critic(client, snap, decisions)
        verdicts = {v["index"]: v for v in crit.get("verdicts", [])}
    db = lineage()
    cyc = db.execute("INSERT INTO cycles(at, tick, situation, watch, commander_meta, critic_meta, snapshot) VALUES(?,?,?,?,?,?,?)",
                     (time.time(), snap["companies"]["starbound"]["tick"], plan.get("situation"),
                      json.dumps(plan.get("watch_items")), json.dumps(cmeta), json.dumps(kmeta),
                      json.dumps(snap, default=str))).lastrowid
    report = {"cycle": cyc, "situation": plan.get("situation"), "decisions": []}
    for i, d in enumerate(decisions):
        v = verdicts.get(i, {"approve": d["playbook"] == "hold", "reason": "no critic verdict"})
        reasons = verify(d, snap)
        status, result = "skipped", ""
        if d["playbook"] == "hold":
            status = "hold"
        elif reasons:
            status = "rejected_by_verifier"
        elif not v["approve"]:
            status = "rejected_by_critic"
        elif d["playbook"] == "propose_spend":
            status = "awaiting_human_approval"
        elif dry_run:
            status = "dry_run"
        else:
            co = companies[d["company"]]
            store = Store(co.cfg.db_path)
            async with SpaceRaceClient(co.cfg) as cl:
                if (await cl.whoami())["company_id"] != co.company_id:
                    status, result = "error", "token/company mismatch"
                else:
                    try:
                        r = await Executor(cl, store).submit(to_actions(d), origin="orchestrator",
                                                             reason=d["rationale"][:200],
                                                             key=f"orch-c{cyc}-d{i}")
                        status, result = r["status"], json.dumps(r.get("response") or r.get("error"))
                    except Rejected as e:
                        status, result = "rejected_by_guard", json.dumps(e.reasons)
        db.execute("INSERT INTO decisions(cycle_id, idx, company, playbook, proposal, verifier, critic_ok, critic_reason, status, result) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?)", (cyc, i, d["company"], d["playbook"], json.dumps(d), json.dumps(reasons),
                                                   int(bool(v["approve"])), v["reason"], status, result))
        report["decisions"].append({"playbook": d["playbook"], "company": d["company"], "status": status,
                                    "verifier": reasons, "critic": v["reason"][:160], "rationale": d["rationale"][:200]})
    report["watch_items"] = plan.get("watch_items")
    report["usage"] = {"commander": cmeta, "critic": kmeta}
    return report
