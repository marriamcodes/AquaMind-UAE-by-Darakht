"""Step 3: Algae Greywater Treatment Optimiser AI Module.

Important scientific note (explicitly surfaced in UI & API):
Algae do NOT remove salt or calcium hardness directly, so AquaMind does NOT pitch
algae as a replacement for desalination. Algae treat greywater by removing nitrogen,
phosphorus, and suspended organics/turbidity while capturing CO2.
"""

from __future__ import annotations

from dataclasses import dataclass
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.metrics import mean_absolute_error, r2_score

from aquamind.config import ELECTRICITY_TARIFF_AED_PER_KWH


FEATURE_COLS = [
    "temperature_c",
    "inflow_turbidity_ntu",
    "ph",
    "algae_density",
    "light_intensity",
    "mixing_intensity",
]


@dataclass
class AlgaeOptimiserResult:
    turbidity_model: HistGradientBoostingRegressor
    nitrogen_model: HistGradientBoostingRegressor
    phosphorus_model: HistGradientBoostingRegressor
    eval_metrics: dict
    dropout_stats: dict
    hourly_optimised_df: pd.DataFrame
    thermal_curve: list[dict]


def _estimate_energy_kwh_per_hour(
    light_intensity: np.ndarray | float,
    mixing_intensity: np.ndarray | float,
    solar_kw: np.ndarray | float,
) -> np.ndarray:
    """Estimate hourly reactor electricity consumption (LED array + mixing pumps)."""
    solar_light_offset = np.clip(np.asarray(solar_kw) / 50.0, 0.0, 0.65)
    led_kw = (np.asarray(light_intensity) / 800.0) * 3.8 * (1.0 - 0.55 * solar_light_offset)
    mix_kw = 2.6 * ((np.asarray(mixing_intensity) / 100.0) ** 1.45)
    return led_kw + mix_kw + 0.35


