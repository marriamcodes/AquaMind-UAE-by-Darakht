"""FastAPI backend serving AquaMind UAE ML models, live simulation endpoints, and UI."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
import pandas as pd
from pydantic import BaseModel, Field

from aquamind.config import BASE_DIR, QUALITY_THRESHOLDS_NTU
from aquamind.regions import EMIRATES, gtm_content, plan_workforce, rollout_hiring_plan
from aquamind.pipeline import AquaMindEngine, build_engine


STATIC_DIR = BASE_DIR / "static"
_ENGINE: AquaMindEngine | None = None


def get_engine() -> AquaMindEngine:
    global _ENGINE
    if _ENGINE is None:
        _ENGINE = build_engine(force_regenerate=False)
    return _ENGINE


@asynccontextmanager
async def lifespan(_: FastAPI):
    get_engine()
    yield


app = FastAPI(
    title="AquaMind UAE: AI for Smarter Water",
    version="0.2.0",
    lifespan=lifespan,
)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class LeakInjectRequest(BaseModel):
    day_index: int = Field(83, ge=0, le=89)
    leak_type: Literal["none", "small_trickle", "burst", "slow_drift"] = "small_trickle"
    rate_lpm: float = Field(2.2, ge=0.0, le=50.0)
    start_hour: float = Field(1.5, ge=0.0, le=23.5)


class AlgaeOptimiseRequest(BaseModel):
    temperature_c: float = Field(31.0, ge=18.0, le=45.0)
    inflow_turbidity_ntu: float = Field(28.0, ge=8.0, le=65.0)
    ph: float = Field(7.6, ge=6.2, le=9.0)
    algae_density: float = Field(1.45, ge=0.3, le=2.5)
    solar_kw: float = Field(35.0, ge=0.0, le=55.0)
    target_turbidity_ntu: float = Field(2.5, ge=1.0, le=10.0)
    min_nitrogen_removal_pct: float = Field(60.0, ge=20.0, le=90.0)


class RouterSolveRequest(BaseModel):
    available_treated_l: float = Field(4200.0, ge=0.0, le=24000.0)
    treated_turbidity_ntu: float = Field(1.8, ge=0.4, le=14.0)
    cooling_demand_l: float = Field(1350.0, ge=0.0, le=10000.0)
    flushing_demand_l: float = Field(1650.0, ge=0.0, le=10000.0)
    irrigation_demand_l: float = Field(2100.0, ge=0.0, le=10000.0)


class DecalcRequest(BaseModel):
    hardness_in_mgl: float = Field(180.0, ge=40.0, le=600.0)
    temperature_c: float = Field(31.0, ge=18.0, le=45.0)
    ph_after_algae: float = Field(7.9, ge=6.5, le=9.5)
    cooling_l: float = Field(1350.0, ge=0.0, le=10000.0)
    flushing_l: float = Field(1650.0, ge=0.0, le=10000.0)
    irrigation_l: float = Field(2100.0, ge=0.0, le=10000.0)
    cooling_target: float | None = Field(None, ge=5.0, le=300.0)


class WorkforcePlanRequest(BaseModel):
    buildings_by_region: dict[str, float] = Field(default_factory=dict)
    full_loop_share: float = Field(0.4, ge=0.0, le=1.0)


def _region_ok(region: str) -> str:
    region = (region or "ALL").upper()
    if region != "ALL" and region not in {e["id"] for e in EMIRATES}:
        raise HTTPException(status_code=404, detail=f"Unknown region '{region}'")
    return region


@app.get("/")
def serve_index():
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/api/health")
def health():
    eng = get_engine()
    return {
        "status": "ok",
        "datasets": {k: len(v) for k, v in eng.datasets.items()},
    }


@app.get("/api/overview")
def api_overview():
    eng = get_engine()
    hr = eng.router_result.hourly_df.copy()
    hr["date"] = pd.to_datetime(hr["timestamp"]).dt.strftime("%Y-%m-%d")
    daily = (
        hr.groupby("date", as_index=False)
        .agg(
            baseline_mains_l=("baseline_mains_litres", "sum"),
            reused_l=("reused_total_l", "sum"),
            cooling_l=("routed_cooling_l", "sum"),
            flushing_l=("routed_flushing_l", "sum"),
            irrigation_l=("routed_irrigation_l", "sum"),
            outdoor_temp=("outdoor_temp", "mean"),
            solar_kw=("solar_kw", "mean"),
            treated_tank_l=("treated_tank_l", "mean"),
            baseline_kwh=("baseline_energy_kwh", "sum"),
            opt_kwh=("opt_energy_kwh", "sum"),
        )
    )
    return {
        "summary": eng.router_result.summary,
        "technical_note": (
            "Algae do NOT remove salt or calcium hardness directly, so AquaMind does NOT pitch "
            "algae as a replacement for desalination. Algae treat building greywater (removing nitrogen, "
            "phosphorus, and suspended organics/turbidity) so treated water replaces desalinated water "
            "for cooling, flushing, and irrigation."
        ),
        "leak_metrics": eng.leak_result.model_metrics,
        "algae_metrics": eng.algae_result.eval_metrics,
        "daily_series": [
            {
                "date": row["date"],
                "baseline_m3": round(float(row["baseline_mains_l"]) / 1000.0, 2),
                "reused_m3": round(float(row["reused_l"]) / 1000.0, 2),
                "cooling_m3": round(float(row["cooling_l"]) / 1000.0, 2),
                "flushing_m3": round(float(row["flushing_l"]) / 1000.0, 2),
                "irrigation_m3": round(float(row["irrigation_l"]) / 1000.0, 2),
                "outdoor_temp": round(float(row["outdoor_temp"]), 1),
                "treated_tank_l": round(float(row["treated_tank_l"]), 0),
                "baseline_kwh": round(float(row["baseline_kwh"]), 1),
                "opt_kwh": round(float(row["opt_kwh"]), 1),
            }
            for _, row in daily.iterrows()
        ],
        "citizen_leaderboard": eng.router_result.citizen_leaderboard,
        "brine_module": eng.router_result.brine_module,
        "decalc_summary": eng.decalc_result.summary,
    }


@app.get("/api/leak/overview")
def api_leak_overview():
    eng = get_engine()
    normal_day = eng.get_day_flow(day_index=83)
    return {
        "model_metrics": eng.leak_result.model_metrics,
        "detection_by_type": eng.leak_result.detection_by_type,
        "alerts": eng.leak_result.alerts,
        "normal_day": normal_day,
    }


@app.post("/api/leak/inject")
def api_leak_inject(req: LeakInjectRequest):
    eng = get_engine()
    return eng.inject_leak(
        day_index=req.day_index,
        leak_type=req.leak_type,
        rate_lpm=req.rate_lpm,
        start_hour=req.start_hour,
    )


@app.get("/api/algae/overview")
def api_algae_overview():
    eng = get_engine()
    h = eng.algae_result.hourly_optimised_df.tail(72).copy()
    recent_series = [
        {
            "time": row["timestamp"].strftime("%m-%d %H:%M"),
            "temp_c": round(float(row["temperature_c"]), 1),
            "solar_kw": round(float(row["solar_kw"]), 1),
            "baseline_kwh": round(float(row["baseline_energy_kwh"]), 2),
            "opt_kwh": round(float(row["opt_energy_kwh"]), 2),
            "opt_turbidity": round(float(row["opt_treated_turbidity_ntu"]), 2),
            "opt_light": round(float(row["opt_light_intensity"]), 0),
            "opt_mix": round(float(row["opt_mixing_intensity"]), 0),
        }
        for _, row in h.iterrows()
    ]
    return {
        "eval_metrics": eng.algae_result.eval_metrics,
        "dropout_stats": eng.algae_result.dropout_stats,
        "thermal_curve": eng.algae_result.thermal_curve,
        "recent_72h": recent_series,
        "default_optimisation": eng.optimise_algae(),
    }


@app.post("/api/algae/optimise")
def api_algae_optimise(req: AlgaeOptimiseRequest):
    eng = get_engine()
    return eng.optimise_algae(
        temperature_c=req.temperature_c,
        inflow_turbidity_ntu=req.inflow_turbidity_ntu,
        ph=req.ph,
        algae_density=req.algae_density,
        solar_kw=req.solar_kw,
        target_turbidity_ntu=req.target_turbidity_ntu,
        min_nitrogen_removal_pct=req.min_nitrogen_removal_pct,
    )


@app.get("/api/router/overview")
def api_router_overview():
    eng = get_engine()
    h = eng.router_result.hourly_df.tail(72).copy()
    recent_72h = [
        {
            "time": row["timestamp"].strftime("%m-%d %H:%M"),
            "gw_tank_l": round(float(row["gw_tank_l"]), 0),
            "treated_tank_l": round(float(row["treated_tank_l"]), 0),
            "cooling_l": round(float(row["routed_cooling_l"]), 0),
            "flushing_l": round(float(row["routed_flushing_l"]), 0),
            "irrigation_l": round(float(row["routed_irrigation_l"]), 0),
            "mains_fallback_l": round(float(row["mains_fallback_l"]), 0),
            "turbidity_ntu": round(float(row["opt_treated_turbidity_ntu"]), 2),
        }
        for _, row in h.iterrows()
    ]
    return {
        "thresholds_ntu": QUALITY_THRESHOLDS_NTU,
        "summary": eng.router_result.summary,
        "recent_72h": recent_72h,
        "default_allocation": eng.route_water(),
        "brine_module": eng.router_result.brine_module,
        "citizen_leaderboard": eng.router_result.citizen_leaderboard,
    }


@app.post("/api/router/solve")
def api_router_solve(req: RouterSolveRequest):
    eng = get_engine()
    return eng.route_water(
        available_treated_l=req.available_treated_l,
        treated_turbidity_ntu=req.treated_turbidity_ntu,
        cooling_demand_l=req.cooling_demand_l,
        flushing_demand_l=req.flushing_demand_l,
        irrigation_demand_l=req.irrigation_demand_l,
    )


@app.get("/api/datasets/preview/{stream_name}")
def api_dataset_preview(stream_name: str):
    eng = get_engine()
    if stream_name not in eng.datasets:
        raise HTTPException(status_code=404, detail=f"Unknown dataset '{stream_name}'")
    df = eng.datasets[stream_name]
    sample = df.head(12).copy()
    sample["timestamp"] = sample["timestamp"].astype(str)
    # Replace NaNs with None for JSON compliance
    records = sample.where(pd.notnull(sample), None).to_dict(orient="records")
    return {
        "name": stream_name,
        "rows": int(len(df)),
        "columns": list(df.columns),
        "sample": records,
    }


# ---------------------------------------------------------------------------
# Treatment train: algae -> decalcification
# ---------------------------------------------------------------------------
@app.get("/api/treatment/overview")
def api_treatment_overview():
    eng = get_engine()
    d = eng.decalc_result
    h = d.hourly_df.tail(72)
    return {
        "summary": d.summary,
        "tech_mix": d.tech_mix,
        "recent_72h": [
            {
                "time": row["timestamp"].strftime("%m-%d %H:%M"),
                "hardness_in": round(float(row["hardness_in_mgl"]), 1),
                "after_algae": round(float(row["h_post"]), 1),
                "cooling_out": round(float(row["h_cool"]), 1),
                "flushing_out": round(float(row["h_flush"]), 1),
            }
            for _, row in h.iterrows()
        ],
        "default_optimisation": eng.optimise_decalc(),
        "region_hardness": {e["id"]: e["hardness"] for e in EMIRATES},
    }


@app.post("/api/treatment/decalc")
def api_treatment_decalc(req: DecalcRequest):
    return get_engine().optimise_decalc(**req.model_dump())


# ---------------------------------------------------------------------------
# Regions, field operations & go-to-market
# ---------------------------------------------------------------------------
@app.get("/api/regions")
def api_regions():
    eng = get_engine()
    p = eng.portfolio
    regs = p.regions
    tot_live = sum(r["buildings_live"] for r in regs)
    totals = {
        "buildings_live": tot_live,
        "buildings_pipeline": sum(r["buildings_pipeline"] for r in regs),
        "units_covered": sum(r["units_covered"] for r in regs),
        "residents_est": sum(r["residents_est"] for r in regs),
        "water_saved_m3_90d": sum(r["water_saved_m3_90d"] for r in regs),
        "aed_saved_90d": sum(r["aed_saved_90d"] for r in regs),
        "leaks_detected_90d": sum(r["leaks_detected_90d"] for r in regs),
        "open_leaks": sum(r["open_leaks"] for r in regs),
        "critical_open": sum(r["critical_open"] for r in regs),
        "devices": sum(r["devices"] for r in regs),
        "staff_now": sum(r["staff_now"] for r in regs),
        "staff_required": sum(r["staff_required"] for r in regs),
    }
    base = sum(b["baseline_l_90d"] for b in p.buildings if b["status"] == "Live") or 1
    totals["desal_reduction_pct"] = round(totals["water_saved_m3_90d"] * 1000 / base * 100, 1)
    totals["devices_online_pct"] = round(
        sum(r["devices"] * r["devices_online_pct"] for r in regs) / max(1, totals["devices"]), 1)
    totals["sla_compliance_pct"] = round(
        sum(r["sla_compliance_pct"] * max(1, r["buildings_live"]) for r in regs) / max(1, sum(max(1, r["buildings_live"]) for r in regs)), 1)
    return {
        "disclaimer": "Simulated portfolio scaled from the pilot's simulated per-unit results. Planning figures, not market data.",
        "regions": regs,
        "totals": totals,
        "pilot_per_unit": p.pilot_per_unit,
    }


@app.get("/api/buildings")
def api_buildings(region: str = "ALL"):
    region = _region_ok(region)
    rows = get_engine().portfolio.buildings
    if region != "ALL":
        rows = [b for b in rows if b["region_id"] == region]
    return {"region": region, "buildings": rows}


@app.get("/api/ops")
def api_ops(region: str = "ALL"):
    region = _region_ok(region)
    p = get_engine().portfolio
    keep = (lambda r: True) if region == "ALL" else (lambda r: r["region_id"] == region)
    wos = [w for w in p.work_orders if keep(w)]
    crews = [c for c in p.crews if keep(c)]
    maint = [m for m in p.maintenance if keep(m)]
    weeks = []
    for wk in range(1, 5):
        items = [m for m in maint if m["week"] == wk]
        by_task: dict[str, dict] = {}
        for m in items:
            t = by_task.setdefault(m["task"], {"task": m["task"], "count": 0, "hours": 0.0})
            t["count"] += 1
            t["hours"] += m["hours"]
        weeks.append({"week": wk, "tasks": len(items), "hours": round(sum(m["hours"] for m in items), 1),
                      "by_task": sorted(by_task.values(), key=lambda x: -x["hours"])})
    plan = plan_workforce({e["id"]: e["installed"] for e in EMIRATES})
    people_needed_now = sum(w["crew_short"] for w in wos)
    return {
        "region": region,
        "summary": {
            "open_work_orders": len(wos),
            "critical": sum(1 for w in wos if w["severity"] == "critical"),
            "sla_at_risk": sum(1 for w in wos if w["sla_status"] in ("At risk", "Breached") or w.get("predicted_breach")),
            "waiting_for_crew": sum(1 for w in wos if w["status"] in ("New", "Waiting for crew")),
            "people_needed_now": people_needed_now,
            "crew_total": len(crews),
            "crew_available": sum(1 for c in crews if c["status"] == "Available"),
            "litres_lost_open": round(sum(w["litres_lost_so_far"] for w in wos), 0),
            "pm_tasks_28d": len(maint),
            "pm_hours_28d": round(sum(m["hours"] for m in maint), 1),
        },
        "work_orders": wos,
        "crews": crews,
        "maintenance_weeks": weeks,
        "upcoming_maintenance": maint[:14],
        "workforce_now": plan,
        "hiring_plan": rollout_hiring_plan(),
    }


@app.post("/api/ops/plan")
def api_ops_plan(req: WorkforcePlanRequest):
    by_region = req.buildings_by_region or {e["id"]: e["installed"] for e in EMIRATES}
    return plan_workforce(by_region, req.full_loop_share)


@app.get("/api/gtm")
def api_gtm():
    eng = get_engine()
    return {
        **gtm_content(),
        "pilot_per_unit": eng.portfolio.pilot_per_unit,
        "pilot_summary": eng.router_result.summary,
        "decalc_summary": eng.decalc_result.summary,
        "regions": [
            {"region_id": r["region_id"], "name": r["name"], "utility": r["utility"],
             "addressable": r["addressable_buildings"], "live": r["buildings_live"], "pipeline": r["buildings_pipeline"],
             "hardness_mgl": r["hardness_mgl"], "avg_building_age": r["avg_building_age"]}
            for r in eng.portfolio.regions
        ],
    }


# ---------------------------------------------------------------------------
# 24-hour solar-aware lookahead planner & algae harvest timing
# ---------------------------------------------------------------------------
@app.get("/api/planner")
def api_planner(day: int = 83, solar_share: float = 0.30):
    eng = get_engine()
    day = int(day)
    solar_share = float(solar_share)
    if not 0 <= day <= 89:
        raise HTTPException(status_code=422, detail="day must be 0-89")
    if not 0.0 <= solar_share <= 1.0:
        raise HTTPException(status_code=422, detail="solar_share must be 0-1")
    return {**eng.plan_day(day, solar_share), "season": eng.planner_summary}


@app.get("/api/algae/harvest")
def api_algae_harvest():
    return get_engine().harvest
