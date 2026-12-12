def step_site(telem, mem):
    cmd = {"enabled": True, "duty_cycle": 1.0, "priority": 1, "heater_kw": 0.0, "cryocooler_kw": 0.0,
           "coolant_loop": "dual", "edac_scrub": telem["edac_seu_count"] > 0,
           "evade_conjunction": telem["collision_risk_pct"] > 1.2,
           "auto_repair": telem["health"] < 0.97 and telem["repair_parts_needed_t"] > 0.0}
    if telem["sel_latched"]:
        cmd["avionics_power_cycle"] = True
        cmd["duty_cycle"] = 0.0
        return cmd
    a = telem["loop_a_kpa"]
    b = telem["loop_b_kpa"]
    if a < 215.0 or b < 215.0:
        cmd["coolant_loop"] = 1 if a > b else 2
    batt = telem["battery_pct"]
    if telem["flare_active"]:
        cmd["duty_cycle"] = 0.5
    if batt < 0.20:
        cmd["duty_cycle"] = min(cmd["duty_cycle"], 0.4)
    if batt < 0.10:
        cmd["duty_cycle"] = min(cmd["duty_cycle"], 0.15)
    t = telem["bus_temp_k"]
    if t < 248.0:
        cmd["heater_kw"] = clamp((252.0 - t) * 3.5, 5.0, 60.0)
        cmd["coolant_loop"] = "stowed"
    elif t > 322.0:
        cmd["duty_cycle"] = min(cmd["duty_cycle"], clamp(1.0 - (t - 322.0) * 0.05, 0.0, 1.0))
    return cmd