def train_and_evaluate_algae_optimiser(
    algae_df: pd.DataFrame,
    demand_df: pd.DataFrame,
) -> AlgaeOptimiserResult:
    """Clean sensor dropouts, train GBR models, evaluate on holdout, and simulate 90d optimisation."""
    sensor_cols = [
        "ph",
        "turbidity_ntu",
        "dissolved_oxygen_mgl",
        "nitrogen_mgl",
        "phosphorus_mgl",
    ]
    dropout_stats = {
        "total_rows": int(len(algae_df)),
        "dropouts_by_sensor": {c: int(algae_df[c].isna().sum()) for c in sensor_cols},
        "total_dropouts_imputed": int(sum(algae_df[c].isna().sum() for c in sensor_cols)),
    }

    clean = algae_df.copy()
    for c in sensor_cols:
        clean[c] = clean[c].interpolate(method="linear").bfill().ffill()

    # Resample to 15-min blocks (8,640 rows) for smooth training & fast evaluation
    w = clean.set_index("timestamp").resample("15min").mean().reset_index()
    dc = demand_df[["timestamp", "solar_kw", "outdoor_temp"]].sort_values("timestamp")
    w = pd.merge_asof(w.sort_values("timestamp"), dc, on="timestamp", direction="backward")
    w["solar_kw"] = w["solar_kw"].ffill().fillna(0.0)

    # Chronological 70% train / 30% test split
    split_idx = int(len(w) * 0.70)
    train_df = w.iloc[:split_idx]
    test_df = w.iloc[split_idx:]

    turb_model = HistGradientBoostingRegressor(
        max_iter=150, max_depth=6, learning_rate=0.06, random_state=42
    )
    n_model = HistGradientBoostingRegressor(
        max_iter=150, max_depth=6, learning_rate=0.06, random_state=42
    )
    p_model = HistGradientBoostingRegressor(
        max_iter=150, max_depth=6, learning_rate=0.06, random_state=42
    )

    turb_model.fit(train_df[FEATURE_COLS], train_df["treated_turbidity_ntu"])
    n_model.fit(train_df[FEATURE_COLS], train_df["nitrogen_removal_pct"])
    p_model.fit(train_df[FEATURE_COLS], train_df["phosphorus_removal_pct"])

    pred_turb = turb_model.predict(test_df[FEATURE_COLS])
    pred_n = n_model.predict(test_df[FEATURE_COLS])
    pred_p = p_model.predict(test_df[FEATURE_COLS])

    eval_metrics = {
        "turbidity_r2": round(float(r2_score(test_df["treated_turbidity_ntu"], pred_turb)), 3),
        "turbidity_mae_ntu": round(float(mean_absolute_error(test_df["treated_turbidity_ntu"], pred_turb)), 3),
        "nitrogen_r2": round(float(r2_score(test_df["nitrogen_removal_pct"], pred_n)), 3),
        "nitrogen_mae_pct": round(float(mean_absolute_error(test_df["nitrogen_removal_pct"], pred_n)), 2),
        "phosphorus_r2": round(float(r2_score(test_df["phosphorus_removal_pct"], pred_p)), 3),
        "phosphorus_mae_pct": round(float(mean_absolute_error(test_df["phosphorus_removal_pct"], pred_p)), 2),
    }

    # Build hourly dataframe comparing baseline reactor vs AI-optimised control across 90 days
    hourly = clean.set_index("timestamp").resample("1h").mean().reset_index()
    hourly = hourly.merge(demand_df[["timestamp", "solar_kw"]], on="timestamp", how="left")
    hourly["solar_kw"] = hourly["solar_kw"].fillna(0.0)
    hourly["baseline_energy_kwh"] = np.round(hourly["energy_kwh"] * 12.0, 3)  # 12 x 5-min steps = 1h

    # Run fast grid search on every 4th hour or all 2,160 hours (vectorized over grid!)
    lights = np.linspace(80.0, 760.0, 12)
    mixes = np.linspace(20.0, 88.0, 11)
    lg, mg = np.meshgrid(lights, mixes)
    grid_light = lg.ravel()
    grid_mix = mg.ravel()
    n_grid = len(grid_light)

    opt_light = np.zeros(len(hourly))
    opt_mix = np.zeros(len(hourly))
    opt_turb = np.zeros(len(hourly))
    opt_n_rem = np.zeros(len(hourly))
    opt_energy = np.zeros(len(hourly))

    # Batch predict all 2,160 * 132 = 285k candidates in one vectorized pass
    n_hours = len(hourly)
    X_batch = np.empty((n_hours * n_grid, len(FEATURE_COLS)), dtype=float)
    X_batch[:, 0] = np.repeat(hourly["temperature_c"].to_numpy(), n_grid)
    X_batch[:, 1] = np.repeat(hourly["inflow_turbidity_ntu"].to_numpy(), n_grid)
    X_batch[:, 2] = np.repeat(hourly["ph"].to_numpy(), n_grid)
    X_batch[:, 3] = np.repeat(hourly["algae_density"].to_numpy(), n_grid)
    X_batch[:, 4] = np.tile(grid_light, n_hours)
    X_batch[:, 5] = np.tile(grid_mix, n_hours)

    X_df = pd.DataFrame(X_batch, columns=FEATURE_COLS)
    batch_turb = turb_model.predict(X_df).reshape(n_hours, n_grid)
    batch_n = n_model.predict(X_df).reshape(n_hours, n_grid)

    solar_rep = np.repeat(hourly["solar_kw"].to_numpy(), n_grid)
    batch_energy = _estimate_energy_kwh_per_hour(
        np.tile(grid_light, n_hours), np.tile(grid_mix, n_hours), solar_rep
    ).reshape(n_hours, n_grid)

    target_turb = 1.95  # meets cooling (<=2.0), flushing (<=3.0), & irrigation (<=8.0) when feasible
    for i in range(n_hours):
        feasible = (batch_turb[i] <= target_turb) & (batch_n[i] >= 55.0)
        if np.any(feasible):
            cand_idx = np.where(feasible)[0]
            best = cand_idx[int(np.argmin(batch_energy[i, cand_idx]))]
        else:
            # Heat stress or heavy load fallback: minimize turbidity + small energy tiebreak
            score = batch_turb[i] + 0.12 * batch_energy[i]
            best = int(np.argmin(score))
        opt_light[i] = grid_light[best]
        opt_mix[i] = grid_mix[best]
        opt_turb[i] = batch_turb[i, best]
        opt_n_rem[i] = batch_n[i, best]
        opt_energy[i] = batch_energy[i, best]

    hourly["opt_light_intensity"] = np.round(opt_light, 1)
    hourly["opt_mixing_intensity"] = np.round(opt_mix, 1)
    hourly["opt_treated_turbidity_ntu"] = np.round(opt_turb, 2)
    hourly["opt_nitrogen_removal_pct"] = np.round(opt_n_rem, 1)
    hourly["opt_energy_kwh"] = np.round(opt_energy, 3)

    # Generate UAE temperature response curve (20C -> 42C) to illustrate >35C drop
    temps = np.arange(20.0, 43.0, 1.0)
    curve_df = pd.DataFrame(
        {
            "temperature_c": temps,
            "inflow_turbidity_ntu": 26.0,
            "ph": 7.6,
            "algae_density": 1.45,
            "light_intensity": 420.0,
            "mixing_intensity": 55.0,
        }
    )
    curve_turb = turb_model.predict(curve_df[FEATURE_COLS])
    curve_n = n_model.predict(curve_df[FEATURE_COLS])
    thermal_curve = [
        {
            "temperature_c": float(t),
            "predicted_turbidity_ntu": round(float(tb), 2),
            "nitrogen_removal_pct": round(float(nr), 1),
            "heat_stressed": bool(t > 35.0),
        }
        for t, tb, nr in zip(temps, curve_turb, curve_n)
    ]

    return AlgaeOptimiserResult(
        turbidity_model=turb_model,
        nitrogen_model=n_model,
        phosphorus_model=p_model,
        eval_metrics=eval_metrics,
        dropout_stats=dropout_stats,
        hourly_optimised_df=hourly,
        thermal_curve=thermal_curve,
    )


