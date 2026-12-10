"""Step 1: Realistic 90-day UAE building & district water/algae/demand simulator."""

from __future__ import annotations

import numpy as np
import pandas as pd

from aquamind.config import (
    DATA_DIR,
    ELECTRICITY_TARIFF_AED_PER_KWH,
    PRIMARY_BUILDING_ID,
    SIM_DAYS,
    SIM_START,
    WATER_TARIFF_AED_PER_M3,
)


LEAK_EVENTS = [
    # (start_day, duration_hours, leak_type, peak_rate_lpm)
    (15.05, 42.0, "small_trickle", 2.15),
    (28.58, 7.5, "burst", 24.5),
    (36.00, 312.0, "slow_drift", 4.6),   # 13-day gradual rise
    (56.10, 34.0, "small_trickle", 1.85),
    (69.40, 5.5, "burst", 31.0),
    (77.05, 56.0, "small_trickle", 2.55),
]


def _diurnal_usage_curve(hour_float: np.ndarray, is_weekend: np.ndarray) -> np.ndarray:
    """Normalized building indoor water use curve with morning & evening peaks, near-zero 2-4am."""
    # Weekend shifts morning peak ~1.5h later (UAE Fri/Sat or Sat/Sun weekend)
    morning_center = np.where(is_weekend, 8.8, 7.4)
    morning = 0.92 * np.exp(-0.5 * ((hour_float - morning_center) / 1.35) ** 2)
    midday = 0.34 * np.exp(-0.5 * ((hour_float - 13.3) / 2.2) ** 2)
    evening = 1.05 * np.exp(-0.5 * ((hour_float - 20.0) / 1.75) ** 2)
    # Near-zero floor between 02:00 and 04:00 (0.0015 * scale -> ~0.12 L/min)
    night_floor = 0.0014 + 0.012 * np.exp(-0.5 * ((hour_float - 0.5) / 1.1) ** 2)
    curve = night_floor + morning + midday + evening
    # Suppress slightly at 02:00 - 04:30 so baseline is genuinely < 0.2 L/min
    deep_night_mask = np.exp(-0.5 * ((hour_float - 3.0) / 0.85) ** 2)
    curve = curve * (1.0 - 0.65 * deep_night_mask)
    return curve


