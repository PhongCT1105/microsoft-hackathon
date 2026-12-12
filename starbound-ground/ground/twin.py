"""Local white-box flight twin built from /docs/physics section 4.

Lets us iterate flight software for $0 before paying $2,000 per HITL stand run.
Ascent phase only for now (Earth). Units: SI internally, tonnes for mass I/O.
"""

from __future__ import annotations

import ast
import math
from dataclasses import dataclass, field
from typing import Any, Callable

G0 = 9.80665
EARTH = dict(mu=3.986004418e14, R=6_371_000.0, rho0=1.225, H=8400.0, atm_top=110_000.0, temp0=288.0,
             p0=101_325.0, gamma_R=401.8, k_sg=1.7415e-4, parking_alt=220_000.0)
ISP_BASE = {"kerolox": 342.0, "methalox": 378.0, "hydrolox": 455.0, "lh2_ntp": 880.0, "xenon_hall": 2900.0}


# --------------------------------------------------------------------------
# Python-subset VM grammar check + sandbox (mirrors /docs/flight-vm section 1)
# --------------------------------------------------------------------------
_BANNED = (ast.Lambda, ast.ClassDef, ast.Try, ast.With, ast.Global, ast.Nonlocal, ast.Delete, ast.Assert,
           ast.Yield, ast.YieldFrom, ast.AsyncFunctionDef, ast.Await, ast.ListComp, ast.DictComp,
           ast.SetComp, ast.GeneratorExp, ast.Set, ast.Starred)
_BANNED_AUG = (ast.FloorDiv, ast.Mod, ast.Pow)


class CompileError(Exception):
    pass


def check_grammar(src: str, entry: str = "step") -> None:
    if len(src.encode()) > 24_576:
        raise CompileError("source exceeds 24,576 bytes")
    tree = ast.parse(src)
    for node in ast.walk(tree):
        line = getattr(node, "lineno", "?")
        if isinstance(node, _BANNED):
            raise CompileError(f"line {line}: {type(node).__name__} not supported")
        if isinstance(node, ast.Compare) and any(isinstance(o, (ast.Is, ast.IsNot)) for o in node.ops):
            raise CompileError(f"line {line}: use == None / != None instead of is")
        if isinstance(node, ast.AugAssign) and isinstance(node.op, _BANNED_AUG):
            raise CompileError(f"line {line}: augmented //=, %=, **= not supported")
        if isinstance(node, ast.Import) and any(a.name != "math" for a in node.names):
            raise CompileError(f"line {line}: only `import math` allowed")
        if isinstance(node, ast.ImportFrom):
            raise CompileError(f"line {line}: from-imports not allowed")
        if isinstance(node, ast.Attribute) and not (isinstance(node.value, ast.Name) and node.value.id in ("math", "mem", "telem")) \
                and node.attr not in ("get", "append", "keys", "values", "items", "pi", "e", "tau"):
            raise CompileError(f"line {line}: attribute .{node.attr} not supported")
    if not any(isinstance(n, ast.FunctionDef) and n.name == entry for n in tree.body):
        raise CompileError(f"missing def {entry}(telem, mem)")


def load_program(src: str, entry: str = "step") -> Callable[[dict, dict], dict]:
    check_grammar(src, entry)
    def _imp(name, *a, **k):
        if name != "math":
            raise ImportError(name)
        return math

    env: dict[str, Any] = {
        "__builtins__": {"__import__": _imp}, "math": math, "abs": abs, "fabs": math.fabs, "sqrt": math.sqrt, "sin": math.sin,
        "cos": math.cos, "tan": math.tan, "asin": math.asin, "acos": math.acos, "atan": math.atan,
        "atan2": math.atan2, "hypot": math.hypot, "exp": math.exp, "log": math.log, "log10": math.log10,
        "pow": math.pow, "floor": math.floor, "ceil": math.ceil, "round": round, "radians": math.radians,
        "degrees": math.degrees, "clamp": lambda x, lo, hi: max(lo, min(hi, x)), "min": min, "max": max,
        "sum": sum, "len": len, "int": int, "float": float, "bool": bool, "isnan": math.isnan,
        "isinf": math.isinf, "range": range, "None": None, "True": True, "False": False,
    }
    exec(compile(src, "<flight>", "exec"), env)  # noqa: S102 - our own controller source
    return env[entry]


# --------------------------------------------------------------------------
# Vehicle model
# --------------------------------------------------------------------------
@dataclass
class Stage:
    propellant: str
    prop_t: float
    dry_t: float
    engines: int
    thrust_kn: float  # per engine, vacuum
    eps: float
    reusable: bool = False

    @property
    def isp_vac(self) -> float:
        eps_norm = min(1.0, max(0.0, math.log(self.eps / 8.0) / math.log(15.0)))
        return ISP_BASE[self.propellant] * (0.91 + 0.13 * eps_norm)


