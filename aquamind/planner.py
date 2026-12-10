"""24-hour solar-aware lookahead planner (linear programme).

The hourly router decides one hour at a time: treat greywater as soon as it arrives, then route it.
The lookahead planner solves the WHOLE next 24 hours at once using the forecast of greywater inflow,
demand, treated-water quality and rooftop solar. Knowing when the sun will shine, it can hold
greywater in the buffer tank overnight and treat it when solar power is free, while still meeting
the same reuse demand.

Decision variables per hour h:
  T_h  greywater treated (L)          x_c,h x_f,h x_i,h  routed to cooling / flushing / irrigation (L)
  G_h  greywater buffer level (L)     R_h  treated tank level (L)
  O_h  buffer overflow to sewer (L)   g_h  grid electricity for treatment (kWh)

All figures are SIMULATED; the treatment energy intensity and solar share are planning assumptions.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.optimize import linprog

from aquamind.config import (
    ELECTRICITY_TARIFF_AED_PER_KWH,
    GREYWATER_BUFFER_CAPACITY_L,
    QUALITY_THRESHOLDS_NTU,
    TREATED_TANK_CAPACITY_L,
)

TREAT_CAPACITY_LPH = 3200.0
TREAT_ENERGY_KWH_PER_M3 = 0.8     # pumps, circulation, UV, softening (indicative)
DEFAULT_SOLAR_SHARE = 0.30        # share of rooftop PV output available to the water plant
STORED_WATER_VALUE = 0.9          # end-of-day treated water valued at 90% of tariff (no end-of-horizon dumping)
STORED_GREY_VALUE = 0.85


def _day_inputs(hourly: pd.DataFrame, day_index: int) -> tuple[pd.DataFrame, float, float]:
    start = hourly["timestamp"].iloc[0].normalize() + pd.Timedelta(days=day_index)
    d = hourly[(hourly["timestamp"] >= start) & (hourly["timestamp"] < start + pd.Timedelta(hours=24))].reset_index(drop=True)
    prev = hourly[hourly["timestamp"] < start]
    g0 = float(prev["gw_tank_l"].iloc[-1]) if len(prev) else 6500.0
    r0 = float(prev["treated_tank_l"].iloc[-1]) if len(prev) else 12000.0
    return d, g0, r0


def _demands(d: pd.DataFrame) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    turb = d["opt_treated_turbidity_ntu"].to_numpy()
    cool = d["cooling_tower_demand"].to_numpy() * 0.45 * (turb <= QUALITY_THRESHOLDS_NTU["cooling"])
    flush = d["flushing_demand"].to_numpy() * (turb <= QUALITY_THRESHOLDS_NTU["flushing"])
    irr = d["irrigation_demand"].to_numpy() * (turb <= QUALITY_THRESHOLDS_NTU["irrigation"])
    return cool, flush, irr, turb


def _summarise(name, inflow, treat, xc, xf, xi, gl, rl, over, solar_avail, demand_total, tariff):
    reused = xc + xf + xi
    treat_kwh = treat / 1000.0 * TREAT_ENERGY_KWH_PER_M3
    grid = np.maximum(0.0, treat_kwh - solar_avail)
    mains = np.maximum(0.0, demand_total - reused)
    return {
        "policy": name,
        "hourly": {
            "treated_l": np.round(treat, 0).tolist(), "cooling_l": np.round(xc, 0).tolist(),
            "flushing_l": np.round(xf, 0).tolist(), "irrigation_l": np.round(xi, 0).tolist(),
            "mains_l": np.round(mains, 0).tolist(), "gw_tank_l": np.round(gl, 0).tolist(),
            "treated_tank_l": np.round(rl, 0).tolist(), "overflow_l": np.round(over, 0).tolist(),
            "grid_kwh": np.round(grid, 3).tolist(), "solar_used_kwh": np.round(np.minimum(treat_kwh, solar_avail), 3).tolist(),
        },
        "totals": {
            "reused_l": round(float(reused.sum()), 0),
            "mains_l": round(float(mains.sum()), 0),
            "overflow_l": round(float(over.sum()), 0),
            "treated_l": round(float(treat.sum()), 0),
            "treat_kwh": round(float(treat_kwh.sum()), 2),
            "grid_kwh": round(float(grid.sum()), 2),
            "solar_share_pct": round(float(np.minimum(treat_kwh, solar_avail).sum() / treat_kwh.sum() * 100.0), 1) if treat_kwh.sum() > 0 else 0.0,
            "end_treated_tank_l": round(float(rl[-1]), 0),
            "end_gw_tank_l": round(float(gl[-1]), 0),
            "cost_aed": round(float((mains * tariff / 1000.0).sum() + grid.sum() * ELECTRICITY_TARIFF_AED_PER_KWH), 2),
        },
    }


def myopic_day(d: pd.DataFrame, g0: float, r0: float, solar_share: float) -> dict:
    """Hour-by-hour rule (same as the router): treat as much as possible now, route greedily."""
    cool, flush, irr, _ = _demands(d)
    inflow = d["greywater_litres"].to_numpy()
    n = len(d)
    treat, xc, xf, xi, gl, rl, over = (np.zeros(n) for _ in range(7))
    g, r = g0, r0
    for h in range(n):
        g += inflow[h]
        over[h] = max(0.0, g - GREYWATER_BUFFER_CAPACITY_L)
        g -= over[h]
        t = min(g, TREAT_CAPACITY_LPH, max(0.0, TREATED_TANK_CAPACITY_L - r))
        g -= t; r += t; treat[h] = t
        xc[h] = min(cool[h], r); r -= xc[h]
        xf[h] = min(flush[h], r); r -= xf[h]
        xi[h] = min(irr[h], r); r -= xi[h]
        gl[h], rl[h] = g, r
    demand_total = d["cooling_tower_demand"].to_numpy() * 0.45 + d["flushing_demand"].to_numpy() + d["irrigation_demand"].to_numpy()
    solar_avail = d["solar_kw"].to_numpy() * solar_share
    return _summarise("Hour-by-hour", inflow, treat, xc, xf, xi, gl, rl, over, solar_avail, demand_total,
                      d["water_tariff_aed_per_m3"].to_numpy())


def lookahead_day(d: pd.DataFrame, g0: float, r0: float, solar_share: float) -> dict:
    """Solve the next 24 hours jointly with scipy linprog (HiGHS)."""
    cool, flush, irr, _ = _demands(d)
    inflow = d["greywater_litres"].to_numpy()
    tariff = d["water_tariff_aed_per_m3"].to_numpy() / 1000.0
    solar_avail = d["solar_kw"].to_numpy() * solar_share
    n = len(d)
    # variable blocks: T, xc, xf, xi, G, R, O, g  -> 8 * n
    B = {k: i * n for i, k in enumerate(["T", "xc", "xf", "xi", "G", "R", "O", "g"])}
    nv = 8 * n
    c = np.zeros(nv)
    for h in range(n):
        c[B["xc"] + h] = -(tariff[h] + 2e-6)   # each reused litre avoids a mains litre (+ priority)
        c[B["xf"] + h] = -(tariff[h] + 1e-6)
        c[B["xi"] + h] = -tariff[h]
        c[B["O"] + h] = 1e-4                    # never spill on purpose
        c[B["g"] + h] = ELECTRICITY_TARIFF_AED_PER_KWH
        c[B["T"] + h] = 1e-7 * h                # tie-break: treat earlier when equal
    c[B["R"] + n - 1] -= STORED_WATER_VALUE * tariff[-1]
    c[B["G"] + n - 1] -= STORED_GREY_VALUE * tariff[-1]

    A_eq, b_eq, A_ub, b_ub = [], [], [], []
    for h in range(n):
        # buffer: G_h - G_{h-1} + T_h + O_h = inflow_h
        row = np.zeros(nv); row[B["G"] + h] = 1; row[B["T"] + h] = 1; row[B["O"] + h] = 1
        if h > 0:
            row[B["G"] + h - 1] = -1
        A_eq.append(row); b_eq.append(inflow[h] + (g0 if h == 0 else 0.0))
        # treated: R_h - R_{h-1} - T_h + xc + xf + xi = 0
        row = np.zeros(nv); row[B["R"] + h] = 1; row[B["T"] + h] = -1
        row[B["xc"] + h] = row[B["xf"] + h] = row[B["xi"] + h] = 1
        if h > 0:
            row[B["R"] + h - 1] = -1
        A_eq.append(row); b_eq.append(r0 if h == 0 else 0.0)
        # routed water cannot exceed what is in the tank after this hour's treatment (R_h >= 0 covers it)
        # grid energy: e*T_h/1000 - g_h <= solar_h
        row = np.zeros(nv); row[B["T"] + h] = TREAT_ENERGY_KWH_PER_M3 / 1000.0; row[B["g"] + h] = -1
        A_ub.append(row); b_ub.append(solar_avail[h])
    bounds = []
    for k in ["T", "xc", "xf", "xi", "G", "R", "O", "g"]:
        for h in range(n):
            if k == "T":
                bounds.append((0, TREAT_CAPACITY_LPH))
            elif k == "xc":
                bounds.append((0, cool[h]))
            elif k == "xf":
                bounds.append((0, flush[h]))
            elif k == "xi":
                bounds.append((0, irr[h]))
            elif k == "G":
                bounds.append((0, GREYWATER_BUFFER_CAPACITY_L))
            elif k == "R":
                bounds.append((0, TREATED_TANK_CAPACITY_L))
            else:
                bounds.append((0, None))
    res = linprog(c, A_ub=np.array(A_ub), b_ub=np.array(b_ub), A_eq=np.array(A_eq), b_eq=np.array(b_eq),
                  bounds=bounds, method="highs")
    if not res.success:
        out = myopic_day(d, g0, r0, solar_share)
        out["policy"] = "24-h lookahead (fallback)"
        return out
    x = res.x
    get = lambda k: np.maximum(0.0, x[B[k]:B[k] + n])  # noqa: E731
    demand_total = d["cooling_tower_demand"].to_numpy() * 0.45 + d["flushing_demand"].to_numpy() + d["irrigation_demand"].to_numpy()
    return _summarise("24-h lookahead", inflow, get("T"), get("xc"), get("xf"), get("xi"), get("G"), get("R"), get("O"),
                      solar_avail, demand_total, d["water_tariff_aed_per_m3"].to_numpy())


def plan_day(router_hourly: pd.DataFrame, day_index: int = 83, solar_share: float = DEFAULT_SOLAR_SHARE) -> dict:
    d, g0, r0 = _day_inputs(router_hourly, day_index)
    my = myopic_day(d, g0, r0, solar_share)
    la = lookahead_day(d, g0, r0, solar_share)
    a, b = my["totals"], la["totals"]
    return {
        "day_index": day_index,
        "date": d["timestamp"].iloc[0].strftime("%Y-%m-%d"),
        "solar_share": solar_share,
        "assumptions": {"treat_capacity_lph": TREAT_CAPACITY_LPH, "treat_energy_kwh_m3": TREAT_ENERGY_KWH_PER_M3,
                        "solar_share": solar_share, "buffer_l": GREYWATER_BUFFER_CAPACITY_L, "treated_tank_l": TREATED_TANK_CAPACITY_L},
        "start": {"gw_tank_l": round(g0, 0), "treated_tank_l": round(r0, 0)},
        "forecast": {
            "hour": [t.strftime("%H:%M") for t in d["timestamp"]],
            "greywater_l": np.round(d["greywater_litres"], 0).tolist(),
            "solar_kw": np.round(d["solar_kw"], 1).tolist(),
            "turbidity_ntu": np.round(d["opt_treated_turbidity_ntu"], 2).tolist(),
            "demand_l": np.round(d["cooling_tower_demand"] * 0.45 + d["flushing_demand"] + d["irrigation_demand"], 0).tolist(),
        },
        "myopic": my,
        "lookahead": la,
        "gain": {
            "grid_kwh_saved": round(a["grid_kwh"] - b["grid_kwh"], 2),
            "grid_kwh_saved_pct": round((a["grid_kwh"] - b["grid_kwh"]) / a["grid_kwh"] * 100.0, 1) if a["grid_kwh"] > 0 else 0.0,
            "extra_reused_l": round(b["reused_l"] - a["reused_l"], 0),
            "overflow_avoided_l": round(a["overflow_l"] - b["overflow_l"], 0),
            "solar_share_pts": round(b["solar_share_pct"] - a["solar_share_pct"], 1),
            "cost_saved_aed": round(a["cost_aed"] - b["cost_aed"], 2),
        },
    }


def plan_90_days(router_hourly: pd.DataFrame, solar_share: float = DEFAULT_SOLAR_SHARE) -> dict:
    days = int(len(router_hourly) // 24)
    rows = []
    for di in range(days):
        p = plan_day(router_hourly, di, solar_share)
        rows.append({"day": di, "date": p["date"],
                     "myopic_grid_kwh": p["myopic"]["totals"]["grid_kwh"], "lookahead_grid_kwh": p["lookahead"]["totals"]["grid_kwh"],
                     "myopic_reused_l": p["myopic"]["totals"]["reused_l"], "lookahead_reused_l": p["lookahead"]["totals"]["reused_l"],
                     "myopic_overflow_l": p["myopic"]["totals"]["overflow_l"], "lookahead_overflow_l": p["lookahead"]["totals"]["overflow_l"]})
    df = pd.DataFrame(rows)
    mg, lg = df["myopic_grid_kwh"].sum(), df["lookahead_grid_kwh"].sum()
    return {
        "days": rows,
        "summary": {
            "grid_kwh_myopic": round(float(mg), 1), "grid_kwh_lookahead": round(float(lg), 1),
            "grid_kwh_saved_pct": round(float((mg - lg) / mg * 100.0), 1) if mg > 0 else 0.0,
            "reused_myopic_l": round(float(df["myopic_reused_l"].sum()), 0),
            "reused_lookahead_l": round(float(df["lookahead_reused_l"].sum()), 0),
            "overflow_myopic_l": round(float(df["myopic_overflow_l"].sum()), 0),
            "overflow_lookahead_l": round(float(df["lookahead_overflow_l"].sum()), 0),
            "aed_saved": round(float((mg - lg) * ELECTRICITY_TARIFF_AED_PER_KWH), 2),
        },
    }
