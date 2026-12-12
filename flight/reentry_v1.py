def step(telem, mem):
    vr = telem.get("v_radial_ms", 0.0)
    g = telem.get("g_load", 0.0)
    alt = telem.get("alt_m", 0.0)
    aoa = 30.0
    bank = 0.0
    if vr > 5.0 and alt > 60000.0:
        bank = 180.0
    if g > 6.0:
        aoa = 30.0
        bank = 0.0
    return {"aoa_cmd_deg": aoa, "bank_deg": bank, "throttle": 0.0}
