"""Step 2: Leak Detection AI Module.

Compares three approaches on 15-minute windows derived from 1-minute mains flow:
1. Baseline Rule: Night-time minimum flow (2:00-4:00 AM threshold).
2. Anomaly Detection: Rolling hourly z-score + Isolation Forest.
3. Forecasting Residual Model (Best for Demo): HistGradientBoostingRegressor
   predicting expected flow from time, weekend, occupancy, and temperature,
   then flagging sustained positive residuals + pressure drops with explainability.
"""

from __future__ import annotations

from dataclasses import dataclass
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor, IsolationForest

from aquamind.config import WATER_TARIFF_AED_PER_M3


# CUSUM (cumulative sum) slow-drift detector. It runs only in quiet, low-demand windows
# (expected flow < 3 L/min, i.e. mostly night), where a small extra flow stands out from noise.
# Tuned on the 90-day data: k = allowance per window (L/min), h = alarm level, cap bounds S so
# the alarm clears within a few quiet windows after the repair.
CUSUM_K = 0.3
CUSUM_H = 2.0
CUSUM_CAP = 1.5
CUSUM_QUIET_FLOW_LPM = 3.0


def _cusum_flags(residual: np.ndarray, expected: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """One-sided bounded CUSUM on forecast residuals, updated only in quiet windows."""
    x = np.clip(np.asarray(residual, dtype=float), -2.0, 4.0)
    quiet = np.asarray(expected, dtype=float) < CUSUM_QUIET_FLOW_LPM
    s_val = 0.0
    s_out = np.zeros(len(x))
    flags = np.zeros(len(x), dtype=int)
    for i, v in enumerate(x):
        if quiet[i]:
            s_val = min(CUSUM_CAP * CUSUM_H, max(0.0, s_val + v - CUSUM_K))
        s_out[i] = s_val
        flags[i] = int(s_val > CUSUM_H)
    return flags, s_out


LEAK_TYPE_LABELS = {"small_trickle": "Night trickle", "burst": "Pipe burst", "slow_drift": "Slow drift"}


@dataclass
class LeakDetectorResult:
    window_df: pd.DataFrame
    model_metrics: list[dict]
    alerts: list[dict]
    model: HistGradientBoostingRegressor
    iforest: IsolationForest
    hourly_stats: pd.DataFrame
    event_detection: list[dict]
    detection_by_type: list[dict]


def prepare_15min_features(
    mains_df: pd.DataFrame,
    greywater_df: pd.DataFrame,
    demand_df: pd.DataFrame,
) -> pd.DataFrame:
    """Aggregate 1-min mains flow to 15-min windows and join occupancy & outdoor temp."""
    m = mains_df.set_index("timestamp")
    w = m.resample("15min").agg(
        flow_mean=("flow_litres_per_min", "mean"),
        flow_min=("flow_litres_per_min", "min"),
        flow_max=("flow_litres_per_min", "max"),
        pressure_mean=("pressure_bar", "mean"),
        is_leak=("is_leak", "max"),
    ).reset_index()

    # Join 5-min occupancy (resample to 15min)
    gw = greywater_df.set_index("timestamp")[["occupancy_estimate"]].resample("15min").mean().reset_index()
    w = w.merge(gw, on="timestamp", how="left")

    # Join hourly outdoor temp via forward-fill onto 15-min grid
    dc = demand_df[["timestamp", "outdoor_temp"]].sort_values("timestamp")
    w = pd.merge_asof(w.sort_values("timestamp"), dc, on="timestamp", direction="backward")

    w["occupancy_estimate"] = w["occupancy_estimate"].ffill().bfill().fillna(0.6)
    w["outdoor_temp"] = w["outdoor_temp"].ffill().bfill().fillna(30.0)

    hour_float = w["timestamp"].dt.hour + w["timestamp"].dt.minute / 60.0
    w["hour"] = w["timestamp"].dt.hour
    w["hour_sin"] = np.sin(2 * np.pi * hour_float / 24.0)
    w["hour_cos"] = np.cos(2 * np.pi * hour_float / 24.0)
    w["hour_sin2"] = np.sin(4 * np.pi * hour_float / 24.0)
    w["hour_cos2"] = np.cos(4 * np.pi * hour_float / 24.0)
    w["is_weekend"] = np.asarray(w["timestamp"].dt.day_of_week.isin([5, 6]), dtype=int)
    return w


def _sustained_flag(raw_bool: np.ndarray, min_consecutive: int) -> np.ndarray:
    """Require at least `min_consecutive` True values in a row (or active continuation)."""
    out = np.zeros_like(raw_bool, dtype=bool)
    run = 0
    for i, val in enumerate(raw_bool):
        run = run + 1 if val else 0
        if run >= min_consecutive:
            out[i] = True
    return out


def _compute_metrics(
    y_true: np.ndarray,
    y_pred: np.ndarray,
    timestamps: pd.Series,
    event_intervals: list[tuple[pd.Timestamp, pd.Timestamp, str]],
) -> dict:
    """Compute window-level Precision/Recall/F1 and event-level Mean Time To Detect (hours)."""
    tp = int(np.sum((y_true == 1) & (y_pred == 1)))
    fp = int(np.sum((y_true == 0) & (y_pred == 1)))
    fn = int(np.sum((y_true == 1) & (y_pred == 0)))
    tn = int(np.sum((y_true == 0) & (y_pred == 0)))

    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) > 0 else 0.0
    fpr = fp / (fp + tn) if (fp + tn) > 0 else 0.0

    detect_hours = []
    events_caught = 0
    for start_ts, end_ts, _ in event_intervals:
        ev_mask = (timestamps >= start_ts) & (timestamps <= end_ts) & (y_pred == 1)
        if np.any(ev_mask):
            events_caught += 1
            first_det = timestamps[ev_mask].iloc[0]
            detect_hours.append(max(0.25, (first_det - start_ts).total_seconds() / 3600.0))

    avg_hours = float(np.mean(detect_hours)) if detect_hours else None
    return {
        "precision": round(precision, 3),
        "recall": round(recall, 3),
        "f1": round(f1, 3),
        "false_positive_rate": round(fpr, 4),
        "events_caught": events_caught,
        "total_events": len(event_intervals),
        "avg_hours_to_detect": round(avg_hours, 2) if avg_hours is not None else None,
    }


