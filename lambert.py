"""Kepler propagation of catalog nodes + universal-variable Lambert; scans departure tick and tof."""
import json, math, sys
MU = 398600.4418
def rv(oe, t_hours):
    a, e = oe["a"], oe["e"]; T = oe["period_hours"]
    i, O, w = (math.radians(oe[k]) for k in ("inc_deg", "lon_asc_node_deg", "arg_periapsis_deg"))
    M = math.radians(oe["mean_anomaly_0_deg"]) + 2 * math.pi * (t_hours / T)
    E = M
    for _ in range(50): E -= (E - e * math.sin(E) - M) / (1 - e * math.cos(E))
    xp, yp = a * (math.cos(E) - e), a * math.sqrt(1 - e * e) * math.sin(E)
    n = 2 * math.pi / (T * 3600.0); r = a * (1 - e * math.cos(E))
    vxp, vyp = -a * a * n * math.sin(E) / r, a * a * n * math.sqrt(1 - e * e) * math.cos(E) / r
    def rot(x, y):
        cO, sO, ci, si, cw, sw = math.cos(O), math.sin(O), math.cos(i), math.sin(i), math.cos(w), math.sin(w)
        return ((cO * cw - sO * sw * ci) * x + (-cO * sw - sO * cw * ci) * y,
                (sO * cw + cO * sw * ci) * x + (-sO * sw + cO * cw * ci) * y,
                (sw * si) * x + (cw * si) * y)
    return rot(xp, yp), rot(vxp, vyp)
def norm(v): return math.sqrt(sum(c * c for c in v))
def sub(a, b): return tuple(x - y for x, y in zip(a, b))
def stumpff(z):
    if z > 1e-6: s = math.sqrt(z); return (1 - math.cos(s)) / z, (s - math.sin(s)) / s ** 3
    if z < -1e-6: s = math.sqrt(-z); return (math.cosh(s) - 1) / -z, (math.sinh(s) - s) / s ** 3
    return 0.5, 1 / 6
def lambert(r1, r2, tof, long_way):
    R1, R2 = norm(r1), norm(r2)
    cosd = max(-1, min(1, sum(a * b for a, b in zip(r1, r2)) / (R1 * R2)))
    A = (-1 if long_way else 1) * math.sqrt(R1 * R2 * (1 + cosd))
    if abs(A) < 1e-6: return None
    lo, hi = -4 * math.pi ** 2, 4 * math.pi ** 2
    for _ in range(200):
        z = (lo + hi) / 2; C, S = stumpff(z)
        y = R1 + R2 + A * (z * S - 1) / math.sqrt(C)
        if y < 0: lo = z; continue
        x = math.sqrt(y / C); t = (x ** 3 * S + A * math.sqrt(y)) / math.sqrt(MU)
        if t < tof: lo = z
        else: hi = z
    if y < 0: return None
    f, g, gd = 1 - y / R1, A * math.sqrt(y / MU), 1 - y / R2
    v1 = tuple((b - f * a) / g for a, b in zip(r1, r2)); v2 = tuple((gd * b - a) / g for a, b in zip(r1, r2))
    return v1, v2
if __name__ == "__main__":
    cat = json.load(open(sys.argv[1])); src, dst = sys.argv[2], sys.argv[3]; t0, t1 = int(sys.argv[4]), int(sys.argv[5])
    N = {n["id"]: n["orbital_elements"] for n in cat["nodes"] if n.get("orbital_elements")}
    best = []
    for tick in range(t0, t1):
        th = tick * 8.64; r1, v1 = rv(N[src], th)
        for k in range(8, 400):
            tof = k * 0.05; r2, v2 = rv(N[dst], th + tof)
            for lw in (False, True):
                s = lambert(r1, r2, tof * 3600, lw)
                if not s: continue
                d1, d2 = norm(sub(s[0], v1)), norm(sub(v2, s[1]))
                best.append((d1 + d2, tick, round(tof, 2), lw, round(d1, 3), round(d2, 3)))
    best.sort()
    seen = set()
    for b in best:
        if b[1] in seen: continue
        seen.add(b[1]); print(b)
        if len(seen) >= 12: break
