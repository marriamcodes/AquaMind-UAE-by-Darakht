"""Step 4: Smart Water Router (Linear Programming Allocator), Savings, Brine & Citizen Views."""

from __future__ import annotations

from dataclasses import dataclass
import numpy as np
import pandas as pd
from scipy.optimize import linprog

from aquamind.config import (
    CO2_KG_PER_KWH,
    DESAL_BRINE_RATIO,
    DESAL_ENERGY_KWH_PER_M3,
    DISTRICT_BUILDINGS,
    ELECTRICITY_TARIFF_AED_PER_KWH,
    GREYWATER_BUFFER_CAPACITY_L,
    QUALITY_THRESHOLDS_NTU,
    TREATED_TANK_CAPACITY_L,
    WATER_TARIFF_AED_PER_M3,
)


@dataclass
class WaterRouterResult:
    hourly_df: pd.DataFrame
    summary: dict
    brine_module: dict
    citizen_leaderboard: list[dict]


def solve_hourly_lp(
    available_treated_l: float,
    treated_turbidity_ntu: float,
    cooling_demand_l: float,
    flushing_demand_l: float,
    irrigation_demand_l: float,
    tariff_aed_per_m3: float = WATER_TARIFF_AED_PER_M3,
) -> dict:
    """Solve 1-hour Linear Program maximizing compliant reuse value from Treated Tank.

    Decision variables x = [x_cooling, x_flushing, x_irrigation] (litres routed).
    """
    tariff_per_l = tariff_aed_per_m3 / 1000.0

    # Quality compliance gates
    cool_ok = treated_turbidity_ntu <= QUALITY_THRESHOLDS_NTU["cooling"]
    flush_ok = treated_turbidity_ntu <= QUALITY_THRESHOLDS_NTU["flushing"]
    irrig_ok = treated_turbidity_ntu <= QUALITY_THRESHOLDS_NTU["irrigation"]

    ub_cool = max(0.0, cooling_demand_l) if cool_ok else 0.0
    ub_flush = max(0.0, flushing_demand_l) if flush_ok else 0.0
    ub_irrig = max(0.0, irrigation_demand_l) if irrig_ok else 0.0

    # linprog minimizes c @ x; negate value weights to maximize
    c = np.array(
        [
            -(tariff_per_l + 0.0020),  # highest priority: cooling makeup
            -(tariff_per_l + 0.0012),  # second: toilet flushing
            -(tariff_per_l + 0.0005),  # third: landscape irrigation
        ]
    )
    A_ub = np.array([[1.0, 1.0, 1.0]])
    b_ub = np.array([max(0.0, available_treated_l)])
    bounds = [(0.0, ub_cool), (0.0, ub_flush), (0.0, ub_irrig)]

    res = linprog(c, A_ub=A_ub, b_ub=b_ub, bounds=bounds, method="highs")
    if res.success:
        x_cool, x_flush, x_irrig = [float(v) for v in res.x]
    else:
        x_cool = x_flush = x_irrig = 0.0

    routed_total = x_cool + x_flush + x_irrig
    total_demand = cooling_demand_l + flushing_demand_l + irrigation_demand_l
    mains_fallback = max(0.0, total_demand - routed_total)

    return {
        "routed": {
            "cooling_l": round(x_cool, 1),
            "flushing_l": round(x_flush, 1),
            "irrigation_l": round(x_irrig, 1),
            "total_reused_l": round(routed_total, 1),
        },
        "mains_fallback": {
            "cooling_l": round(max(0.0, cooling_demand_l - x_cool), 1),
            "flushing_l": round(max(0.0, flushing_demand_l - x_flush), 1),
            "irrigation_l": round(max(0.0, irrigation_demand_l - x_irrig), 1),
            "total_mains_l": round(mains_fallback, 1),
        },
        "compliance": {
            "cooling_ok": bool(cool_ok),
            "flushing_ok": bool(flush_ok),
            "irrigation_ok": bool(irrig_ok),
            "treated_turbidity_ntu": round(float(treated_turbidity_ntu), 2),
        },
        "savings": {
            "desalinated_avoided_l": round(routed_total, 1),
            "dirhams_saved_aed": round(routed_total * tariff_per_l, 2),
            "desal_energy_avoided_kwh": round((routed_total / 1000.0) * DESAL_ENERGY_KWH_PER_M3, 2),
            "brine_avoided_l": round(routed_total * DESAL_BRINE_RATIO, 1),
        },
    }