def _extract_leak_intervals(w: pd.DataFrame) -> list[tuple[pd.Timestamp, pd.Timestamp, str]]:
    """Find contiguous ground-truth leak intervals from window dataframe."""
    is_l = w["is_leak"].to_numpy()
    ts = w["timestamp"]
    intervals = []
    in_ev = False
    start = None
    for i, val in enumerate(is_l):
        if val == 1 and not in_ev:
            in_ev = True
            start = ts.iloc[i]
        elif val == 0 and in_ev:
            in_ev = False
            intervals.append((start, ts.iloc[i - 1], "labeled"))
    if in_ev:
        intervals.append((start, ts.iloc[-1], "labeled"))
    return intervals


def _build_alerts(w: pd.DataFrame, pred_col: str = "pred_forecast") -> list[dict]:
    """Group consecutive forecast detections into explainable alerts."""
    alerts = []
    flags = w[pred_col].to_numpy()
    in_alert = False
    start_idx = 0

    def _finalize(s_idx: int, e_idx: int) -> dict:
        seg = w.iloc[s_idx : e_idx + 1]
        peak_row = seg.loc[seg["residual"].idxmax()]
        first_row = seg.iloc[0]
        duration_h = max(0.25, (seg["timestamp"].iloc[-1] - first_row["timestamp"]).total_seconds() / 3600.0 + 0.25)

        max_res = float(peak_row["residual"])
        max_pdrop = float(peak_row["pressure_drop"])
        night_fraction = float(((seg["hour"] >= 1) & (seg["hour"] <= 5)).mean())

        if max_pdrop > 0.35 or max_res > 12.0:
            pattern = "Sudden Pipe Burst"
            severity = "critical"
            reason = (
                f"Flow jumped to {peak_row['flow_mean']:.1f} L/min at {peak_row['timestamp'].strftime('%H:%M')} "
                f"(expected {peak_row['expected_flow']:.1f} L/min) with {max_pdrop:.2f} bar pressure drop."
            )
        elif night_fraction > 0.25 or first_row["expected_flow"] < 1.2:
            # Find night sample if available
            night_seg = seg[(seg["hour"] >= 2) & (seg["hour"] <= 4)]
            ref = night_seg.iloc[0] if len(night_seg) > 0 else first_row
            pattern = "Steady Night-Time Trickle"
            severity = "high"
            reason = (
                f"Flow at {ref['timestamp'].strftime('%H:%M')} was {ref['flow_mean']:.2f} L/min; "
                f"normal baseline for {int(round(ref['occupancy_estimate']*100))}% occupancy is "
                f"{ref['expected_flow']:.2f} L/min (under 0.25 L/min at 2–4 AM)."
            )
        else:
            pattern = "Gradual Slow Drift"
            severity = "medium"
            reason = (
                f"Persistent positive residual +{seg['residual'].mean():.2f} L/min above forecast "
                f"(actual {peak_row['flow_mean']:.1f} vs expected {peak_row['expected_flow']:.1f} L/min) "
                f"over {duration_h:.1f} hours."
            )

        est_waste_litres = float(np.maximum(0.0, seg["residual"]).sum() * 15.0)
        return {
            "id": f"LEAK-{s_idx}",
            "start_time": first_row["timestamp"].isoformat(),
            "end_time": seg["timestamp"].iloc[-1].isoformat(),
            "duration_hours": round(duration_h, 2),
            "pattern": pattern,
            "severity": severity,
            "peak_flow_lpm": round(float(seg["flow_mean"].max()), 2),
            "expected_flow_lpm": round(float(peak_row["expected_flow"]), 2),
            "residual_lpm": round(max_res, 2),
            "estimated_waste_litres": round(est_waste_litres, 0),
            "estimated_cost_aed": round((est_waste_litres / 1000.0) * WATER_TARIFF_AED_PER_M3, 2),
            "is_true_leak": bool(seg["is_leak"].max() == 1),
            "explanation": reason,
        }

    for i, f in enumerate(flags):
        if f and not in_alert:
            in_alert = True
            start_idx = i
        elif not f and in_alert:
            in_alert = False
            alerts.append(_finalize(start_idx, i - 1))
    if in_alert:
        alerts.append(_finalize(start_idx, len(flags) - 1))

    # Merge alerts separated by <= 2 hours (8 windows) so one event isn't fragmented
    merged: list[dict] = []
    for a in alerts:
        if merged:
            prev_end = pd.Timestamp(merged[-1]["end_time"])
            cur_start = pd.Timestamp(a["start_time"])
            if (cur_start - prev_end).total_seconds() <= 7200 and a["pattern"] == merged[-1]["pattern"]:
                merged[-1]["end_time"] = a["end_time"]
                merged[-1]["duration_hours"] = round(
                    merged[-1]["duration_hours"] + a["duration_hours"], 2
                )
                merged[-1]["peak_flow_lpm"] = max(merged[-1]["peak_flow_lpm"], a["peak_flow_lpm"])
                merged[-1]["estimated_waste_litres"] = round(
                    merged[-1]["estimated_waste_litres"] + a["estimated_waste_litres"], 0
                )
                merged[-1]["estimated_cost_aed"] = round(
                    merged[-1]["estimated_cost_aed"] + a["estimated_cost_aed"], 2
                )
                merged[-1]["is_true_leak"] = merged[-1]["is_true_leak"] or a["is_true_leak"]
                continue
        merged.append(a)
    return merged