def optimise_reactor_settings(
    optimiser: AlgaeOptimiserResult,
    temperature_c: float = 31.0,
    inflow_turbidity_ntu: float = 28.0,
    ph: float = 7.6,
    algae_density: float = 1.45,
    solar_kw: float = 35.0,
    target_turbidity_ntu: float = 2.5,
    min_nitrogen_removal_pct: float = 60.0,
) -> dict:
    """Search over (light, mixing) settings to minimise energy while meeting quality targets."""
    lights = np.linspace(80.0, 760.0, 18)
    mixes = np.linspace(15.0, 92.0, 16)
    lg, mg = np.meshgrid(lights, mixes)
    gl = lg.ravel()
    gm = mg.ravel()

    cand = pd.DataFrame(
        {
            "temperature_c": np.full(len(gl), temperature_c),
            "inflow_turbidity_ntu": np.full(len(gl), inflow_turbidity_ntu),
            "ph": np.full(len(gl), ph),
            "algae_density": np.full(len(gl), algae_density),
            "light_intensity": gl,
            "mixing_intensity": gm,
        }
    )
    pred_turb = optimiser.turbidity_model.predict(cand[FEATURE_COLS])
    pred_n = optimiser.nitrogen_model.predict(cand[FEATURE_COLS])
    pred_p = optimiser.phosphorus_model.predict(cand[FEATURE_COLS])
    energies = _estimate_energy_kwh_per_hour(gl, gm, solar_kw)

    feasible = (pred_turb <= target_turbidity_ntu) & (pred_n >= min_nitrogen_removal_pct)
    if np.any(feasible):
        idx_pool = np.where(feasible)[0]
        best_idx = idx_pool[int(np.argmin(energies[idx_pool]))]
        target_met = True
    else:
        best_idx = int(np.argmin(pred_turb + 0.1 * energies))
        target_met = False

    # Fixed unoptimized baseline (620 umol light, 78% mixing)
    base_df = pd.DataFrame(
        [
            {
                "temperature_c": temperature_c,
                "inflow_turbidity_ntu": inflow_turbidity_ntu,
                "ph": ph,
                "algae_density": algae_density,
                "light_intensity": 620.0,
                "mixing_intensity": 78.0,
            }
        ]
    )
    base_turb = float(optimiser.turbidity_model.predict(base_df[FEATURE_COLS])[0])
    base_n = float(optimiser.nitrogen_model.predict(base_df[FEATURE_COLS])[0])
    base_p = float(optimiser.phosphorus_model.predict(base_df[FEATURE_COLS])[0])
    base_energy = float(_estimate_energy_kwh_per_hour(620.0, 78.0, solar_kw))

    opt_energy = float(energies[best_idx])
    saved_kwh = max(0.0, base_energy - opt_energy)
    saved_pct = (saved_kwh / base_energy * 100.0) if base_energy > 0 else 0.0

    # Sample Pareto frontier (minimum energy achieved at various turbidity thresholds)
    pareto = []
    for t_cap in [1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 7.0]:
        ok = pred_turb <= t_cap
        if np.any(ok):
            p_idx = np.where(ok)[0][int(np.argmin(energies[ok]))]
            pareto.append(
                {
                    "max_turbidity_ntu": t_cap,
                    "min_energy_kwh_h": round(float(energies[p_idx]), 3),
                    "light_intensity": round(float(gl[p_idx]), 0),
                    "mixing_intensity": round(float(gm[p_idx]), 0),
                }
            )

    solar_advice = (
        "High solar window active: reactor lighting offset by rooftop PV (+boost polishing now)."
        if solar_kw >= 25.0
        else "Low solar window: AI minimises artificial LED intensity and trims mixing to save grid kWh."
    )
    heat_note = (
        "UAE summer heat stress (>35 °C): algal growth rate drops; AI avoids wasteful high-shear mixing."
        if temperature_c > 35.0
        else "Optimal thermal band (≤35 °C): high nutrient uptake with low aeration energy."
    )

    return {
        "inputs": {
            "temperature_c": temperature_c,
            "inflow_turbidity_ntu": inflow_turbidity_ntu,
            "ph": ph,
            "algae_density": algae_density,
            "solar_kw": solar_kw,
            "target_turbidity_ntu": target_turbidity_ntu,
            "min_nitrogen_removal_pct": min_nitrogen_removal_pct,
        },
        "target_met": target_met,
        "baseline_fixed": {
            "light_intensity": 620.0,
            "mixing_intensity": 78.0,
            "predicted_turbidity_ntu": round(base_turb, 2),
            "nitrogen_removal_pct": round(base_n, 1),
            "phosphorus_removal_pct": round(base_p, 1),
            "energy_kwh_per_hour": round(base_energy, 3),
        },
        "ai_optimised": {
            "light_intensity": round(float(gl[best_idx]), 1),
            "mixing_intensity": round(float(gm[best_idx]), 1),
            "predicted_turbidity_ntu": round(float(pred_turb[best_idx]), 2),
            "nitrogen_removal_pct": round(float(pred_n[best_idx]), 1),
            "phosphorus_removal_pct": round(float(pred_p[best_idx]), 1),
            "energy_kwh_per_hour": round(opt_energy, 3),
        },
        "savings": {
            "energy_saved_kwh_per_hour": round(saved_kwh, 3),
            "energy_saved_pct": round(saved_pct, 1),
            "aed_saved_per_day": round(saved_kwh * 24.0 * ELECTRICITY_TARIFF_AED_PER_KWH, 2),
        },
        "advisories": [heat_note, solar_advice],
        "pareto_frontier": pareto,
    }
