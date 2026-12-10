"""Regional roll-out, Field Operations & Go-To-Market model across the 7 emirates.

Everything here is a SIMULATED portfolio scaled from the pilot building's simulated
per-unit results. Building counts, staffing and pricing are planning assumptions
for the pitch, not market data. Each number is generated deterministically so the
dashboard is reproducible.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import numpy as np
import pandas as pd

from aquamind.config import WATER_TARIFF_AED_PER_M3

SIM_NOW = pd.Timestamp("2026-12-09 19:00:00")

EMIRATES = [
    {"id": "AUH", "name": "Abu Dhabi", "utility": "ADDC / AADC", "lon": 54.37, "lat": 24.47,
     "installed": 14, "pipeline": 20, "addressable": 3200, "hardness": 120, "age": 16, "travel": 1.35,
     "staff": {"technicians": 2, "plumbers": 2, "leak_specialists": 0},
     "districts": ["Al Reem Island", "Al Khalidiya", "Al Mushrif", "Khalifa City", "Mussafah", "Al Ain – Al Jimi", "Al Ain – Al Muwaiji"]},
    {"id": "DXB", "name": "Dubai", "utility": "DEWA", "lon": 55.27, "lat": 25.20,
     "installed": 18, "pipeline": 30, "addressable": 4800, "hardness": 125, "age": 15, "travel": 1.2,
     "staff": {"technicians": 3, "plumbers": 2, "leak_specialists": 1},
     "districts": ["Deira", "Bur Dubai", "Al Karama", "Al Qusais", "Dubai Marina", "JLT", "Al Nahda", "International City"]},
    {"id": "SHJ", "name": "Sharjah", "utility": "SEWA", "lon": 55.41, "lat": 25.32,
     "installed": 11, "pipeline": 18, "addressable": 2600, "hardness": 260, "age": 21, "travel": 1.2,
     "staff": {"technicians": 1, "plumbers": 1, "leak_specialists": 0},
     "districts": ["Al Majaz", "Al Nahda", "Al Taawun", "Al Khan", "Rolla", "Muwaileh"]},
    {"id": "AJM", "name": "Ajman", "utility": "Etihad WE", "lon": 55.47, "lat": 25.40,
     "installed": 5, "pipeline": 9, "addressable": 900, "hardness": 280, "age": 19, "travel": 1.1,
     "staff": {"technicians": 1, "plumbers": 1, "leak_specialists": 0},
     "districts": ["Al Nuaimiya", "Al Rashidiya", "Al Jurf"]},
    {"id": "UAQ", "name": "Umm Al Quwain", "utility": "Etihad WE", "lon": 55.60, "lat": 25.52,
     "installed": 2, "pipeline": 4, "addressable": 260, "hardness": 240, "age": 18, "travel": 1.15,
     "staff": {"technicians": 0, "plumbers": 1, "leak_specialists": 0},
     "districts": ["Al Salamah", "Al Raas"]},
    {"id": "RAK", "name": "Ras Al Khaimah", "utility": "Etihad WE", "lon": 55.95, "lat": 25.75,
     "installed": 4, "pipeline": 7, "addressable": 700, "hardness": 310, "age": 20, "travel": 1.3,
     "staff": {"technicians": 1, "plumbers": 1, "leak_specialists": 0},
     "districts": ["Al Nakheel", "Al Hamra", "Khuzam", "Al Dhait"]},
    {"id": "FUJ", "name": "Fujairah", "utility": "Etihad WE", "lon": 56.33, "lat": 25.13,
     "installed": 3, "pipeline": 6, "addressable": 420, "hardness": 220, "age": 18, "travel": 1.3,
     "staff": {"technicians": 1, "plumbers": 1, "leak_specialists": 0},
     "districts": ["Al Faseel", "Merashid", "Dibba Al Fujairah"]},
]
EMIRATE_BY_ID = {e["id"]: e for e in EMIRATES}

BUILDING_PREFIXES = ["Al Noor", "Al Waha", "Marina Oasis", "Creek View", "Palm Court", "Al Safa", "Golden Sands",
                     "Al Manara", "Blue Pearl", "Desert Rose", "Al Bustan", "Sea Breeze", "Al Zahra", "Falcon",
                     "Al Yasmeen", "Green Crescent", "Al Rimal", "Lulu", "Al Fajr", "Oasis Gate"]
BUILDING_SUFFIXES = ["Residences", "Tower", "Apartments", "Court", "Heights", "Building"]

LEAK_TYPES = {
    # key: (label, severity, share, loss L/h, crew list, hours on site)
    "burst": ("Pipe burst", "critical", 0.08, 1500.0, {"plumber": 2, "technician": 1}, 3.0),
    "tank_overflow": ("Roof-tank overflow (float valve)", "high", 0.14, 420.0, {"plumber": 1}, 1.5),
    "small_trickle": ("Night-time trickle", "high", 0.50, 130.0, {"plumber": 1, "technician": 1}, 2.5),
    "slow_drift": ("Slow drift (hidden riser leak)", "medium", 0.28, 240.0, {"leak_specialist": 1, "plumber": 1}, 4.0),
}
SLA_HOURS = {"critical": 2.0, "high": 8.0, "medium": 48.0}
LOCATIONS = ["Riser A – Floor {f}", "Riser B – Floor {f}", "Roof tank inlet / float valve", "Basement booster pump seal",
             "Ground tank inlet", "Floor {f} stack (building-level, no unit data)", "Podium irrigation line",
             "Cooling-tower makeup valve", "Greywater collection header – Floor {f}"]

# Preventive maintenance catalogue: (task, interval_days, hours, role, applies_to)
PM_TASKS = [
    ("Smart-meter & pressure sensor health check", 30, 0.5, "technician", "all"),
    ("Sensor calibration (flow, pressure, level)", 90, 1.5, "technician", "all"),
    ("Battery swap – wireless tank-level nodes", 365, 1.0, "technician", "all"),
    ("Algae reactor harvest & light-panel clean", 7, 1.5, "technician", "full"),
    ("Softener salt top-up / resin check", 30, 1.0, "technician", "full"),
    ("ECS electrode descale", 60, 1.5, "technician", "full"),
    ("UV lamp & quartz sleeve check", 90, 0.75, "technician", "full"),
    ("Pre-filter & screen replacement", 30, 0.75, "technician", "full"),
]
PRODUCTIVE_HOURS_PER_FTE_MONTH = 132.0  # 22 days x 8 h x 75% wrench time


@dataclass
class RegionalPortfolio:
    buildings: list[dict]
    regions: list[dict]
    work_orders: list[dict]
    crews: list[dict]
    maintenance: list[dict]
    pilot_per_unit: dict = field(default_factory=dict)


def _leaks_per_building_month(age: float) -> float:
    return float(np.clip(0.35 + 0.03 * (age - 15.0), 0.15, 1.0))


NEIGHBOURS = {"AUH": ["DXB"], "DXB": ["SHJ", "AUH"], "SHJ": ["DXB", "AJM"], "AJM": ["SHJ", "UAQ"],
              "UAQ": ["AJM", "RAK"], "RAK": ["UAQ", "FUJ"], "FUJ": ["RAK", "SHJ"]}


def _ai_dispatch(work_orders: list[dict], crews: list[dict]) -> None:
    """Greedy priority dispatch: most urgent job first, earliest-free crew of the right trade,
    borrowing from a neighbouring emirate (+1 h travel) when the home emirate has nobody."""
    free_at = {c["crew_id"]: 0.0 for c in crews}   # hours from now
    queue = {c["crew_id"]: [] for c in crews}
    for w in work_orders:
        picked, starts = [], []
        for role, cnt in w["crew_required"].items():
            for _ in range(cnt):
                best = None
                for reg, extra in [(w["region_id"], 0.0)] + [(n, 1.0) for n in NEIGHBOURS[w["region_id"]]]:
                    pool = [c for c in crews if c["region_id"] == reg and c["role"] == role and c["crew_id"] not in picked]
                    if pool:
                        c = min(pool, key=lambda c: free_at[c["crew_id"]])
                        t = free_at[c["crew_id"]] + extra
                        if best is None or t < best[1] - 0.5:
                            best = (c, t)
                if best:
                    picked.append(best[0]["crew_id"])
                    starts.append(best[1])
        travel = 0.75
        start = (max(starts) if starts else 0.0) + travel
        finish = start + w["est_hours_on_site"]
        for cid in picked:
            free_at[cid] = finish
            queue[cid].append(w["wo_id"])
        w["assigned_crew"] = picked
        w["crew_short"] = sum(w["crew_required"].values()) - len(picked)
        w["borrowed_crew"] = [cid for cid in picked if not cid.startswith(w["region_id"])]
        w["eta_hours"] = round(start, 1)
        w["eta_at"] = (SIM_NOW + pd.Timedelta(hours=start)).strftime("%H:%M")
        w["predicted_breach"] = start > w["hours_left"]
        if w["predicted_breach"] and w["severity"] == "critical":
            w["ai_action"] = "Remote-close riser valve now + call partner contractor (surge capacity)"
        elif w["predicted_breach"]:
            w["ai_action"] = "Crew ETA misses SLA → assign partner contractor or re-prioritise"
        elif w["borrowed_crew"]:
            w["ai_action"] = "Borrowing crew from neighbouring emirate"
        else:
            w["ai_action"] = "Auto-dispatched to nearest qualified crew"
        if w["crew_short"] > 0:
            w["status"] = "Waiting for crew"
        elif start <= travel + 0.01:
            w["status"] = "Crew en route"
        else:
            w["status"] = "Queued"
    for c in crews:
        q = queue[c["crew_id"]]
        c["jobs_queued"] = len(q)
        c["current_job"] = q[0] if q else None
        c["busy_until"] = (SIM_NOW + pd.Timedelta(hours=free_at[c["crew_id"]])).strftime("%H:%M") if q else None
        c["status"] = "On job" if q else "Available"


def plan_workforce(buildings_by_region: dict[str, float], full_loop_share: float = 0.4) -> dict:
    """Estimate monthly field hours and FTE by role for a given installed base per emirate."""
    rows = []
    corr_hours_per_leak = sum(
        LEAK_TYPES[k][2] * sum(LEAK_TYPES[k][4].values()) * LEAK_TYPES[k][5] for k in LEAK_TYPES
    )
    pm_all = sum(h * 30.0 / d for _, d, h, _, a in PM_TASKS if a == "all")
    pm_full = sum(h * 30.0 / d for _, d, h, _, a in PM_TASKS if a == "full")
    for e in EMIRATES:
        n = float(buildings_by_region.get(e["id"], 0.0))
        if n <= 0:
            rows.append({"region_id": e["id"], "region": e["name"], "buildings": 0, "hours_pm": 0, "hours_corrective": 0,
                         "fte": {"technicians": 0, "plumbers": 0, "leak_specialists": 0}, "fte_total": 0,
                         "current_staff": e["staff"], "gap": 0, "leaks_per_month": 0})
            continue
        leaks_m = n * _leaks_per_building_month(e["age"])
        pm_h = n * (pm_all + full_loop_share * pm_full) * e["travel"]
        corr_h = leaks_m * corr_hours_per_leak * e["travel"]
        # split corrective hours by role share in the leak catalogue
        role_h = {"plumber": 0.0, "technician": 0.0, "leak_specialist": 0.0}
        for k, (_, _, share, _, crew, hrs) in LEAK_TYPES.items():
            for role, cnt in crew.items():
                role_h[role] += leaks_m * share * cnt * hrs * e["travel"]
        # Workload-driven FTE, with a floor for 24/7 burst response (2-hour SLA needs an on-call rota)
        oncall_plumbers = 2 if n >= 5 else 1
        tech_fte = max(1, math.ceil((pm_h + role_h["technician"]) / PRODUCTIVE_HOURS_PER_FTE_MONTH))
        plumb_fte = max(oncall_plumbers, math.ceil(role_h["plumber"] / PRODUCTIVE_HOURS_PER_FTE_MONTH))
        spec_fte = max(1 if n >= 10 else 0, math.ceil(role_h["leak_specialist"] / PRODUCTIVE_HOURS_PER_FTE_MONTH)) if n >= 6 else 0
        fte = {"technicians": tech_fte, "plumbers": plumb_fte, "leak_specialists": spec_fte}
        total = sum(fte.values())
        current = sum(e["staff"].values())
        rows.append({
            "region_id": e["id"], "region": e["name"], "buildings": int(round(n)),
            "hours_pm": round(pm_h, 0), "hours_corrective": round(corr_h, 0),
            "leaks_per_month": round(leaks_m, 1), "fte": fte, "fte_total": total,
            "current_staff": e["staff"], "gap": total - current,
        })
    total_b = sum(r["buildings"] for r in rows)
    noc = max(2, math.ceil(total_b / 40.0))
    return {
        "assumptions": {
            "productive_hours_per_fte_month": PRODUCTIVE_HOURS_PER_FTE_MONTH,
            "full_loop_share": full_loop_share,
            "corrective_person_hours_per_leak": round(corr_hours_per_leak, 2),
            "pm_hours_per_building_month": {"leak_guard": round(pm_all, 2), "full_loop_extra": round(pm_full, 2)},
            "noc_rule": "1 remote-monitoring analyst per 40 buildings, minimum 2",
            "oncall_rule": "2 on-call plumbers per emirate with 5+ buildings (2-hour burst SLA, 24/7)",
        },
        "regions": rows,
        "noc_analysts": noc,
        "total_field_fte": sum(r["fte_total"] for r in rows),
        "total_current_staff": sum(sum(e["staff"].values()) for e in EMIRATES),
    }


def rollout_hiring_plan(full_loop_share: float = 0.4) -> list[dict]:
    """Quarterly roll-out: pipeline converts during 2027, then the base doubles in 2028."""
    quarters = ["Q1 2027", "Q2 2027", "Q3 2027", "Q4 2027", "Q1 2028", "Q2 2028", "Q3 2028", "Q4 2028"]
    out = []
    prev_fte = None
    for qi, q in enumerate(quarters):
        by_region = {}
        for e in EMIRATES:
            if qi < 4:
                b = e["installed"] + e["pipeline"] * (qi + 1) / 4.0
            else:
                end27 = e["installed"] + e["pipeline"]
                b = end27 * (1.0 + (qi - 3) / 4.0)
            by_region[e["id"]] = round(b)
        plan = plan_workforce(by_region, full_loop_share)
        fte = plan["total_field_fte"] + plan["noc_analysts"]
        out.append({
            "quarter": q,
            "buildings": sum(by_region.values()),
            "field_fte": plan["total_field_fte"],
            "noc_analysts": plan["noc_analysts"],
            "total_fte": fte,
            "new_hires": fte - prev_fte if prev_fte is not None else fte - (plan["total_current_staff"] + 2),
            "by_region_fte": {r["region_id"]: r["fte_total"] for r in plan["regions"]},
        })
        prev_fte = fte
    return out


def build_portfolio(router_summary: dict, leak_metrics: list[dict], decalc_summary: dict, seed: int = 2026) -> RegionalPortfolio:
    rng = np.random.default_rng(seed)
    units_pilot = 120.0
    reuse_per_unit = router_summary["greywater_reused_litres"] / units_pilot
    leak_per_unit = router_summary["leak_water_saved_litres"] / units_pilot
    baseline_per_unit = router_summary["baseline_mains_litres"] / units_pilot
    aed_per_unit = router_summary["total_dirhams_saved_aed"] / units_pilot
    gbr = next((m for m in leak_metrics if m["model_id"] == "forecast_gbr"), leak_metrics[-1])
    pilot_per_unit = {
        "reuse_l": round(reuse_per_unit, 1), "leak_saved_l": round(leak_per_unit, 1),
        "baseline_l": round(baseline_per_unit, 1), "aed_saved": round(aed_per_unit, 2),
    }

    buildings: list[dict] = []
    used_names: set[str] = set()
    for e in EMIRATES:
        for k in range(e["installed"] + e["pipeline"]):
            is_pilot = e["id"] == "AUH" and k == 0
            live = k < e["installed"]
            nm = "Al Noor Residences (Pilot)" if is_pilot else f"{rng.choice(BUILDING_PREFIXES)} {rng.choice(BUILDING_SUFFIXES)}"
            base_nm, n_try = nm, 2
            while nm in used_names:
                nm = f"{base_nm} {n_try}"
                n_try += 1
            used_names.add(nm)
            units = 120 if is_pilot else int(rng.integers(60, 230))
            age = 14 if is_pilot else int(np.clip(rng.normal(e["age"], 6), 3, 40))
            package = "Full Loop" if (is_pilot or rng.random() < 0.4) else "Leak Guard"
            district = "Al Reem Island" if is_pilot else str(rng.choice(e["districts"]))
            perf = 1.0 if is_pilot else float(np.clip(rng.normal(0.95, 0.12), 0.65, 1.2))
            age_factor = float(np.clip(1.0 + 0.06 * (age - 14), 0.7, 2.6))
            n_devices = 4 + units // 30 + (6 if package == "Full Loop" else 0)
            online = n_devices if not live else int(n_devices - (rng.random() < 0.18) * rng.integers(1, 3))
            leaks_90 = int(rng.poisson(_leaks_per_building_month(age) * 3.0)) if live else 0
            leak_saved = leak_per_unit * units * age_factor * perf if live else 0.0
            reuse = reuse_per_unit * units * perf if (live and package == "Full Loop") else 0.0
            baseline = baseline_per_unit * units * (1.0 + 0.02 * (age - 14))
            # Hardness factor: harder water -> more value from the decalc stage
            scale_kg = decalc_summary["scale_prevented_kg"] / units_pilot * units * (e["hardness"] / 180.0) if (live and package == "Full Loop") else 0.0
            saved = leak_saved + reuse
            buildings.append({
                "building_id": "BLDG-AL-NOOR" if is_pilot else f"BLDG-{e['id']}-{k + 1:03d}",
                "name": nm, "region_id": e["id"], "region": e["name"], "district": district,
                "units": units, "year_built": 2026 - age, "age_years": age, "package": package,
                "status": "Live" if live else "Pipeline", "is_pilot": is_pilot,
                "devices": n_devices, "devices_online": online,
                "leaks_detected_90d": leaks_90,
                "avg_detect_h": round(float(np.clip(rng.lognormal(math.log(1.6), 0.45), 0.25, 9.0)), 2) if live else None,
                "water_saved_l_90d": round(saved, 0),
                "baseline_l_90d": round(baseline, 0),
                "desal_reduction_pct": round(saved / baseline * 100.0, 1) if live else 0.0,
                "aed_saved_90d": round(saved / 1000.0 * WATER_TARIFF_AED_PER_M3, 0),
                "scale_prevented_kg_90d": round(scale_kg, 1),
                "hardness_mgl": int(e["hardness"] + rng.normal(0, 15)),
                "green_score": int(np.clip(55 + saved / baseline * 100.0 + rng.normal(0, 4), 30, 99)) if live else None,
            })

    # ----- Crews -----
    crews = []
    for e in EMIRATES:
        idx = 1
        s = e["staff"]
        for role, n in [("technician", s["technicians"]), ("plumber", s["plumbers"]), ("leak_specialist", s["leak_specialists"])]:
            for _ in range(n):
                crews.append({"crew_id": f"{e['id']}-{idx:02d}", "region_id": e["id"], "role": role,
                              "status": "Available", "current_job": None, "shift": "Day" if idx % 3 else "Night / on-call"})
                idx += 1

    # ----- Open leak work orders (live now) -----
    work_orders = []
    wo_n = 1
    type_keys = list(LEAK_TYPES.keys())
    type_p = np.array([LEAK_TYPES[k][2] for k in type_keys])
    type_p = type_p / type_p.sum()
    for b in buildings:
        if b["status"] != "Live":
            continue
        e = EMIRATE_BY_ID[b["region_id"]]
        p_open = float(np.clip(0.30 + 0.015 * (b["age_years"] - 15), 0.10, 0.60))
        n_open = int(rng.random() < p_open) + int(rng.random() < p_open * 0.25)
        for _ in range(n_open):
            lk = str(rng.choice(type_keys, p=type_p))
            label, sev, _, loss_lph, crew_need, hrs = LEAK_TYPES[lk]
            detected_ago = float(rng.uniform(0.1, SLA_HOURS[sev] * 0.6)) if rng.random() > 0.08 else float(SLA_HOURS[sev] * 1.1)
            detected = SIM_NOW - pd.Timedelta(hours=detected_ago)
            due = detected + pd.Timedelta(hours=SLA_HOURS[sev])
            remaining = (due - SIM_NOW).total_seconds() / 3600.0
            floor = int(rng.integers(2, 25))
            loc = str(rng.choice(LOCATIONS)).format(f=floor)
            work_orders.append({
                "wo_id": f"WO-{wo_n:04d}", "kind": "Leak", "building_id": b["building_id"], "building": b["name"],
                "region_id": e["id"], "region": e["name"], "district": b["district"],
                "lat": e["lat"], "lon": e["lon"],
                "issue": label, "leak_type": lk, "severity": sev, "location": loc,
                "detected_at": detected.strftime("%Y-%m-%d %H:%M"),
                "sla_hours": SLA_HOURS[sev], "due_at": due.strftime("%Y-%m-%d %H:%M"),
                "hours_left": round(remaining, 1),
                "sla_status": "Breached" if remaining < 0 else ("At risk" if remaining < SLA_HOURS[sev] * 0.25 else "On track"),
                "crew_required": crew_need, "people_required": sum(crew_need.values()),
                "est_hours_on_site": hrs, "loss_lph": loss_lph,
                "litres_lost_so_far": round(loss_lph * detected_ago * (0.3 if lk == "burst" else 1.0), 0),
                "status": "New", "assigned_crew": [], "crew_short": sum(crew_need.values()),
                "ai_reason": {
                    "burst": "Flow jumped above forecast with a >0.5 bar pressure drop → isolate riser valve first.",
                    "tank_overflow": "Roof-tank level stays at 100% while inlet flow continues → float valve stuck open.",
                    "small_trickle": "Night (2–4 AM) flow stayed above the occupancy-adjusted baseline for 3+ windows.",
                    "slow_drift": "Residual above forecast has grown steadily for several days → hidden riser leak; acoustic survey needed.",
                }[lk],
            })
            wo_n += 1
    sev_rank = {"critical": 0, "high": 1, "medium": 2}
    work_orders.sort(key=lambda w: (sev_rank[w["severity"]], w["hours_left"]))
    _ai_dispatch(work_orders, crews)

    # ----- Preventive maintenance calendar (next 28 days) -----
    maintenance = []
    for b in buildings:
        if b["status"] != "Live":
            continue
        for task, interval, hrs, role, applies in PM_TASKS:
            if applies == "full" and b["package"] != "Full Loop":
                continue
            offset = int(rng.integers(0, interval))
            d = offset
            while d < 28:
                when = (SIM_NOW.normalize() + pd.Timedelta(days=d + 1))
                maintenance.append({"date": when.strftime("%Y-%m-%d"), "week": int(d // 7) + 1, "task": task,
                                    "hours": hrs, "role": role, "building": b["name"], "building_id": b["building_id"],
                                    "region_id": b["region_id"], "region": b["region"]})
                d += interval
    maintenance.sort(key=lambda m: m["date"])

    # ----- Region aggregates -----
    regions = []
    plan_now = plan_workforce({e["id"]: e["installed"] for e in EMIRATES})
    plan_by_id = {r["region_id"]: r for r in plan_now["regions"]}
    for e in EMIRATES:
        bl = [b for b in buildings if b["region_id"] == e["id"] and b["status"] == "Live"]
        wos = [w for w in work_orders if w["region_id"] == e["id"]]
        dev = sum(b["devices"] for b in bl) or 1
        saved = sum(b["water_saved_l_90d"] for b in bl)
        base = sum(b["baseline_l_90d"] for b in bl) or 1
        staff_now = sum(e["staff"].values())
        need = plan_by_id[e["id"]]["fte_total"]
        staffing_ratio = staff_now / need if need else 1.0
        breached = sum(1 for w in wos if w["sla_status"] == "Breached")
        regions.append({
            "region_id": e["id"], "name": e["name"], "utility": e["utility"], "lon": e["lon"], "lat": e["lat"],
            "buildings_live": len(bl), "buildings_pipeline": e["pipeline"],
            "addressable_buildings": e["addressable"],
            "coverage_pct": round(len(bl) / e["addressable"] * 100.0, 2),
            "units_covered": sum(b["units"] for b in bl),
            "residents_est": int(sum(b["units"] for b in bl) * 2.4),
            "devices": dev, "devices_online_pct": round(sum(b["devices_online"] for b in bl) / dev * 100.0, 1),
            "water_saved_m3_90d": round(saved / 1000.0, 0),
            "desal_reduction_pct": round(saved / base * 100.0, 1),
            "aed_saved_90d": round(sum(b["aed_saved_90d"] for b in bl), 0),
            "leaks_detected_90d": sum(b["leaks_detected_90d"] for b in bl),
            "avg_detect_h": round(float(np.mean([b["avg_detect_h"] for b in bl])), 2) if bl else None,
            "open_leaks": len(wos), "critical_open": sum(1 for w in wos if w["severity"] == "critical"),
            "sla_breached": breached,
            "sla_compliance_pct": round(float(np.clip(99.0 - (1.0 - min(1.0, staffing_ratio)) * 22.0 - breached * 1.5, 70, 99.5)), 1),
            "staff_now": staff_now, "staff_required": need,
            "hardness_mgl": e["hardness"],
            "scale_prevented_kg_90d": round(sum(b["scale_prevented_kg_90d"] for b in bl), 1),
            "avg_building_age": round(float(np.mean([b["age_years"] for b in bl])), 1) if bl else None,
        })
    return RegionalPortfolio(buildings=buildings, regions=regions, work_orders=work_orders, crews=crews,
                             maintenance=maintenance, pilot_per_unit=pilot_per_unit)


def gtm_content() -> dict:
    """Go-to-market playbook content (proposed, for discussion)."""
    return {
        "insight": ("Utility networks are already efficient — DEWA reports ~4.4% network losses in Dubai. "
                    "The unmanaged waste sits AFTER the meter: inside older buildings (risers, roof tanks, "
                    "float valves, flush valves) where nobody watches the flow at night."),
        "segments": [
            {"name": "Older residential towers (pre-2005)", "where": "Deira, Bur Dubai, Al Nahda, Rolla, Al Nuaimiya",
             "pain": "Hidden riser leaks, roof-tank overflow, scale-blocked flush valves", "package": "Leak Guard → Full Loop",
             "buyer": "Owner / FM company", "priority": 1},
            {"name": "Facility-management companies", "where": "All emirates (portfolios of 20–200 buildings)",
             "pain": "Reactive call-outs, no visibility, SLA penalties", "package": "Leak Guard + Field Ops SaaS",
             "buyer": "FM operations director", "priority": 1},
            {"name": "Mosques, schools & government buildings", "where": "Nationwide",
             "pain": "Large clean greywater streams (ablution, sinks) going to sewer", "package": "Full Loop",
             "buyer": "Municipality / ministry estates", "priority": 2},
            {"name": "Hotels & serviced apartments", "where": "Dubai, Abu Dhabi, RAK",
             "pain": "Cooling-tower water + laundry greywater + ESG reporting", "package": "Full Loop",
             "buyer": "Engineering director / sustainability lead", "priority": 2},
            {"name": "New developments", "where": "Green-building rated projects (Al Sa'fat, Estidama)",
             "pain": "Need greywater reuse & smart metering to earn ratings", "package": "Full Loop at design stage",
             "buyer": "Developer / MEP consultant", "priority": 3},
        ],
        "packages": [
            {"name": "Leak Guard", "what": "Smart flow + pressure + tank-level sensors, AI leak alerts, crew dispatch",
             "hardware_aed": 12000, "saas_aed_unit_month": 2.5, "install_days": 1},
            {"name": "Full Loop", "what": "Leak Guard + algae bioreactor + decalcification + UV + smart routing",
             "hardware_aed": 325000, "saas_aed_unit_month": 12.0, "install_days": 21},
            {"name": "Shared Savings", "what": "Zero capex; AquaMind keeps 40% of verified savings for 7 years",
             "hardware_aed": 0, "saas_aed_unit_month": 0, "install_days": 21},
        ],
        "phases": [
            {"phase": "1. Prove", "when": "Q1 2027", "goal": "3 paid pilots (Dubai, Sharjah, Abu Dhabi)", "kpi": "Verified savings report per building"},
            {"phase": "2. Partner", "when": "Q2–Q3 2027", "goal": "2 FM companies + 1 utility innovation programme", "kpi": "50 buildings live"},
            {"phase": "3. Scale", "when": "Q4 2027 – 2028", "goal": "Northern Emirates + government estates", "kpi": "200+ buildings, regional crews"},
            {"phase": "4. Platform", "when": "2029+", "goal": "Utility smart-meter data integration, GCC expansion", "kpi": "Software-led margin > 60%"},
        ],
        "partners": [
            {"type": "Utilities", "names": "DEWA, SEWA, ADDC / AADC, Etihad WE", "role": "Smart-meter data access, customer referrals"},
            {"type": "FM companies", "names": "Portfolio operators", "role": "Channel + field labour partner"},
            {"type": "Plumbing contractors", "names": "Licensed local contractors per emirate", "role": "Surge capacity for repairs"},
            {"type": "Regulators", "names": "Municipalities, green-building programmes", "role": "Reuse permits, rating credits"},
        ],
        "policy_hook": ("UAE Water Security Strategy 2036: cut total water demand by 21% and raise treated-water "
                        "reuse to 95%."),
    }
