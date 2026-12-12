import math

# Starbound ascent GNC v2. Same guidance as v1, hardened after a live-flight
# KeyError at T+0: every telemetry field is read ONCE at the top of step() with
# telem.get(key, default); helpers receive plain numbers, never the telem dict.

TGT_ALT = 230000.0
PERI_MIN = 175000.0
KICK_V = 60.0
KICK_DEG = 4.0
PITCH_END_ALT = 90000.0
PITCH_END_DEG = 20.0
PITCH_EXP = 0.4
Q_FRAC = 0.70
S1_RESERVE_T = 0.0


def orbit(mu, r, vr, vt, rb):
    en = 0.5 * (vr * vr + vt * vt) - mu / r
    h = r * vt
    e = sqrt(max(0.0, 1.0 + 2.0 * en * h * h / (mu * mu)))
    if en >= 0.0:
        return [1e12, 1e12, e]
    a = -mu / (2.0 * en)
    return [a * (1.0 + e) - rb, a * (1.0 - e) - rb, e]


def step(telem, mem):
    mu = telem.get("body_mu_m3_s2", 3.986004418e14)
    rb = telem.get("body_radius_m", 6371000.0)
    r = telem.get("r_m", rb)
    alt = telem.get("alt_m", r - rb)
    vr = telem.get("v_radial_ms", 0.0)
    vt = telem.get("v_tangential_ms", 0.0)
    vat = telem.get("v_rel_tangential_ms", 0.0)
    vair = telem.get("v_air_ms", 0.0)
    q = telem.get("dyn_pressure_pa", 0.0)
    qmax = telem.get("max_q_limit_pa", 52000.0)
    stage = telem.get("stage_idx", 0)
    fuel = telem.get("stage_fuel_t", 1.0)
    fairing = telem.get("fairing_attached", False)
    fmax = telem.get("max_thrust_kn", 0.0)
    mass = telem.get("mass_t", 1.0)
    if r < 1.0:
        r = rb
    if qmax < 1.0:
        qmax = 52000.0

    el = orbit(mu, r, vr, vt, rb)
    peri = el[1]
    cmd = {"throttle": 1.0, "pitch_deg": 90.0}

    if mem.get("seco", False):
        cmd["throttle"] = 0.0
        return cmd

    if stage == 0:
        if fuel <= S1_RESERVE_T + 0.05:
            cmd["throttle"] = 0.0
            cmd["stage_sep"] = True
            return cmd
        if vair < KICK_V:
            pitch = 90.0
        else:
            frac = clamp(alt / PITCH_END_ALT, 0.0, 1.0)
            sched = 90.0 - (90.0 - PITCH_END_DEG) * pow(frac, PITCH_EXP)
            pitch = min(sched, 90.0 - KICK_DEG)
        thr = 1.0
        if q > Q_FRAC * qmax:
            thr = clamp(1.0 - (q - Q_FRAC * qmax) / (0.15 * qmax), 0.32, 1.0)
        cmd["throttle"] = thr
        cmd["pitch_deg"] = pitch
        return cmd

    if fairing and alt > 112000.0:
        cmd["fairing_jettison"] = True

    if peri >= PERI_MIN and el[2] < 0.1:
        mem["seco"] = True
        cmd["throttle"] = 0.0
        return cmd

    g_eff = mu / (r * r) - vt * vt / r
    vr_des = clamp((TGT_ALT - alt) / 60.0, -150.0, 400.0)
    ar_des = (vr_des - vr) / 15.0 + g_eff
    F = fmax * 1000.0
    m = mass * 1000.0
    if F <= 0.0:
        cmd["pitch_deg"] = 0.0
        return cmd
    s = clamp(ar_des * m / F, -0.17, 0.7)
    cmd["pitch_deg"] = degrees(asin(s))
    vcirc = sqrt(mu / r)
    if vcirc - vt < 150.0:
        cmd["throttle"] = 0.4
    return cmd
