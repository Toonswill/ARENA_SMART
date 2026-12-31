"""Smallest PV array and inverter for the combined house system (one design day)."""
import numpy as np
from scipy.optimize import linprog

H = np.arange(24)


def sun_shape():
    """Share of the day's solar in each hour (06:30 to 18:30)."""
    s = np.maximum(0, np.sin(np.pi * (H + 0.5 - 6.5) / 12))
    s[(H + 0.5 < 6.5) | (H + 0.5 > 18.5)] = 0
    return s / s.sum()


def solve(*, panel_kw, psh, pr, heater_kw, water_kwh, extra_kwh, charge_kwh,
          charge_kw, daytime_kwh, backup_kw, margin, dc_ac=1.3):
    ess = np.where((H >= 8) & (H < 17), daytime_kwh / 9, 0.0)
    zero, one, eye = np.zeros(24), np.ones(24), np.eye(24)
    A_eq, b_eq = [np.r_[zero, one]], [charge_kwh]
    bounds = [(0, heater_kw)] * 24 + [(0, charge_kw)] * 24
    heat_total = np.r_[one, zero]
    for n in range(1, 101):                       # fewest panels first
        pv = n * panel_kw * psh * pr * sun_shape()
        if (ess > pv + 1e-9).any():
            continue
        A = np.vstack([np.hstack([eye, eye]), -heat_total, heat_total])
        b = np.r_[pv - ess, -water_kwh, water_kwh + extra_kwh]
        fit = linprog(-np.ones(48), A_ub=A, b_ub=b, A_eq=A_eq, b_eq=b_eq, bounds=bounds)
        if not fit.success:
            continue
        # Keep that energy use, and flatten the peak the inverter must carry
        used = -fit.fun
        A2 = np.vstack([np.hstack([A, np.zeros((len(b), 1))]),
                        np.hstack([eye, eye, -np.ones((24, 1))]),
                        np.r_[-np.ones(48), 0]])
        b2 = np.r_[b, -ess, -(used - 1e-6)]
        low = linprog(np.r_[np.zeros(48), 1], A_ub=A2, b_ub=b2,
                      A_eq=[np.r_[A_eq[0], 0]], b_eq=b_eq, bounds=bounds + [(0, None)])
        if not low.success:
            continue
        heat, charge = low.x[:24], low.x[24:48]
        load = heat + charge + ess
        # Inverter must carry the solar day, any backup load, one heater,
        # and accept the array on its DC side
        need = max(load.max() * (1 + margin), backup_kw * (1 + margin),
                   heater_kw * (1 + margin), n * panel_kw / dc_ac)
        return dict(panels=n, inverter_need=need, pv=pv, heat=heat, charge=charge,
                    essential=ess, utilisation=load.sum() / pv.sum(),
                    extra=heat.sum() - water_kwh)
    return None