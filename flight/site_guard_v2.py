def step_site(telem, mem):
    t = telem.get("bus_temp_k", 290.0)
    risk = telem.get("collision_risk_pct", 0.0)
    duty = 1.0
    if t > 330.0:
        duty = 0.7
    if t > 345.0:
        duty = 0.4
    if t > 365.0:
        duty = 0.0
    loop = "dual"
    a = telem.get("loop_a_kpa", 250.0)
    b = telem.get("loop_b_kpa", 250.0)
    code = telem.get("anomaly_code", "")
    if (a < 200.0 or code == "coolant_loop") and b >= 120.0:
        loop = "loop_b"
    if b < 120.0 and a >= 120.0:
        loop = "loop_a"
    out = {
        "enabled": True,
        "duty_cycle": duty,
        "coolant_loop": loop,
        "auto_repair": True,
        "repair_kw": 20.0,
        "evade_conjunction": risk > 0.5 or telem.get("in_conjunction", False),
        "edac_scrub": telem.get("edac_seu_count", 0) > 2,
        "avionics_power_cycle": telem.get("sel_latched", False),
    }
    if telem.get("solar_dust_coat", 0.0) > 0.15:
        out["eds_dust_sweep_kw"] = 10.0
    return out