@dataclass
class Vehicle:
    stages: list[Stage]
    fairing_d: float = 4.8
    fairing_l: float = 12.5
    fairing_t: float = 1.6
    max_q: float = 52_000.0

    @classmethod
    def from_blueprint(cls, bp: dict[str, Any]) -> "Vehicle":
        st = [Stage(s["propellant"], s["propellant_mass_t"], s["dry_mass_t"], s["engine_count"],
                    s["thrust_per_engine_kn"], s["nozzle_expansion_ratio"], s.get("reusable", False))
              for s in bp["stages"]]
        f = bp.get("fairing") or {}
        return cls(st, f.get("diameter_m", 0.0), f.get("length_m", 0.0), f.get("mass_t", 0.0),
                   f.get("max_q_pa", 52_000.0))


@dataclass
class FlightResult:
    outcome: str
    diagnostic: str
    t: float
    apo_km: float | None = None
    peri_km: float | None = None
    ecc: float | None = None
    peak_q: float = 0.0
    peak_g: float = 0.0
    fuel_left_t: list[float] = field(default_factory=list)
    events: list[str] = field(default_factory=list)
    trace: list[dict[str, float]] = field(default_factory=list)


def _atmo(h_asl: float, B=EARTH) -> tuple[float, float, float]:
    if h_asl >= B["atm_top"]:
        return 0.0, 0.0, 300.0
    H_eff = (1.04 if h_asl < 12_000 else 0.90) * B["H"]
    tau = min(1.0, max(0.0, (B["atm_top"] - h_asl) / 6000.0))
    f = math.exp(-h_asl / H_eff) * tau
    T = max(190.0, B["temp0"] - 0.0055 * min(h_asl, 12_000.0))
    return B["rho0"] * f, B["p0"] * f, max(180.0, math.sqrt(B["gamma_R"] * T))


def _wind(h_asl: float, shear: float, B=EARTH) -> float:
    if shear == 0.0:
        return 0.0
    z = (h_asl - 11_500.0) / 4200.0
    fade = min(1.0, max(0.0, (B["atm_top"] - h_asl) / 35_000.0))
    return shear * (0.32 + 0.68 * math.exp(-0.5 * z * z)) * fade


def orbit_elems(r: float, vr: float, vt: float, B=EARTH) -> tuple[float | None, float | None, float]:
    mu = B["mu"]
    E = 0.5 * (vr * vr + vt * vt) - mu / r
    h = r * vt
    e = math.sqrt(max(0.0, 1 + 2 * E * h * h / (mu * mu)))
    if E >= 0:
        return None, None, e
    a = -mu / (2 * E)
    return a * (1 + e) - B["R"], a * (1 - e) - B["R"], e


