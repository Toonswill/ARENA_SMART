"""ARENA 3-tier deferrable load dispatcher (virtual storage). 5-minute steps."""
import numpy as np

DT_MIN = 5
STEPS = 24 * 60 // DT_MIN


def dispatch(pv, draw, t_amb, *, breaker_kw=30.0, heater_kw=1.5, litres=200,
             ua=2.5, t_min=40.0, t_max=65.0, t_start=50.0,
             hygiene=False, hygiene_temp=60.0, hygiene_hour=15,
             pump_kw=2.2, pump_m3h=8.0, tank_m3=20.0, demand_m3=10.0,
             level_start=0.6, level_full=0.95, level_low=0.3,
             pump_rest_min=10, tier3=()):
    """pv: kW per step. draw: kW of heat per flat per hour, shape (flats, 24).
    tier3: dicts with name, kW, run_min, cool_min, kWh, in priority order."""
    n = len(draw)
    cap = litres * 4186 / 3.6e6                      # kWh per degC
    h = DT_MIN / 60
    T = np.full(n, float(t_start))
    done = np.full(n, not hygiene)
    level, filling, rest = level_start, False, 0
    jobs = [dict(j, left=j["kWh"], run=0, cool=0) for j in tier3]
    # Daily water use, weighted to morning and evening
    w = np.ones(24); w[6:9] = 5; w[18:21] = 4
    water = demand_m3 * w / w.sum()                  # m3 in each hour

    keys = ["pv", "tier1", "forced", "tier2", "tier3", "grid", "unused",
            "level", "t_min", "t_mean", "over"]
    log = {k: np.zeros(STEPS) for k in keys}

    for s in range(STEPS):
        hr = s * DT_MIN // 60
        used = 0.0                                   # kW switched on so far

        # 0. Protections first. These may use grid power.
        need = (T < t_min) | (~done & (hr >= hygiene_hour))
        on = np.zeros(n, bool)
        for i in np.argsort(T):                      # coldest first
            if need[i] and used + heater_kw <= breaker_kw:
                on[i] = True
                used += heater_kw
        forced = used
        low_fill = level < level_low or (filling and level < level_low + 0.1)
        pump_on = low_fill and used + pump_kw <= breaker_kw
        if pump_on:
            used += pump_kw

        # 1. Tier 1: water heaters soak up PV, coldest tank first
        tier1 = 0.0
        for i in np.argsort(T):
            if (not on[i] and T[i] < t_max - 0.5
                    and used + heater_kw <= min(pv[s], breaker_kw)):
                on[i] = True
                used += heater_kw
                tier1 += heater_kw

        # 2. Tier 2: pump, only on spare PV and below the full mark
        if (not pump_on and rest == 0 and level < level_full
                and used + pump_kw <= min(pv[s], breaker_kw)):
            pump_on = True
            used += pump_kw
        if filling and not pump_on:
            rest = pump_rest_min                     # protect against rapid restarts
        elif rest:
            rest -= DT_MIN
        filling = pump_on

        # 3. Tier 3: start on surplus, then hold for the minimum run time
        t3 = 0.0
        for j in jobs:
            running = j["run"] > 0
            holding = running and j["run"] < j["run_min"]
            limit = breaker_kw if holding else min(pv[s], breaker_kw)
            start_ok = running or (j["cool"] <= 0 and j["left"] > 0)
            if start_ok and j["left"] > 0 and used + j["kW"] <= limit:
                used += j["kW"]
                t3 += j["kW"]
                j["run"] += DT_MIN
                j["left"] -= j["kW"] * h
            else:
                if running:
                    j["cool"] = j["cool_min"]
                j["run"] = 0
                j["cool"] -= DT_MIN

        # Physics
        T += (on * heater_kw - draw[:, hr] - ua / 1000 * (T - t_amb[hr])) * h / cap
        T = np.minimum(T, t_max)                     # mechanical thermostat
        done |= T >= hygiene_temp
        level += (pump_m3h * h * pump_on - water[hr] * h) / tank_m3
        level = min(max(level, 0.0), 1.0)

        row = dict(pv=pv[s], tier1=tier1, forced=forced, tier2=pump_kw * pump_on,
                   tier3=t3, grid=max(0.0, used - pv[s]),
                   unused=max(0.0, pv[s] - used), level=100 * level,
                   t_min=T.min(), t_mean=T.mean(), over=used > breaker_kw + 1e-9)
        for k in keys:
            log[k][s] = row[k]

    log["hygiene_missed"] = int((~done).sum())
    log["job_kwh"] = {j["name"]: j["kWh"] - j["left"] for j in jobs}
    return log