def _generate_hourly_weather_and_demand(rng: np.random.Generator) -> pd.DataFrame:
    """Generate 90 days of hourly UAE weather, solar, and end-use demands."""
    n_hours = SIM_DAYS * 24
    ts = pd.date_range(SIM_START, periods=n_hours, freq="1h")
    hours = ts.hour.to_numpy() + ts.minute.to_numpy() / 60.0
    days = np.arange(n_hours) / 24.0
    is_weekend = np.asarray(ts.day_of_week.isin([5, 6]))

    # UAE Sep 10 -> Dec 9 seasonal cooling trend: Sep avg 36C -> Dec avg 24C
    seasonal_mean_temp = 36.2 - 12.2 * (days / SIM_DAYS)
    diurnal_temp = 5.4 * np.sin(2 * np.pi * (hours - 9.0) / 24.0)
    weather_wave = 1.8 * np.sin(2 * np.pi * days / 11.5) + rng.normal(0, 0.7, n_hours)
    outdoor_temp = np.clip(seasonal_mean_temp + diurnal_temp + weather_wave, 18.0, 45.5)

    # Humidity: inversely related to afternoon heat, higher on coastal humid spells
    coastal_spell = np.clip(0.5 + 0.5 * np.sin(2 * np.pi * days / 9.0), 0, 1)
    humidity = np.clip(
        52.0 - 1.4 * (outdoor_temp - 30.0) + 16.0 * coastal_spell + rng.normal(0, 4.0, n_hours),
        20.0,
        92.0,
    )

    # Weather labels
    weather = np.full(n_hours, "Clear/Sunny", dtype=object)
    weather[(humidity > 72) & (outdoor_temp < 34)] = "Humid Coastal"
    dust_mask = rng.random(n_hours) < 0.08
    weather[dust_mask] = "Dusty Haze"
    cloudy_mask = (days > 65) & (rng.random(n_hours) < 0.14)
    weather[cloudy_mask] = "Partly Cloudy"

    # Rooftop solar PV output (50 kW peak array)
    solar_elevation = np.maximum(0.0, np.sin(np.pi * (hours - 6.0) / 12.0))
    solar_elevation[(hours < 6.0) | (hours > 18.0)] = 0.0
    cloud_factor = np.where(
        weather == "Partly Cloudy", 0.62, np.where(weather == "Dusty Haze", 0.78, 1.0)
    )
    solar_kw = np.round(50.0 * (solar_elevation ** 1.25) * cloud_factor * rng.uniform(0.95, 1.03, n_hours), 2)

    # End-use demands (Litres / hour) for 120-unit building + landscaping
    # 1. Irrigation: dawn (5-7) & dusk (18-20), scaled by heat & dryness
    dawn = np.exp(-0.5 * ((hours - 5.8) / 0.9) ** 2)
    dusk = np.exp(-0.5 * ((hours - 18.8) / 0.9) ** 2)
    heat_arid_mult = np.clip((outdoor_temp - 15.0) / 20.0, 0.5, 1.6) * (1.15 - 0.0035 * humidity)
    irrigation_demand = np.round(
        np.maximum(0.0, 1350.0 * (dawn + 0.85 * dusk) * heat_arid_mult + rng.normal(0, 60.0, n_hours)),
        1,
    )
    irrigation_demand[weather == "Partly Cloudy"] *= 0.85

    # 2. Cooling tower makeup water: rises sharply with outdoor temp & midday sun
    cooling_base = 220.0 + 42.0 * np.maximum(0.0, outdoor_temp - 21.0) ** 1.18
    cooling_diurnal = 0.65 + 0.55 * np.maximum(0.0, np.sin(np.pi * (hours - 7.0) / 15.0))
    cooling_tower_demand = np.round(
        np.maximum(120.0, cooling_base * cooling_diurnal + rng.normal(0, 45.0, n_hours)), 1
    )

    # 3. Toilet flushing: ~28% of indoor residential water demand
    diurnal = _diurnal_usage_curve(hours, is_weekend)
    flushing_demand = np.round(
        np.maximum(20.0, 1080.0 * diurnal + rng.normal(0, 40.0, n_hours)), 1
    )

    return pd.DataFrame(
        {
            "timestamp": ts,
            "irrigation_demand": irrigation_demand,
            "cooling_tower_demand": cooling_tower_demand,
            "flushing_demand": flushing_demand,
            "outdoor_temp": np.round(outdoor_temp, 2),
            "humidity": np.round(humidity, 1),
            "weather": weather,
            "solar_kw": solar_kw,
            "water_tariff_aed_per_m3": WATER_TARIFF_AED_PER_M3,
            "electricity_tariff_aed_per_kwh": ELECTRICITY_TARIFF_AED_PER_KWH,
        }
    )