def simulate_90day_router(
    greywater_df: pd.DataFrame,
    demand_df: pd.DataFrame,
    ground_truth_df: pd.DataFrame,
    algae_hourly_df: pd.DataFrame,
    leak_alerts: list[dict],
    leak_events_detected: list[dict] | None = None,
) -> WaterRouterResult:
    """Simulate 90-day hourly tank mass-balance and LP water routing vs no-reuse baseline."""
    gw_hourly = (
        greywater_df.set_index("timestamp")[["greywater_litres"]]
        .resample("1h")
        .sum()
        .reset_index()
    )

    df = demand_df.merge(gw_hourly, on="timestamp", how="left").merge(
        ground_truth_df[["timestamp", "is_leak", "leak_type", "leak_rate_lpm", "baseline_mains_litres", "baseline_bill_aed"]],
        on="timestamp",
        how="left",
    ).merge(
        algae_hourly_df[
            ["timestamp", "opt_treated_turbidity_ntu", "baseline_energy_kwh", "opt_energy_kwh"]
        ],
        on="timestamp",
        how="left",
    )

    df["greywater_litres"] = df["greywater_litres"].fillna(0.0)
    df["opt_treated_turbidity_ntu"] = df["opt_treated_turbidity_ntu"].fillna(2.2)

    n = len(df)
    gw_tank = 6500.0
    treated_tank = 12000.0
    max_treatment_rate_lph = 3200.0  # bioreactor capacity ~3.2 m3/h

    gw_tank_series = np.zeros(n)
    treated_tank_series = np.zeros(n)
    routed_cool = np.zeros(n)
    routed_flush = np.zeros(n)
    routed_irrig = np.zeros(n)
    mains_fallback = np.zeros(n)

    for i in range(n):
        inflow = float(df.loc[i, "greywater_litres"])
        gw_tank = min(GREYWATER_BUFFER_CAPACITY_L, gw_tank + inflow)

        # Treat up to bioreactor capacity without overflowing treated tank
        treat_room = max(0.0, TREATED_TANK_CAPACITY_L - treated_tank)
        treated_vol = min(gw_tank, max_treatment_rate_lph, treat_room)
        gw_tank -= treated_vol
        treated_tank += treated_vol

        # Use 45% of cooling_tower_demand as external makeup portion matching baseline definition
        cool_d = float(df.loc[i, "cooling_tower_demand"]) * 0.45
        flush_d = float(df.loc[i, "flushing_demand"])
        irrig_d = float(df.loc[i, "irrigation_demand"])
        turb = float(df.loc[i, "opt_treated_turbidity_ntu"])
        tariff = float(df.loc[i, "water_tariff_aed_per_m3"])

        alloc = solve_hourly_lp(treated_tank, turb, cool_d, flush_d, irrig_d, tariff)
        rc = alloc["routed"]["cooling_l"]
        rf = alloc["routed"]["flushing_l"]
        ri = alloc["routed"]["irrigation_l"]
        used = rc + rf + ri

        treated_tank = max(0.0, treated_tank - used)
        gw_tank_series[i] = gw_tank
        treated_tank_series[i] = treated_tank
        routed_cool[i] = rc
        routed_flush[i] = rf
        routed_irrig[i] = ri
        mains_fallback[i] = alloc["mains_fallback"]["total_mains_l"]

    df["gw_tank_l"] = np.round(gw_tank_series, 1)
    df["treated_tank_l"] = np.round(treated_tank_series, 1)
    df["routed_cooling_l"] = routed_cool
    df["routed_flushing_l"] = routed_flush
    df["routed_irrigation_l"] = routed_irrig
    df["reused_total_l"] = routed_cool + routed_flush + routed_irrig
    df["mains_fallback_l"] = mains_fallback

    # Leak savings (event-based, replaces the earlier fixed 180 L/h heuristic):
    # without AquaMind a leak runs for its full duration; with AquaMind it runs until
    # first AI detection + crew response time for that leak type, then it is isolated/fixed.
    RESPONSE_HOURS = {"burst": 1.0, "small_trickle": 8.0, "slow_drift": 24.0}
    df["_leak_l"] = df["leak_rate_lpm"].fillna(0.0) * 60.0
    raw_leak_litres = float(df["_leak_l"].sum())
    leak_litres_with_aquamind = 0.0
    leak_events = []
    for ev in leak_events_detected or []:
        ev_start = pd.Timestamp(ev["start"])
        ev_end = pd.Timestamp(ev["end"]) + pd.Timedelta(minutes=15)
        in_ev = (df["timestamp"] >= ev_start.floor("1h")) & (df["timestamp"] < ev_end)
        ev_l = float(df.loc[in_ev, "_leak_l"].sum())
        types = df.loc[in_ev & (df["leak_type"] != "none"), "leak_type"]
        ltype = types.mode().iloc[0] if len(types) else "small_trickle"
        if ev.get("detected_at"):
            stop = pd.Timestamp(ev["detected_at"]) + pd.Timedelta(hours=RESPONSE_HOURS.get(ltype, 8.0))
            lost = float(df.loc[in_ev & (df["timestamp"] < stop), "_leak_l"].sum())
        else:
            lost = ev_l
        leak_litres_with_aquamind += lost
        leak_events.append({"start": ev["start"], "type": ltype, "litres_total": round(ev_l, 0),
                            "litres_lost_with_ai": round(lost, 0), "detect_delay_h": ev.get("detect_delay_h")})
    if not leak_events:
        leak_litres_with_aquamind = raw_leak_litres
    leak_litres_saved = max(0.0, raw_leak_litres - leak_litres_with_aquamind)
    df.drop(columns=["_leak_l"], inplace=True)

    total_reused_l = float(df["reused_total_l"].sum())
    total_desal_avoided_l = total_reused_l + leak_litres_saved

    baseline_mains_l = float(df["baseline_mains_litres"].sum())
    baseline_bill_aed = float(df["baseline_bill_aed"].sum())

    water_aed_saved = (total_desal_avoided_l / 1000.0) * WATER_TARIFF_AED_PER_M3
    reactor_base_kwh = float(df["baseline_energy_kwh"].sum())
    reactor_opt_kwh = float(df["opt_energy_kwh"].sum())
    reactor_kwh_saved = max(0.0, reactor_base_kwh - reactor_opt_kwh)
    reactor_aed_saved = reactor_kwh_saved * ELECTRICITY_TARIFF_AED_PER_KWH

    desal_kwh_avoided = (total_desal_avoided_l / 1000.0) * DESAL_ENERGY_KWH_PER_M3
    net_energy_saved_kwh = desal_kwh_avoided + reactor_kwh_saved
    co2_avoided_kg = net_energy_saved_kwh * CO2_KG_PER_KWH
    brine_avoided_l = total_desal_avoided_l * DESAL_BRINE_RATIO

    summary = {
        "disclaimer": "All figures below are simulated 90-day estimates for pilot building BLDG-AL-NOOR (120 units).",
        "period_days": 90,
        "baseline_mains_litres": round(baseline_mains_l, 0),
        "baseline_bill_aed": round(baseline_bill_aed, 2),
        "greywater_reused_litres": round(total_reused_l, 0),
        "reused_breakdown_litres": {
            "cooling": round(float(df["routed_cooling_l"].sum()), 0),
            "flushing": round(float(df["routed_flushing_l"].sum()), 0),
            "irrigation": round(float(df["routed_irrigation_l"].sum()), 0),
        },
        "leak_water_saved_litres": round(leak_litres_saved, 0),
        "leak_water_total_litres": round(raw_leak_litres, 0),
        "leak_events": leak_events,
        "desalinated_water_avoided_litres": round(total_desal_avoided_l, 0),
        "desalinated_reduction_pct": round((total_desal_avoided_l / baseline_mains_l) * 100.0, 1),
        "water_bill_saved_aed": round(water_aed_saved, 2),
        "reactor_energy_saved_kwh": round(reactor_kwh_saved, 1),
        "reactor_energy_saved_pct": round((reactor_kwh_saved / reactor_base_kwh) * 100.0, 1) if reactor_base_kwh > 0 else 0.0,
        "reactor_electricity_saved_aed": round(reactor_aed_saved, 2),
        "total_dirhams_saved_aed": round(water_aed_saved + reactor_aed_saved, 2),
        "desal_energy_avoided_kwh": round(desal_kwh_avoided, 1),
        "co2_avoided_kg": round(co2_avoided_kg, 1),
        "brine_avoided_litres": round(brine_avoided_l, 0),
    }

    # Stretch-goal Brine Monitoring & Future Mineral Recovery Module
    brine_module = {
        "title": "Brine Monitoring & Mineral Recovery Roadmap (Stretch Goal)",
        "honest_note": (
            "Algae do NOT desalinate seawater or remove calcium hardness. By avoiding "
            f"{summary['desalinated_water_avoided_litres']:,.0f} L of desalinated water over 90 days, "
            f"AquaMind indirectly prevents {brine_avoided_l:,.0f} L of hypersaline RO reject brine discharge."
        ),
        "simulated_ro_brine_stream": {
            "salinity_tds_g_per_l": 68.4,
            "temperature_c": 37.2,
            "recoverable_minerals_estimate_kg": {
                "NaCl_industrial_salt": round((brine_avoided_l / 1000.0) * 48.0, 1),
                "Mg_magnesium_hydroxide": round((brine_avoided_l / 1000.0) * 3.1, 1),
                "Ca_gypsum_stream": round((brine_avoided_l / 1000.0) * 1.6, 1),
            },
            "halophyte_and_brine_algae_rd": "Phase 2 pilot: Dunaliella salina & Spirulina brine-polishing + zero-liquid-discharge mineral crystallization.",
        },
    }

    # Privacy-preserving building-level Citizen View (never per-person!)
    al_noor_saved_per_unit = total_desal_avoided_l / 120.0
    al_noor_aed_per_unit = (water_aed_saved + reactor_aed_saved) / 120.0
    citizen_leaderboard = [
        {
            "rank": 1,
            "building_id": DISTRICT_BUILDINGS[0]["building_id"],
            "name": DISTRICT_BUILDINGS[0]["name"],
            "district": DISTRICT_BUILDINGS[0]["district"],
            "units": 120,
            "aquamind_active": True,
            "litres_saved_90d": round(total_desal_avoided_l, 0),
            "litres_saved_per_unit": round(al_noor_saved_per_unit, 0),
            "aed_saved_per_unit": round(al_noor_aed_per_unit, 2),
            "desal_offset_pct": summary["desalinated_reduction_pct"],
            "green_score": 94,
        },
        {
            "rank": 2,
            "building_id": DISTRICT_BUILDINGS[1]["building_id"],
            "name": DISTRICT_BUILDINGS[1]["name"],
            "district": DISTRICT_BUILDINGS[1]["district"],
            "units": 140,
            "aquamind_active": True,
            "litres_saved_90d": round(total_desal_avoided_l * 1.04, 0),
            "litres_saved_per_unit": round((total_desal_avoided_l * 1.04) / 140.0, 0),
            "aed_saved_per_unit": round(((water_aed_saved + reactor_aed_saved) * 1.04) / 140.0, 2),
            "desal_offset_pct": round(summary["desalinated_reduction_pct"] * 0.90, 1),
            "green_score": 89,
        },
        {
            "rank": 3,
            "building_id": DISTRICT_BUILDINGS[2]["building_id"],
            "name": DISTRICT_BUILDINGS[2]["name"],
            "district": DISTRICT_BUILDINGS[2]["district"],
            "units": 85,
            "aquamind_active": False,
            "litres_saved_90d": 142000,
            "litres_saved_per_unit": 1671,
            "aed_saved_per_unit": 17.38,
            "desal_offset_pct": 4.2,
            "green_score": 52,
        },
        {
            "rank": 4,
            "building_id": DISTRICT_BUILDINGS[3]["building_id"],
            "name": DISTRICT_BUILDINGS[3]["name"],
            "district": DISTRICT_BUILDINGS[3]["district"],
            "units": 110,
            "aquamind_active": False,
            "litres_saved_90d": 98000,
            "litres_saved_per_unit": 891,
            "aed_saved_per_unit": 9.27,
            "desal_offset_pct": 2.1,
            "green_score": 41,
        },
    ]

    return WaterRouterResult(
        hourly_df=df,
        summary=summary,
        brine_module=brine_module,
        citizen_leaderboard=citizen_leaderboard,
    )