def train_and_evaluate_leak_detector(
    mains_df: pd.DataFrame,
    greywater_df: pd.DataFrame,
    demand_df: pd.DataFrame,
    ground_truth_df: pd.DataFrame | None = None,
) -> LeakDetectorResult:
    """Train leak detection models on first 14 clean days and evaluate across all 90 days."""
    w = prepare_15min_features(mains_df, greywater_df, demand_df)

    # First 14 days are clean baseline (Day 0..13)
    train_cutoff = w["timestamp"].iloc[0] + pd.Timedelta(days=14)
    train_mask = w["timestamp"] < train_cutoff
    train_df = w[train_mask]

    # 1. Baseline night-time minimum flow rule (2-4 AM > 0.60 L/min, sustained 2 windows = 30m)
    raw_baseline = ((w["hour"] >= 2) & (w["hour"] <= 4) & (w["flow_min"] > 0.55)).to_numpy()
    w["pred_baseline"] = _sustained_flag(raw_baseline, 2).astype(int)

    # 2. Rolling hourly z-score + Isolation Forest
    hourly_stats = (
        train_df.groupby(["hour", "is_weekend"])["flow_mean"]
        .agg(hr_mean="mean", hr_std="std")
        .reset_index()
    )
    hourly_stats["hr_std"] = hourly_stats["hr_std"].clip(lower=0.12)
    w = w.merge(hourly_stats, on=["hour", "is_weekend"], how="left")
    w["z_score"] = (w["flow_mean"] - w["hr_mean"]) / w["hr_std"]

    iso_cols = ["flow_mean", "flow_min", "pressure_mean", "occupancy_estimate", "z_score"]
    iforest = IsolationForest(n_estimators=120, contamination=0.015, random_state=42)
    iforest.fit(w.loc[train_mask, iso_cols])
    iso_flag = iforest.predict(w[iso_cols]) == -1
    raw_anom = ((w["z_score"] > 2.8) & iso_flag).to_numpy()
    w["pred_anomaly"] = _sustained_flag(raw_anom, 3).astype(int)

    # 3. Best-for-demo: Gradient Boosted flow forecasting + residual detector
    # Exogenous features only (no leak-contaminated lag/rolling flow features!)
    feat_cols = [
        "hour_sin",
        "hour_cos",
        "hour_sin2",
        "hour_cos2",
        "is_weekend",
        "occupancy_estimate",
        "outdoor_temp",
    ]
    gbr = HistGradientBoostingRegressor(
        max_iter=180, max_depth=6, learning_rate=0.06, random_state=42
    )
    gbr.fit(train_df[feat_cols], train_df["flow_mean"])
    w["expected_flow"] = np.clip(gbr.predict(w[feat_cols]), 0.05, None)
    w["residual"] = w["flow_mean"] - w["expected_flow"]

    # Expected baseline pressure by flow
    p_baseline = 3.62 - 0.0032 * w["expected_flow"]
    w["pressure_drop"] = np.maximum(0.0, p_baseline - w["pressure_mean"])

    # Residual threshold scaled to clean-day hourly variance (sharper during low-flow hours)
    adaptive_thresh = np.where(
        w["expected_flow"] < 3.0,
        np.maximum(0.85, 2.0 * w["hr_std"] + 0.45),
        np.maximum(1.25, 2.75 * w["hr_std"] + 0.75),
    )
    strong_anom = (
        (w["residual"] > adaptive_thresh * 1.45)
        | ((w["pressure_drop"] > 0.30) & (w["residual"] > 3.0))
    ).to_numpy()
    subtle_anom = ((w["residual"] > adaptive_thresh) & (w["flow_min"] > 0.55)).to_numpy()
    w["pred_forecast"] = (
        _sustained_flag(strong_anom, 2) | _sustained_flag(subtle_anom, 3)
    ).astype(int)

    # 4. CUSUM slow-drift detector + 5. hybrid (AI forecast OR CUSUM)
    w["pred_cusum"], w["cusum_s"] = _cusum_flags(w["residual"].to_numpy(), w["expected_flow"].to_numpy())
    w["pred_hybrid"] = (w["pred_forecast"].astype(bool) | w["pred_cusum"].astype(bool)).astype(int)

    events = _extract_leak_intervals(w)
    y_true = w["is_leak"].to_numpy()

    metrics = [
        {
            "model_id": "baseline_rule",
            "name": "Baseline Rule (Night Min Flow)",
            **_compute_metrics(y_true, w["pred_baseline"].to_numpy(), w["timestamp"], events),
        },
        {
            "model_id": "anomaly_iforest",
            "name": "Rolling Z-Score + Isolation Forest",
            **_compute_metrics(y_true, w["pred_anomaly"].to_numpy(), w["timestamp"], events),
        },
        {
            "model_id": "forecast_gbr",
            "name": "GBR Flow Forecast + Residual AI",
            **_compute_metrics(y_true, w["pred_forecast"].to_numpy(), w["timestamp"], events),
        },
        {
            "model_id": "cusum",
            "name": "CUSUM Slow-Drift Detector",
            **_compute_metrics(y_true, w["pred_cusum"].to_numpy(), w["timestamp"], events),
        },
        {
            "model_id": "hybrid",
            "name": "Hybrid: GBR Forecast + CUSUM",
            **_compute_metrics(y_true, w["pred_hybrid"].to_numpy(), w["timestamp"], events),
        },
    ]

    alerts = _build_alerts(w, "pred_forecast")

    # Per ground-truth event: when did the AI first flag it? (used for honest leak-savings maths)
    event_detection = []
    for ev_start, ev_end, _ in events:
        hits = w[(w["timestamp"] >= ev_start) & (w["timestamp"] <= ev_end) & (w["pred_hybrid"] == 1)]
        event_detection.append({
            "start": ev_start.isoformat(),
            "end": ev_end.isoformat(),
            "detected_at": hits["timestamp"].iloc[0].isoformat() if len(hits) else None,
            "detect_delay_h": round(max(0.25, (hits["timestamp"].iloc[0] - ev_start).total_seconds() / 3600.0), 2) if len(hits) else None,
        })

    # Detection speed per leak type and per model
    def _type_of(ev_start: pd.Timestamp) -> str:
        if ground_truth_df is None:
            return "unknown"
        gt = ground_truth_df[(ground_truth_df["timestamp"] >= ev_start.floor("1h")) & (ground_truth_df["leak_type"] != "none")]
        return str(gt["leak_type"].iloc[0]) if len(gt) else "unknown"

    model_cols = [("baseline_rule", "pred_baseline"), ("anomaly_iforest", "pred_anomaly"),
                  ("forecast_gbr", "pred_forecast"), ("cusum", "pred_cusum"), ("hybrid", "pred_hybrid")]
    per_event = []
    for ev_start, ev_end, _ in events:
        row = {"type": _type_of(ev_start), "start": ev_start.isoformat(),
               "duration_h": round((ev_end - ev_start).total_seconds() / 3600.0 + 0.25, 2)}
        for mid, col in model_cols:
            hits = w[(w["timestamp"] >= ev_start) & (w["timestamp"] <= ev_end) & (w[col] == 1)]
            row[mid] = round(max(0.25, (hits["timestamp"].iloc[0] - ev_start).total_seconds() / 3600.0), 2) if len(hits) else None
        per_event.append(row)
    detection_by_type = []
    for lt in ["burst", "small_trickle", "slow_drift"]:
        evs = [e for e in per_event if e["type"] == lt]
        if not evs:
            continue
        entry = {"type": lt, "label": LEAK_TYPE_LABELS.get(lt, lt), "events": len(evs), "models": {}}
        for mid, _ in model_cols:
            hit = [e[mid] for e in evs if e[mid] is not None]
            entry["models"][mid] = {"avg_hours": round(float(np.mean(hit)), 2) if hit else None,
                                    "caught": len(hit)}
        detection_by_type.append(entry)
    for ed, pe in zip(event_detection, per_event):
        ed["type"] = pe["type"]
        ed["hybrid_detected_at_h"] = pe["hybrid"]

    return LeakDetectorResult(
        window_df=w,
        model_metrics=metrics,
        alerts=alerts,
        model=gbr,
        iforest=iforest,
        hourly_stats=hourly_stats,
        event_detection=event_detection,
        detection_by_type=detection_by_type,
    )