def _generate_mains_flow(
    rng: np.random.Generator, demand_df: pd.DataFrame
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Generate 1-minute mains flow data (129,600 rows) + hourly ground truth."""
    n_mins = SIM_DAYS * 1440
    ts = pd.date_range(SIM_START, periods=n_mins, freq="1min")
    hours = ts.hour.to_numpy() + ts.minute.to_numpy() / 60.0
    days = np.arange(n_mins) / 1440.0
    is_weekend = np.asarray(ts.day_of_week.isin([5, 6]))

    # Smooth occupancy wave per day (0.78 to 1.05) + occasional late-night activity
    occ_day_factor = 0.92 + 0.08 * np.sin(2 * np.pi * days / 7.0) + 0.04 * np.cos(2 * np.pi * days / 19.0)
    diurnal = _diurnal_usage_curve(hours, is_weekend)

    # Scale so avg indoor flow is ~45 L/min (~65 m3/day) and 2-4am baseline is ~0.09 - 0.16 L/min
    base_flow = 62.0 * diurnal * occ_day_factor

    # Realistic minute-to-minute stochasticity (proportional to flow so night stays < 0.2 L/min)
    noise = rng.normal(0.0, 1.0, n_mins) * (0.025 + 0.09 * base_flow)
    # Occasional realistic short toilet flush spike at night (lasts 2 mins, NOT a sustained leak)
    night_flush_mask = ((hours >= 1.5) & (hours <= 4.5)) & (rng.random(n_mins) < 0.0025)
    clean_flow = np.maximum(0.04, base_flow + noise + night_flush_mask * rng.uniform(2.5, 4.5, n_mins))

    # Inject labeled leaks
    leak_rate = np.zeros(n_mins, dtype=float)
    leak_type = np.full(n_mins, "none", dtype=object)
    pressure_drop = np.zeros(n_mins, dtype=float)

    for start_day, dur_hours, ltype, peak_rate in LEAK_EVENTS:
        end_day = start_day + dur_hours / 24.0
        mask = (days >= start_day) & (days < end_day)
        if not np.any(mask):
            continue
        progress = (days[mask] - start_day) / (dur_hours / 24.0)
        if ltype == "small_trickle":
            rate = peak_rate + rng.normal(0, 0.08, np.sum(mask))
            pdrop = 0.04 + 0.01 * rate
        elif ltype == "burst":
            rate = peak_rate * (0.92 + 0.12 * np.sin(progress * np.pi)) + rng.normal(0, 0.6, np.sum(mask))
            pdrop = 0.55 + 0.01 * rate
        elif ltype == "slow_drift":
            rate = 0.25 + (peak_rate - 0.25) * (progress ** 1.15) + rng.normal(0, 0.07, np.sum(mask))
            pdrop = 0.02 + 0.015 * rate
        else:
            rate = np.full(np.sum(mask), peak_rate)
            pdrop = 0.05
        leak_rate[mask] += np.maximum(0.0, rate)
        leak_type[mask] = ltype
        pressure_drop[mask] += pdrop

    is_leak = (leak_rate > 0.0).astype(int)
    observed_flow = np.round(clean_flow + leak_rate, 3)

    # Pressure bar: nominal 3.55 bar, dips slightly with normal high flow and sharply on bursts
    pressure_bar = np.round(
        np.clip(
            3.62 - 0.0032 * clean_flow - pressure_drop + rng.normal(0, 0.025, n_mins),
            1.8,
            4.1,
        ),
        3,
    )

    mains_df = pd.DataFrame(
        {
            "timestamp": ts,
            "flow_litres_per_min": observed_flow,
            "pressure_bar": pressure_bar,
            "building_id": PRIMARY_BUILDING_ID,
            "is_leak": is_leak,
        }
    )

    # Build hourly ground truth using clean_flow + demand_df baseline
    mains_tmp = pd.DataFrame(
        {
            "timestamp": ts,
            "clean_flow": clean_flow,
            "observed_flow": observed_flow,
            "is_leak": is_leak,
            "leak_rate": leak_rate,
            "leak_type": leak_type,
        }
    ).set_index("timestamp")

    hourly_mains = mains_tmp.resample("1h").agg(
        clean_litres=("clean_flow", "sum"),
        observed_litres=("observed_flow", "sum"),
        is_leak=("is_leak", "max"),
        leak_rate_lpm=("leak_rate", "mean"),
        leak_type=("leak_type", lambda s: next((x for x in s if x != "none"), "none")),
    ).reset_index()

    # Baseline bill without AquaMind: building pays for all indoor mains + irrigation + cooling + leaks!
    baseline_total_litres = (
        hourly_mains["observed_litres"].to_numpy()
        + demand_df["irrigation_demand"].to_numpy()
        + demand_df["cooling_tower_demand"].to_numpy() * 0.45  # external makeup portion
    )
    baseline_bill_aed = (baseline_total_litres / 1000.0) * WATER_TARIFF_AED_PER_M3

    ground_truth_df = pd.DataFrame(
        {
            "timestamp": hourly_mains["timestamp"],
            "building_id": PRIMARY_BUILDING_ID,
            "is_leak": hourly_mains["is_leak"].astype(int),
            "leak_type": hourly_mains["leak_type"],
            "leak_rate_lpm": np.round(hourly_mains["leak_rate_lpm"], 3),
            "target_turbidity_ntu": 2.5,
            "baseline_mains_litres": np.round(baseline_total_litres, 2),
            "baseline_bill_aed": np.round(baseline_bill_aed, 4),
        }
    )
    # Keep clean_flow series in-memory via attribute or return for greywater derivation
    mains_df.attrs["clean_flow"] = clean_flow
    return mains_df, ground_truth_df


def _generate_greywater_inflow(
    rng: np.random.Generator, mains_df: pd.DataFrame
) -> pd.DataFrame:
    """Generate 5-minute greywater inflow (60-70% of clean indoor water) + occupancy."""
    clean_flow = mains_df.attrs["clean_flow"]
    tmp = pd.DataFrame(
        {
            "timestamp": mains_df["timestamp"],
            "clean_flow": clean_flow,
        }
    ).set_index("timestamp")
    gw_5m = tmp.resample("5min").sum().reset_index()
    n = len(gw_5m)
    hours = gw_5m["timestamp"].dt.hour.to_numpy() + gw_5m["timestamp"].dt.minute.to_numpy() / 60.0
    is_weekend = np.asarray(gw_5m["timestamp"].dt.day_of_week.isin([5, 6]))

    # 60-70% of indoor clean water becomes recoverable greywater
    recovery_ratio = np.clip(0.65 + 0.025 * np.sin(2 * np.pi * hours / 24.0) + rng.normal(0, 0.015, n), 0.60, 0.70)
    greywater_litres = np.round(gw_5m["clean_flow"].to_numpy() * recovery_ratio, 2)

    # Dominant source by time of day
    sources = np.empty(n, dtype=object)
    for i in range(n):
        h = hours[i]
        if (6 <= h <= 9.5) or (19 <= h <= 23):
            probs = [0.62, 0.14, 0.24]  # shower, laundry, sink
        elif 10 <= h <= 17:
            probs = [0.22, 0.42 if is_weekend[i] else 0.32, 0.36 if is_weekend[i] else 0.46]
        else:
            probs = [0.25, 0.15, 0.60]
        sources[i] = rng.choice(["shower", "laundry", "sink"], p=probs)

    # Occupancy estimate (0.08 - 0.98): higher at night/morning/evening, lower mid-day weekdays
    workday_dip = np.where(is_weekend, 0.14, 0.38) * np.exp(-0.5 * ((hours - 13.0) / 3.0) ** 2)
    occ = np.clip(0.84 - workday_dip + rng.normal(0, 0.04, n), 0.10, 0.99)

    return pd.DataFrame(
        {
            "timestamp": gw_5m["timestamp"],
            "greywater_litres": greywater_litres,
            "source": sources,
            "occupancy_estimate": np.round(occ, 3),
        }
    )


def _generate_algae_reactor(
    rng: np.random.Generator, demand_df: pd.DataFrame, greywater_df: pd.DataFrame
) -> pd.DataFrame:
    """Generate 5-minute algae bioreactor sensor logs with UAE heat stress, noise, and dropouts."""
    n = len(greywater_df)
    ts = greywater_df["timestamp"]
    hours = ts.dt.hour.to_numpy() + ts.dt.minute.to_numpy() / 60.0

    # Interpolate hourly outdoor temp & solar to 5-min grid
    d_idx = demand_df.set_index("timestamp")[["outdoor_temp", "solar_kw"]]
    interp = d_idx.reindex(ts).interpolate(method="time").bfill().ffill()
    outdoor_temp = interp["outdoor_temp"].to_numpy()
    solar_kw = interp["solar_kw"].to_numpy()

    # Reactor temperature tracks ambient with shaded/insulated buffering (-1.5C to +1.0C lag)
    temp_c = np.clip(0.78 * outdoor_temp + 5.8 + rng.normal(0, 0.35, n), 21.0, 41.5)

    # Historical control (semi-naive schedule with exploration variance so ML learns response surface)
    # Light intensity (umol/m2/s): 80 to 780; Mixing intensity (%): 20 to 95
    base_light = 380.0 + 180.0 * np.sin(2 * np.pi * (hours - 6.0) / 24.0)
    light_intensity = np.clip(base_light + rng.normal(0, 120.0, n), 60.0, 800.0)
    mixing_intensity = np.clip(58.0 + rng.normal(0, 18.0, n), 15.0, 98.0)

    # Inflow load from greywater source (laundry has higher turbidity & phosphorus; shower higher nitrogen)
    src = greywater_df["source"].to_numpy()
    inflow_turb = np.where(src == "laundry", 42.0, np.where(src == "shower", 24.0, 18.0))
    inflow_turb = inflow_turb + rng.normal(0, 3.5, n)

    inflow_n = np.where(src == "shower", 26.0, np.where(src == "laundry", 16.0, 14.0)) + rng.normal(0, 2.0, n)
    inflow_p = np.where(src == "laundry", 6.2, np.where(src == "shower", 3.1, 2.6)) + rng.normal(0, 0.4, n)

    # Physics: thermal growth peaks ~29C and DROPS steeply above 35C (UAE summer effect!)
    temp_growth = np.where(
        temp_c <= 35.0,
        np.exp(-0.5 * ((temp_c - 29.5) / 5.8) ** 2),
        np.exp(-0.5 * ((35.0 - 29.5) / 5.8) ** 2) * np.exp(-(np.maximum(0.0, temp_c - 35.0) / 3.2) ** 1.7),
    )
    # Light saturates (Monod-like curve) with slight photoinhibition > 680
    light_norm = light_intensity / 500.0
    light_growth = (light_norm / (0.35 + light_norm)) * (1.0 - 0.08 * np.maximum(0.0, light_intensity - 680.0) / 120.0)
    # Mixing improves mass transfer up to ~65%, excessive mixing >85% shears flocs slightly
    mix_norm = mixing_intensity / 100.0
    mix_growth = (mix_norm / (0.22 + mix_norm)) * (1.0 - 0.14 * np.maximum(0.0, mix_norm - 0.80) / 0.20)

    growth_index = np.clip(temp_growth * light_growth * mix_growth * 1.45, 0.05, 1.25)

    # Algae density (g/L): evolves smoothly with growth index
    algae_density = np.clip(0.85 + 0.85 * growth_index + rng.normal(0, 0.05, n), 0.35, 2.4)

    # Nutrient removal (%) and residual N, P
    n_rem_pct = np.clip(32.0 + 54.0 * growth_index + rng.normal(0, 2.2, n), 15.0, 94.0)
    p_rem_pct = np.clip(28.0 + 52.0 * growth_index + rng.normal(0, 2.4, n), 12.0, 91.0)
    nitrogen_mgl = np.clip(inflow_n * (1.0 - n_rem_pct / 100.0), 0.8, 25.0)
    phosphorus_mgl = np.clip(inflow_p * (1.0 - p_rem_pct / 100.0), 0.2, 6.0)

    # Output / treated turbidity (NTU): drops strongly with growth_index, degrades if mixing >82% (shear) or inflow high
    shear_penalty = 2.6 * np.maximum(0.0, mix_norm - 0.78) / 0.22
    heat_penalty = 1.9 * np.maximum(0.0, temp_c - 35.0) / 5.0
    treated_turbidity = np.clip(
        0.38 + 0.11 * inflow_turb * (1.05 - 0.78 * np.minimum(1.0, growth_index)) + 0.75 * shear_penalty + 0.85 * heat_penalty + rng.normal(0, 0.14, n),
        0.4,
        14.0,
    )

    # Live reactor turbidity (pre-polishing suspended turbidity)
    turbidity_ntu = np.clip(0.55 * inflow_turb + 0.45 * treated_turbidity + rng.normal(0, 0.8, n), 2.5, 45.0)

    # Dissolved oxygen (mg/L): rises with photosynthesis & mixing, falls at higher temp
    dissolved_oxygen = np.clip(
        5.4 + 3.2 * growth_index + 1.2 * mix_norm - 0.09 * (temp_c - 25.0) + rng.normal(0, 0.22, n),
        2.8,
        11.8,
    )
    # pH rises slightly during active CO2 uptake
    ph = np.clip(7.15 + 0.85 * growth_index + rng.normal(0, 0.08, n), 6.5, 8.9)

    # Energy (kWh per 5-min step): artificial LED light minus free solar daylight coupling + mixing power
    solar_light_offset = np.clip(solar_kw / 50.0, 0.0, 0.65)
    led_power_kw = (light_intensity / 800.0) * 3.8 * (1.0 - 0.55 * solar_light_offset)
    mix_power_kw = 2.6 * (mix_norm ** 1.45)
    energy_kwh = np.round((led_power_kw + mix_power_kw + 0.35) * (5.0 / 60.0), 4)

    df = pd.DataFrame(
        {
            "timestamp": ts,
            "ph": np.round(ph, 2),
            "temperature_c": np.round(temp_c, 2),
            "turbidity_ntu": np.round(turbidity_ntu, 2),
            "dissolved_oxygen_mgl": np.round(dissolved_oxygen, 2),
            "light_intensity": np.round(light_intensity, 1),
            "mixing_intensity": np.round(mixing_intensity, 1),
            "nitrogen_mgl": np.round(nitrogen_mgl, 2),
            "phosphorus_mgl": np.round(phosphorus_mgl, 2),
            "algae_density": np.round(algae_density, 3),
            "energy_kwh": energy_kwh,
            "inflow_turbidity_ntu": np.round(inflow_turb, 2),
            "treated_turbidity_ntu": np.round(treated_turbidity, 2),
            "nitrogen_removal_pct": np.round(n_rem_pct, 2),
            "phosphorus_removal_pct": np.round(p_rem_pct, 2),
        }
    )

    # Inject occasional sensor dropouts (~1.5% NaNs in sensor readouts)
    sensor_cols = ["ph", "turbidity_ntu", "dissolved_oxygen_mgl", "nitrogen_mgl", "phosphorus_mgl"]
    for col in sensor_cols:
        drop_mask = rng.random(n) < 0.015
        df.loc[drop_mask, col] = np.nan

    return df


def generate_all_datasets(force: bool = False) -> dict[str, pd.DataFrame]:
    """Generate and persist all 5 CSV streams into data/."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    files = {
        "mains_flow": DATA_DIR / "mains_flow.csv",
        "greywater_inflow": DATA_DIR / "greywater_inflow.csv",
        "algae_reactor": DATA_DIR / "algae_reactor.csv",
        "demand_context": DATA_DIR / "demand_context.csv",
        "ground_truth": DATA_DIR / "ground_truth.csv",
    }

    if not force and all(p.exists() for p in files.values()):
        return {k: pd.read_csv(v, parse_dates=["timestamp"]) for k, v in files.items()}

    rng = np.random.default_rng(42)
    demand_df = _generate_hourly_weather_and_demand(rng)
    mains_df, ground_truth_df = _generate_mains_flow(rng, demand_df)
    greywater_df = _generate_greywater_inflow(rng, mains_df)
    algae_df = _generate_algae_reactor(rng, demand_df, greywater_df)

    mains_df.to_csv(files["mains_flow"], index=False)
    greywater_df.to_csv(files["greywater_inflow"], index=False)
    algae_df.to_csv(files["algae_reactor"], index=False)
    demand_df.to_csv(files["demand_context"], index=False)
    ground_truth_df.to_csv(files["ground_truth"], index=False)

    return {
        "mains_flow": mains_df,
        "greywater_inflow": greywater_df,
        "algae_reactor": algae_df,
        "demand_context": demand_df,
        "ground_truth": ground_truth_df,
    }


if __name__ == "__main__":
    datasets = generate_all_datasets(force=True)
    for name, df in datasets.items():
        print(f"{name:18s}: {len(df):>7,d} rows | cols={list(df.columns)}")