def simulate_ascent(
    step: Callable[[dict, dict], dict],
    veh: Vehicle,
    *,
    lat_deg: float,
    azimuth_deg: float,
    elevation_m: float = 0.0,
    payload_t: float = 0.0,
    wind_shear_ms: float = 0.0,
    target_alt_m: float = 220_000.0,
    max_t: float = 2400.0,
    trace_every: float = 5.0,
) -> FlightResult:
    B = EARTH
    R, mu, dt = B["R"], B["mu"], 0.5
    v_rot = 465.1 * math.cos(math.radians(lat_deg)) * math.sin(math.radians(azimuth_deg))
    fuel = [s.prop_t for s in veh.stages]
    stage_idx = 0
    fairing = veh.fairing_t > 0
    max_q = veh.max_q
    r, th, vr, vt = R, 0.0, 0.0, v_rot
    mem: dict[str, Any] = {}
    res = FlightResult("timeout", "", 0.0)
    tgt = max(target_alt_m, B["atm_top"] + 35_000.0)
    min_peri = B["atm_top"] + 35_000.0
    t = 0.0
    last_trace = -1e9
    cleared_pad = False

    def mass() -> float:
        m = payload_t + (veh.fairing_t if fairing else 0.0)
        for i in range(stage_idx, len(veh.stages)):
            m += veh.stages[i].dry_t + fuel[i]
        return m * 1000.0

    def aero(r_, vr_, vt_, pitch_rad):
        h_asl = max(0.0, r_ - R) + max(0.0, elevation_m)
        rho, p, a_s = _atmo(h_asl)
        v_air_t = vt_ - v_rot * (r_ / R) - _wind(h_asl, wind_shear_ms)
        v_air = math.hypot(vr_, v_air_t)
        mach = v_air / a_s
        q = 0.5 * rho * v_air * v_air
        if fairing and veh.fairing_d > 0:
            A = math.pi * (max(1.0, veh.fairing_d) / 2) ** 2
            f = min(12.0, max(1.5, veh.fairing_l / veh.fairing_d))
        else:
            A, f = 16.0, 2.8
        cd = min(0.34, max(0.14, 0.34 / math.sqrt(f)))
        cd += 0.28 * math.exp(-(((mach - 1.05) / 0.32) ** 2))
        if mach > 1.25:
            cd += 0.13 / math.sqrt(max(0.3, mach * mach - 0.85))
        cd *= 1.0 if fairing else 2.75
        D = q * cd * A
        Dr = -D * vr_ / v_air if v_air > 1e-6 else 0.0
        Dt = -D * v_air_t / v_air if v_air > 1e-6 else 0.0
        fpa = math.atan2(vr_, v_air_t) if v_air > 15.0 else math.pi / 2
        aoa = min(math.pi, abs(pitch_rad - fpa)) if v_air > 40.0 else 0.0
        heat = B["k_sg"] * math.sqrt(rho / 1.5) * v_air ** 3 if not fairing else 0.0
        return dict(rho=rho, p=p, v_air=v_air, v_air_t=v_air_t, mach=mach, q=q, Dr=Dr, Dt=Dt, aoa=aoa,
                    heat=heat, h_asl=h_asl)

    def thrust(p_amb: float, throttle: float, active: int) -> tuple[float, float]:
        if stage_idx >= len(veh.stages) or fuel[stage_idx] <= 0 or throttle < 0.01:
            return 0.0, 0.0
        s = veh.stages[stage_idx]
        loss = min(0.72, max(0.0, (p_amb / 101_325.0) * (0.045 + 0.0072 * s.eps)))
        eta = max(0.20, 1.0 - loss)
        F = s.engines * s.thrust_kn * 1000.0 * eta * min(1.0, max(0.32, throttle)) * (active / s.engines)
        mdot = F / (s.isp_vac * eta * G0)
        return F, mdot

    while t < max_t:
        a0 = aero(r, vr, vt, 0.0)
        apo, peri, ecc = orbit_elems(r, vr, vt)
        s = veh.stages[stage_idx] if stage_idx < len(veh.stages) else None
        p_amb = a0["p"]
        if s:
            loss = min(0.72, max(0.0, (p_amb / 101_325.0) * (0.045 + 0.0072 * s.eps)))
            eta = max(0.20, 1.0 - loss)
            max_thrust_kn = s.engines * s.thrust_kn * eta
        else:
            eta, max_thrust_kn = 1.0, 0.0
        telem = {
            "phase": "ascent", "body_id": "earth", "t": t, "alt_m": r - R, "r_m": r, "body_radius_m": R,
            "body_mu_m3_s2": mu, "body_g_ms2": G0, "gravity_ms2": G0, "local_g_ms2": mu / (r * r),
            "rot_vel_ms": v_rot, "escape_vel_ms": math.sqrt(2 * mu / r), "target_alt_m": tgt,
            "downrange_m": th * R, "v_radial_ms": vr, "v_tangential_ms": vt,
            "v_rel_tangential_ms": a0["v_air_t"], "v_surface_ms": math.hypot(vr, vt - v_rot * r / R),
            "v_air_ms": a0["v_air"], "wind_shear_ms": wind_shear_ms, "orbital_speed_ms": math.hypot(vr, vt),
            "speed_ms": math.hypot(vr, vt), "mach": a0["mach"], "dyn_pressure_pa": a0["q"],
            "max_q_limit_pa": max_q, "atm_pressure_pa": p_amb, "heat_flux_wm2": a0["heat"],
            "mass_t": mass() / 1000.0, "stage_idx": stage_idx,
            "stage_fuel_t": fuel[stage_idx] if s else 0.0, "engine_count": s.engines if s else 0,
            "single_engine_thrust_kn": (s.thrust_kn * eta) if s else 0.0, "min_throttle": 0.32,
            "max_thrust_kn": max_thrust_kn, "isp_eff_s": (s.isp_vac * eta) if s else 0.0,
            "nozzle_eps": s.eps if s else 0.0, "fairing_attached": fairing,
        }
        cmd = step(telem, mem) or {}
        throttle = float(cmd.get("throttle", 0.0))
        if 0.0 < throttle < 0.32:
            throttle = 0.32
        pitch = math.radians(max(-90.0, min(90.0, float(cmd.get("pitch_deg", 90.0)))))
        active = int(cmd.get("active_engines", s.engines if s else 1))

        if cmd.get("fairing_jettison") and fairing:
            fairing = False
            res.events.append(f"T+{t:.1f}s fairing jettison at {(r - R) / 1000:.1f} km")
            if a0["h_asl"] < B["atm_top"]:
                max_q = 14_000.0
        if cmd.get("stage_sep") and stage_idx < len(veh.stages) - 1:
            res.events.append(f"T+{t:.1f}s stage {stage_idx + 1} sep, {fuel[stage_idx]:.1f} t left, "
                              f"alt {(r - R) / 1000:.1f} km, v {math.hypot(vr, vt):.0f} m/s")
            stage_idx += 1
            continue  # re-evaluate with new stage at same t

        # SECO / insertion check (explicit throttle 0 required)
        if throttle < 0.01 and peri is not None and t > 10:
            if peri >= min_peri and ecc < 0.22 and apo < 4 * tgt:
                res.outcome = "success"
                res.diagnostic = f"Orbit achieved at T+{t:.1f}s: {peri / 1000:.1f} x {apo / 1000:.1f} km"
                break

        # RK4 with commands held over the step; state = (r, th, vr, vt, m)
        def deriv(st):
            r_, th_, vr_, vt_, m_ = st
            a = aero(r_, vr_, vt_, pitch)
            F, mdot = thrust(a["p"], throttle, active)
            Fr, Ft = F * math.sin(pitch), F * math.cos(pitch)
            return (vr_, vt_ / r_ - v_rot / R,
                    (Fr + a["Dr"]) / m_ - mu / (r_ * r_) + vt_ * vt_ / r_,
                    (Ft + a["Dt"]) / m_ - (vr_ * vt_) / r_, -mdot), F, a

        m0 = mass()
        st0 = (r, th, vr, vt, m0)
        k1, F1, a1 = deriv(st0)
        k2, _, _ = deriv(tuple(x + 0.5 * dt * k for x, k in zip(st0, k1)))
        k3, _, _ = deriv(tuple(x + 0.5 * dt * k for x, k in zip(st0, k2)))
        k4, _, _ = deriv(tuple(x + dt * k for x, k in zip(st0, k3)))
        new = tuple(x + dt / 6 * (p + 2 * q + 2 * w + z) for x, p, q, w, z in zip(st0, k1, k2, k3, k4))
        r, th, vr, vt, m1 = new
        if s and F1 > 0:
            fuel[stage_idx] = max(0.0, fuel[stage_idx] - (m0 - m1) / 1000.0)

        # envelope checks
        g_load = math.hypot(F1 + 0.0, a1["Dr"] + a1["Dt"]) / (m0 * G0)
        res.peak_q = max(res.peak_q, a1["q"])
        res.peak_g = max(res.peak_g, g_load)
        t += dt
        if r - R > 50:
            cleared_pad = True
        fail = None
        if a1["q"] > max_q:
            fail = f"rud_max_q: {a1['q']:.0f} Pa > {max_q:.0f}"
        elif a1["q"] > 5000 and a1["q"] * math.sin(a1["aoa"]) > 0.30 * max_q:
            fail = f"rud_aero_aoa: Q*sin(aoa)={a1['q'] * math.sin(a1['aoa']):.0f} (aoa {math.degrees(a1['aoa']):.1f} deg)"
        elif not fairing and a1["heat"] > 280_000:
            fail = f"rud_heating: {a1['heat']:.0f} W/m2"
        elif g_load > 13.0:
            fail = f"rud_overload: {g_load:.1f} g"
        elif r < R - 1 or (cleared_pad and r - R < 0):
            fail = "impact"
        if fail:
            res.outcome, res.diagnostic = "rud", f"T+{t:.1f}s {fail}"
            break
        if t - last_trace >= trace_every:
            last_trace = t
            res.trace.append(dict(t=t, alt_km=(r - R) / 1000, vr=vr, vt=vt, q=a1["q"], mach=a1["mach"],
                                  pitch=math.degrees(pitch), thr=throttle, stage=stage_idx, mass_t=m1 / 1000,
                                  apo_km=(apo or 0) / 1000, peri_km=(peri or -R) / 1000))
    else:
        res.diagnostic = f"no insertion by T+{max_t:.0f}s"
    apo, peri, ecc = orbit_elems(r, vr, vt)
    res.t = t
    res.apo_km = apo / 1000 if apo is not None else None
    res.peri_km = peri / 1000 if peri is not None else None
    res.ecc = ecc
    res.fuel_left_t = [round(f, 2) for f in fuel]
    return res
