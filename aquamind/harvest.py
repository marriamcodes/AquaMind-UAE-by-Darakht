"""Algae harvest timing.

Algae work best in a density band. Too thin and they take up nutrients slowly; too thick and they
shade each other, so treatment drops. Harvesting removes biomass to bring the density back down.

Fixed schedule (today's practice): harvest every 7 days, whatever the weather.
AI timing: forecast density from the temperature and sunlight forecast, harvest only when it will
leave the band tomorrow, and pick the coolest early-morning hour so the crew and algae avoid the heat.

Daily logistic growth model (indicative, SIMULATED):
  d[t+1] = d[t] + r(T, sun) * d[t] * (1 - d[t] / K)
"""

from __future__ import annotations

import numpy as np
import pandas as pd

BAND_LOW = 1.2          # g/L
BAND_HIGH = 1.8         # g/L
HARVEST_TO = 1.25       # g/L after a harvest
CARRYING_CAPACITY = 2.6
BASE_GROWTH_PER_DAY = 0.16
REACTOR_VOLUME_L = 12000.0
START_DENSITY = 1.35


def growth_rate(temp_c: float, sun_index: float) -> float:
    """Growth per day: best at 24-33 °C, slows in heat above 35 °C, scaled by sunlight."""
    if temp_c <= 33:
        f_t = float(np.clip(0.7 + 0.03 * (temp_c - 23), 0.7, 1.0))
    else:
        f_t = float(np.clip(1.0 - 0.075 * (temp_c - 33), 0.3, 1.0))
    return BASE_GROWTH_PER_DAY * f_t * float(np.clip(sun_index, 0.5, 1.3))


def treatment_efficiency(d: float) -> float:
    """Relative N-removal efficiency, 1.0 at the middle of the band."""
    return float(np.clip(1.0 - ((d - 1.5) / 0.9) ** 2, 0.2, 1.0))


def _daily_weather(algae_hourly: pd.DataFrame, demand: pd.DataFrame) -> pd.DataFrame:
    a = algae_hourly[["timestamp", "temperature_c"]].copy()
    a["date"] = a["timestamp"].dt.normalize()
    s = demand[["timestamp", "solar_kw"]].copy()
    s["date"] = s["timestamp"].dt.normalize()
    day = a.groupby("date")["temperature_c"].mean().to_frame("temp_c").join(s.groupby("date")["solar_kw"].sum().to_frame("solar_kwh"))
    day["sun_index"] = day["solar_kwh"] / day["solar_kwh"].mean()
    morning = a[a["timestamp"].dt.hour.between(6, 9)]  # crew shift starts 06:00
    best = morning.loc[morning.groupby("date")["temperature_c"].idxmin()]
    day = day.join(best.set_index("date")[["timestamp", "temperature_c"]].rename(columns={"timestamp": "best_slot", "temperature_c": "slot_temp_c"}))
    return day.reset_index()


def _simulate(day: pd.DataFrame, policy: str) -> dict:
    d = START_DENSITY
    dens, harvests = [], []
    for i, row in day.iterrows():
        harvest_now = False
        if policy == "fixed":
            harvest_now = (i % 7 == 6) and d > HARVEST_TO
        else:
            r_next = growth_rate(row["temp_c"], row["sun_index"])
            tomorrow = d + r_next * d * (1 - d / CARRYING_CAPACITY)
            harvest_now = tomorrow > BAND_HIGH
        if harvest_now:
            kg = (d - HARVEST_TO) * REACTOR_VOLUME_L / 1000.0
            harvests.append({"date": row["date"].strftime("%Y-%m-%d"),
                             "slot": row["best_slot"].strftime("%H:%M") if policy == "ai" else "09:00",
                             "slot_temp_c": round(float(row["slot_temp_c"]), 1) if policy == "ai" else None,
                             "density_before": round(d, 2), "biomass_kg": round(kg, 1)})
            d = HARVEST_TO
        d = d + growth_rate(row["temp_c"], row["sun_index"]) * d * (1 - d / CARRYING_CAPACITY)
        dens.append(round(d, 3))
    arr = np.array(dens)
    return {
        "density": dens,
        "harvests": harvests,
        "days_in_band_pct": round(float(((arr >= BAND_LOW) & (arr <= BAND_HIGH)).mean() * 100.0), 1),
        "days_too_thick": int((arr > BAND_HIGH).sum()),
        "avg_efficiency_pct": round(float(np.mean([treatment_efficiency(x) for x in arr]) * 100.0), 1),
        "harvest_count": len(harvests),
        "biomass_kg": round(float(sum(h["biomass_kg"] for h in harvests)), 1),
    }


def harvest_plan(algae_hourly: pd.DataFrame, demand: pd.DataFrame) -> dict:
    day = _daily_weather(algae_hourly, demand)
    fixed = _simulate(day, "fixed")
    ai = _simulate(day, "ai")
    # Next 7 days: start from today's AI density, weather = the same weekday last week (simple persistence forecast)
    d = ai["density"][-1]
    last = day.tail(7).reset_index(drop=True)
    fc, rec = [], None
    today = day["date"].iloc[-1]
    for k in range(7):
        w = last.iloc[k]
        r = growth_rate(w["temp_c"], w["sun_index"])
        nxt = d + r * d * (1 - d / CARRYING_CAPACITY)
        date = today + pd.Timedelta(days=k + 1)
        if rec is None and nxt > BAND_HIGH:
            slot = (w["best_slot"] + pd.Timedelta(days=7)).strftime("%H:%M")
            rec = {"date": date.strftime("%Y-%m-%d"), "weekday": date.strftime("%A"), "slot": slot,
                   "slot_temp_c": round(float(w["slot_temp_c"]), 1), "density_before": round(d, 2),
                   "biomass_kg": round((d - HARVEST_TO) * REACTOR_VOLUME_L / 1000.0, 1),
                   "crew": "1 technician, about 1.5 hours"}
            d = HARVEST_TO
            nxt = d + r * d * (1 - d / CARRYING_CAPACITY)
        fc.append({"date": date.strftime("%m-%d"), "density": round(nxt, 3), "temp_c": round(float(w["temp_c"]), 1)})
        d = nxt
    return {
        "band": {"low": BAND_LOW, "high": BAND_HIGH, "harvest_to": HARVEST_TO},
        "now": {"density": ai["density"][-1], "date": today.strftime("%Y-%m-%d")},
        "recommendation": rec,
        "forecast_7d": fc,
        "dates": [x.strftime("%m-%d") for x in day["date"]],
        "temp_c": np.round(day["temp_c"], 1).tolist(),
        "fixed": fixed,
        "ai": ai,
        "assumptions": {"reactor_volume_l": REACTOR_VOLUME_L, "band_g_per_l": [BAND_LOW, BAND_HIGH],
                        "growth": "logistic, slower above 35 °C, scaled by daily sunshine"},
    }