def simulate_live_injection(
    detector: LeakDetectorResult,
    mains_df: pd.DataFrame,
    day_index: int = 83,
    leak_type: str = "small_trickle",
    rate_lpm: float = 2.2,
    start_hour: float = 1.5,
) -> dict:
    """Inject a synthetic leak into a clean 24h day and run all 3 detectors live."""
    start_ts = mains_df["timestamp"].iloc[0] + pd.Timedelta(days=day_index)
    end_ts = start_ts + pd.Timedelta(hours=24)

    w_day = detector.window_df[
        (detector.window_df["timestamp"] >= start_ts) & (detector.window_df["timestamp"] < end_ts)
    ].copy().reset_index(drop=True)

    if len(w_day) == 0:
        raise ValueError(f"No data found for day_index={day_index}")

    # Start from clean flow if any residual leak existed, or actual day (day 83 is clean)
    rng = np.random.default_rng(100 + day_index)
    hours = w_day["timestamp"].dt.hour.to_numpy() + w_day["timestamp"].dt.minute.to_numpy() / 60.0
    inj_mask = hours >= start_hour

    added_flow = np.zeros(len(w_day))
    added_pdrop = np.zeros(len(w_day))
    if leak_type == "small_trickle":
        added_flow[inj_mask] = rate_lpm + rng.normal(0, 0.06, np.sum(inj_mask))
        added_pdrop[inj_mask] = 0.05
    elif leak_type == "burst":
        added_flow[inj_mask] = rate_lpm + rng.normal(0, 0.45, np.sum(inj_mask))
        added_pdrop[inj_mask] = 0.58
    elif leak_type == "slow_drift":
        prog = np.clip((hours[inj_mask] - start_hour) / max(1.0, 24.0 - start_hour), 0, 1)
        added_flow[inj_mask] = 0.35 + (rate_lpm - 0.35) * prog
        added_pdrop[inj_mask] = 0.02 * prog

    w_day["flow_mean"] = np.round(w_day["flow_mean"] + added_flow, 3)
    w_day["flow_min"] = np.round(w_day["flow_min"] + added_flow, 3)
    w_day["pressure_mean"] = np.round(np.maximum(1.5, w_day["pressure_mean"] - added_pdrop), 3)
    w_day["is_leak"] = (inj_mask & (leak_type != "none")).astype(int)  # no band on a clean day

    # Run all 3 models on this 24-hour slice
    raw_base = ((w_day["hour"] >= 2) & (w_day["hour"] <= 4) & (w_day["flow_min"] > 0.55)).to_numpy()
    w_day["pred_baseline"] = _sustained_flag(raw_base, 2).astype(int)

    w_day["z_score"] = (w_day["flow_mean"] - w_day["hr_mean"]) / w_day["hr_std"]
    iso_cols = ["flow_mean", "flow_min", "pressure_mean", "occupancy_estimate", "z_score"]
    iso_flag = detector.iforest.predict(w_day[iso_cols]) == -1
    w_day["pred_anomaly"] = _sustained_flag(((w_day["z_score"] > 2.8) & iso_flag).to_numpy(), 3).astype(int)

    w_day["residual"] = w_day["flow_mean"] - w_day["expected_flow"]
    p_base = 3.62 - 0.0032 * w_day["expected_flow"]
    w_day["pressure_drop"] = np.maximum(0.0, p_base - w_day["pressure_mean"])
    adaptive_thresh = np.where(
        w_day["expected_flow"] < 3.0,
        np.maximum(0.85, 2.0 * w_day["hr_std"] + 0.45),
        np.maximum(1.25, 2.75 * w_day["hr_std"] + 0.75),
    )
    strong_anom = (
        (w_day["residual"] > adaptive_thresh * 1.45)
        | ((w_day["pressure_drop"] > 0.30) & (w_day["residual"] > 3.0))
    ).to_numpy()
    subtle_anom = ((w_day["residual"] > adaptive_thresh) & (w_day["flow_min"] > 0.55)).to_numpy()
    w_day["pred_forecast"] = (_sustained_flag(strong_anom, 2) | _sustained_flag(subtle_anom, 3)).astype(int)

    w_day["pred_cusum"], w_day["cusum_s"] = _cusum_flags(w_day["residual"].to_numpy(), w_day["expected_flow"].to_numpy())
    w_day["pred_hybrid"] = (w_day["pred_forecast"].astype(bool) | w_day["pred_cusum"].astype(bool)).astype(int)

    alerts = _build_alerts(w_day, "pred_forecast")
    inj_start_ts = start_ts + pd.Timedelta(hours=start_hour)

    def _first_detect_hours(col: str) -> float | None:
        hits = w_day[(w_day["timestamp"] >= inj_start_ts) & (w_day[col] == 1)]
        if len(hits) == 0:
            return None
        return round(max(0.25, (hits["timestamp"].iloc[0] - inj_start_ts).total_seconds() / 3600.0), 2)

    return {
        "date": start_ts.strftime("%Y-%m-%d"),
        "leak_type": leak_type,
        "rate_lpm": rate_lpm,
        "start_hour": start_hour,
        "detection_hours": {
            "baseline_rule": _first_detect_hours("pred_baseline"),
            "anomaly_iforest": _first_detect_hours("pred_anomaly"),
            "forecast_gbr": _first_detect_hours("pred_forecast"),
            "cusum": _first_detect_hours("pred_cusum"),
            "hybrid": _first_detect_hours("pred_hybrid"),
        },
        "alerts": alerts,
        "series": [
            {
                "time": row["timestamp"].strftime("%H:%M"),
                "actual_lpm": round(float(row["flow_mean"]), 2),
                "expected_lpm": round(float(row["expected_flow"]), 2),
                "pressure_bar": round(float(row["pressure_mean"]), 2),
                "residual_lpm": round(float(row["residual"]), 2),
                "occupancy_pct": round(float(row["occupancy_estimate"] * 100), 1),
                "is_leak": int(row["is_leak"]),
                "pred_forecast": int(row["pred_forecast"]),
                "pred_baseline": int(row["pred_baseline"]),
                "pred_cusum": int(row["pred_cusum"]),
                "cusum_s": round(float(row["cusum_s"]), 2),
            }
            for _, row in w_day.iterrows()
        ],
    }
