"""Unified training, evaluation, and state container for AquaMind UAE."""

from __future__ import annotations

from dataclasses import dataclass
import pandas as pd

from aquamind.algae_optimiser import (
    AlgaeOptimiserResult,
    optimise_reactor_settings,
    train_and_evaluate_algae_optimiser,
)
from aquamind.leak_detector import (
    LeakDetectorResult,
    simulate_live_injection,
    train_and_evaluate_leak_detector,
)
from aquamind.decalcification import DecalcResult, optimise_decalc, simulate_90day_decalc
from aquamind.harvest import harvest_plan
from aquamind.planner import DEFAULT_SOLAR_SHARE, plan_90_days, plan_day
from aquamind.regions import RegionalPortfolio, build_portfolio
from aquamind.simulator import generate_all_datasets
from aquamind.water_router import (
    WaterRouterResult,
    simulate_90day_router,
    solve_hourly_lp,
)


@dataclass
class AquaMindEngine:
    datasets: dict[str, pd.DataFrame]
    leak_result: LeakDetectorResult
    algae_result: AlgaeOptimiserResult
    router_result: WaterRouterResult
    decalc_result: DecalcResult
    portfolio: RegionalPortfolio
    planner_summary: dict
    harvest: dict

    def get_day_flow(self, day_index: int = 83) -> dict:
        """Return 24-hour 15-min flow profile for any simulation day (default: Day 83 clean normal day)."""
        return simulate_live_injection(
            self.leak_result,
            self.datasets["mains_flow"],
            day_index=day_index,
            leak_type="none",
            rate_lpm=0.0,
            start_hour=24.0,
        )

    def inject_leak(
        self,
        day_index: int = 83,
        leak_type: str = "small_trickle",
        rate_lpm: float = 2.2,
        start_hour: float = 1.5,
    ) -> dict:
        return simulate_live_injection(
            self.leak_result,
            self.datasets["mains_flow"],
            day_index=day_index,
            leak_type=leak_type,
            rate_lpm=rate_lpm,
            start_hour=start_hour,
        )

    def optimise_algae(
        self,
        temperature_c: float = 31.0,
        inflow_turbidity_ntu: float = 28.0,
        ph: float = 7.6,
        algae_density: float = 1.45,
        solar_kw: float = 35.0,
        target_turbidity_ntu: float = 2.5,
        min_nitrogen_removal_pct: float = 60.0,
    ) -> dict:
        return optimise_reactor_settings(
            self.algae_result,
            temperature_c=temperature_c,
            inflow_turbidity_ntu=inflow_turbidity_ntu,
            ph=ph,
            algae_density=algae_density,
            solar_kw=solar_kw,
            target_turbidity_ntu=target_turbidity_ntu,
            min_nitrogen_removal_pct=min_nitrogen_removal_pct,
        )

    def route_water(
        self,
        available_treated_l: float = 4200.0,
        treated_turbidity_ntu: float = 1.8,
        cooling_demand_l: float = 1350.0,
        flushing_demand_l: float = 1650.0,
        irrigation_demand_l: float = 2100.0,
    ) -> dict:
        return solve_hourly_lp(
            available_treated_l=available_treated_l,
            treated_turbidity_ntu=treated_turbidity_ntu,
            cooling_demand_l=cooling_demand_l,
            flushing_demand_l=flushing_demand_l,
            irrigation_demand_l=irrigation_demand_l,
        )


    def plan_day(self, day_index: int = 83, solar_share: float = DEFAULT_SOLAR_SHARE) -> dict:
        return plan_day(self.router_result.hourly_df, day_index, solar_share)

    def optimise_decalc(self, **kwargs) -> dict:
        return optimise_decalc(**kwargs)


def build_engine(force_regenerate: bool = False) -> AquaMindEngine:
    datasets = generate_all_datasets(force=force_regenerate)
    leak_res = train_and_evaluate_leak_detector(
        datasets["mains_flow"],
        datasets["greywater_inflow"],
        datasets["demand_context"],
        datasets["ground_truth"],
    )
    algae_res = train_and_evaluate_algae_optimiser(
        datasets["algae_reactor"],
        datasets["demand_context"],
    )
    router_res = simulate_90day_router(
        datasets["greywater_inflow"],
        datasets["demand_context"],
        datasets["ground_truth"],
        algae_res.hourly_optimised_df,
        leak_res.alerts,
        leak_res.event_detection,
    )
    decalc_res = simulate_90day_decalc(router_res.hourly_df, algae_res.hourly_optimised_df)
    portfolio = build_portfolio(router_res.summary, leak_res.model_metrics, decalc_res.summary)
    return AquaMindEngine(
        datasets=datasets,
        leak_result=leak_res,
        algae_result=algae_res,
        router_result=router_res,
        decalc_result=decalc_res,
        portfolio=portfolio,
        planner_summary=plan_90_days(router_res.hourly_df),
        harvest=harvest_plan(algae_res.hourly_optimised_df, datasets["demand_context"]),
    )


if __name__ == "__main__":
    import json
    engine = build_engine(force_regenerate=True)
    print("=== LEAK DETECTOR METRICS ===")
    print(json.dumps(engine.leak_result.model_metrics, indent=2))
    print(f"Alerts generated: {len(engine.leak_result.alerts)}")
    for a in engine.leak_result.alerts:
        print(f" - [{a['severity']}] {a['pattern']} | true={a['is_true_leak']} | {a['explanation']}")
    print("\n=== ALGAE OPTIMISER METRICS ===")
    print(json.dumps(engine.algae_result.eval_metrics, indent=2))
    print(json.dumps(engine.algae_result.dropout_stats, indent=2))
    print("\n=== 90-DAY ROUTER & SAVINGS SUMMARY ===")
    print(json.dumps(engine.router_result.summary, indent=2))
    print("\n=== DECALCIFICATION (90-DAY) ===")
    print(json.dumps(engine.decalc_result.summary, indent=2))
    print("\n=== REGIONS ===")
    for r in engine.portfolio.regions:
        print(r["name"], r["buildings_live"], r["open_leaks"], r["staff_now"], "/", r["staff_required"])
