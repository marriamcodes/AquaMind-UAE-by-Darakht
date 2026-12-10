"""Build a single self-contained HTML dashboard that opens with a double-click (no server).

    python tools/build_standalone.py            ->  standalone/AquaMind-UAE.html

All GET data is embedded. Routing, softening and workforce maths run in the browser.
Leak and algae AI results are precomputed on a grid, so those sliders snap to the nearest point.
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from aquamind import server as srv  # noqa: E402
from aquamind import decalcification as dc  # noqa: E402
from aquamind import regions as rg  # noqa: E402
from aquamind.algae_optimiser import FEATURE_COLS  # noqa: E402
from aquamind.config import (  # noqa: E402
    DESAL_BRINE_RATIO, DESAL_ENERGY_KWH_PER_M3, ELECTRICITY_TARIFF_AED_PER_KWH,
    QUALITY_THRESHOLDS_NTU, WATER_TARIFF_AED_PER_M3,
)


def _clean(o):
    if isinstance(o, dict):
        return {str(k): _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating, float)):
        v = float(o)
        return None if np.isnan(v) else v
    if isinstance(o, np.bool_):
        return bool(o)
    if isinstance(o, (pd.Timestamp,)):
        return o.isoformat()
    return o


def build() -> Path:
    t0 = time.time()
    eng = srv.get_engine()
    print("engine ready", round(time.time() - t0, 1), "s")

    get = {
        "/api/overview": srv.api_overview(),
        "/api/regions": srv.api_regions(),
        "/api/buildings": srv.api_buildings("ALL"),
        "/api/leak/overview": srv.api_leak_overview(),
        "/api/algae/overview": srv.api_algae_overview(),
        "/api/router/overview": srv.api_router_overview(),
        "/api/treatment/overview": srv.api_treatment_overview(),
        "/api/gtm": srv.api_gtm(),
        "ops": {r: srv.api_ops(r) for r in ["ALL"] + [e["id"] for e in rg.EMIRATES]},
        "csv": {n: srv.api_dataset_preview(n) for n in eng.datasets},
        "/api/algae/harvest": srv.api_algae_harvest(),
    }

    # ---- 24-h planner: every day at three solar shares (slider snaps) ----
    from aquamind.planner import plan_90_days, plan_day
    shares = [0.15, 0.30, 0.50]
    hourly = eng.router_result.hourly_df
    planner = {"shares": shares, "days": [], "season": []}
    for sh in shares:
        planner["days"].append([plan_day(hourly, di, sh) for di in range(int(len(hourly) // 24))])
        planner["season"].append(plan_90_days(hourly, sh))
    print("planner grid done", round(time.time() - t0, 1), "s")

    # ---- leak scenarios: 3 types x rates x start hours ----
    rates = [0.5, 1.0, 1.5, 2.2, 3.0, 4.5, 6.0, 8.0, 12.0, 16.0, 22.0, 28.0, 35.0]
    hours = [0.0, 1.5, 3.0, 4.0, 6.0, 9.0, 13.0, 16.0, 19.0, 22.0]

    def pack(res):
        s = res["series"]
        return {"a": [p["actual_lpm"] for p in s], "p": [p["pressure_bar"] for p in s],
                "f": "".join(str(p["pred_forecast"]) for p in s), "b": "".join(str(p["pred_baseline"]) for p in s),
                "d": res["detection_hours"], "al": res["alerts"]}

    none = eng.inject_leak(83, "none", 0.0, 1.5)
    leak = {
        "date": none["date"], "rates": rates, "hours": hours, "none": pack(none),
        "base": {"time": [p["time"] for p in none["series"]], "expected": [p["expected_lpm"] for p in none["series"]],
                 "occ": [p["occupancy_pct"] for p in none["series"]]},
        "runs": {lt: [[pack(eng.inject_leak(83, lt, r, h)) for h in hours] for r in rates]
                 for lt in ["small_trickle", "burst", "slow_drift"]},
    }
    print("leak grid done", round(time.time() - t0, 1), "s")

    # ---- algae: model predictions on temperature x inflow grid, 288 (light, mixing) candidates each ----
    lights = np.linspace(80.0, 760.0, 18)
    mixes = np.linspace(15.0, 92.0, 16)
    lg, mg = np.meshgrid(lights, mixes)
    gl, gm = lg.ravel(), mg.ravel()
    temps = [20.0, 22.0, 24.0, 26.0, 28.0, 30.0, 31.0, 32.0, 34.0, 35.0, 36.0, 38.0, 40.0, 42.0]
    inflows = [12.0, 20.0, 28.0, 36.0, 45.0, 55.0]
    ar = eng.algae_result
    grid = []
    for t in temps:
        row = []
        for i in inflows:
            X = pd.DataFrame({"temperature_c": t, "inflow_turbidity_ntu": i, "ph": 7.6, "algae_density": 1.45,
                              "light_intensity": np.append(gl, 620.0), "mixing_intensity": np.append(gm, 78.0)})[FEATURE_COLS]
            pt, pn, pp = ar.turbidity_model.predict(X), ar.nitrogen_model.predict(X), ar.phosphorus_model.predict(X)
            row.append({"t": np.round(pt[:-1], 3).tolist(), "n": np.round(pn[:-1], 2).tolist(), "p": np.round(pp[:-1], 2).tolist(),
                        "bt": float(pt[-1]), "bn": float(pn[-1]), "bp": float(pp[-1])})
        grid.append(row)
    algae = {"temps": temps, "inflows": inflows, "lights": np.round(gl, 3).tolist(), "mixes": np.round(gm, 3).tolist(), "grid": grid}

    data = {
        "built_at": time.strftime("%Y-%m-%d %H:%M"),
        "get": get, "leak": leak, "algae": algae, "planner": planner,
        "constants": {"tariff": WATER_TARIFF_AED_PER_M3, "desal_kwh_m3": DESAL_ENERGY_KWH_PER_M3, "brine_ratio": DESAL_BRINE_RATIO,
                      "elec_tariff": ELECTRICITY_TARIFF_AED_PER_KWH, "thresholds": QUALITY_THRESHOLDS_NTU},
        "decalc": {"IX_REMOVAL": dc.IX_REMOVAL, "IX_ENERGY_KWH_M3": dc.IX_ENERGY_KWH_M3, "IX_SALT_KG_PER_KG_HARDNESS": dc.IX_SALT_KG_PER_KG_HARDNESS,
                   "IX_RESIN_WEAR_AED_M3": dc.IX_RESIN_WEAR_AED_M3, "NA_ADDED_PER_MGL_HARDNESS": dc.NA_ADDED_PER_MGL_HARDNESS,
                   "IX_REGEN_BRINE_FRACTION": dc.IX_REGEN_BRINE_FRACTION, "ECS_ENERGY_KWH_M3": dc.ECS_ENERGY_KWH_M3,
                   "ECS_ELECTRODE_WEAR_AED_M3": dc.ECS_ELECTRODE_WEAR_AED_M3, "ELEC_TARIFF": ELECTRICITY_TARIFF_AED_PER_KWH,
                   "SALT_PRICE": dc.SALT_PRICE_AED_PER_KG, "IRRIG_MAX_NA": dc.IRRIGATION_MAX_ADDED_NA_MGL,
                   "TOWER_LIMIT": dc.TOWER_HARDNESS_LIMIT_MGL, "MIN_COC": dc.MIN_COC, "MAX_COC": dc.MAX_COC,
                   "TARGETS": dc.HARDNESS_TARGETS_MGL, "LABELS": dc.TECH_LABELS},
        "workforce": {
            "productive_hours": rg.PRODUCTIVE_HOURS_PER_FTE_MONTH,
            "emirates": [{"id": e["id"], "name": e["name"], "age": e["age"], "travel": e["travel"], "staff": e["staff"]} for e in rg.EMIRATES],
            "default_by_region": {e["id"]: e["installed"] for e in rg.EMIRATES},
            "leak_types": [{"key": k, "share": v[2], "crew": v[4], "hours": v[5]} for k, v in rg.LEAK_TYPES.items()],
            "pm_tasks": [{"task": t, "interval": d, "hours": h, "role": r, "applies": a} for t, d, h, r, a in rg.PM_TASKS],
            "assumptions": {k: v for k, v in rg.plan_workforce({}).get("assumptions", {}).items()
                            if k in ("productive_hours_per_fte_month", "noc_rule", "oncall_rule")},
        },
    }
    blob = json.dumps(_clean(data), separators=(",", ":"), allow_nan=False).replace("</", "<\\/")

    static = ROOT / "static"
    html = (static / "index.html").read_text(encoding="utf-8")
    css = (static / "styles.css").read_text(encoding="utf-8")
    app = (static / "app.js").read_text(encoding="utf-8")
    shim = (static / "standalone_shim.js").read_text(encoding="utf-8")
    upload = (static / "upload.js").read_text(encoding="utf-8")
    sample = json.dumps((static / "sample_meter_data.csv").read_text(encoding="utf-8")).replace("</", "<\\/")
    html = html.replace("</title>", "</title>\n  <meta name=\"claude:search\" content=\"An interactive water-management dashboard for buildings across the UAE, with a hover map of the seven emirates, leak detection, algae and decalcification treatment, smart water routing, field-operations dispatch and a go-to-market plan. Light-themed control-room style with KPI tiles, charts and tables. All data is simulated.\" />", 1)
    html = re.sub(r'\s*<link rel="preconnect"[^>]*>', "", html)
    html = re.sub(r'\s*<link href="https://fonts.googleapis.com[^>]*>', "", html)
    html = html.replace('<link rel="stylesheet" href="/static/styles.css" />', f"<style>\n{css}\n</style>")
    html = html.replace('<script src="/static/upload.js"></script>', f"<script>window.AQUAMIND_SAMPLE_CSV={sample};</script>\n<script>\n{upload}\n</script>")
    html = html.replace('<script src="/static/app.js"></script>',
                        f"<script>window.AQUAMIND_STATIC={blob};</script>\n<script>\n{shim}\n</script>\n<script>\n{app}\n</script>")
    out = ROOT / "standalone" / "AquaMind-UAE.html"
    out.parent.mkdir(exist_ok=True)
    out.write_text(html, encoding="utf-8")
    print(f"wrote {out} ({out.stat().st_size / 1e6:.2f} MB) in {time.time() - t0:.0f}s")
    return out


if __name__ == "__main__":
    build()
