"""Step 3b: Decalcification (Softening) Stage - runs AFTER the algae bioreactor.

Why this stage exists
---------------------
Algae remove nitrogen, phosphorus and turbidity, but they do NOT remove calcium /
magnesium hardness. Hard reuse water scales cooling-tower fill, flush valves and
old galvanised risers. So the treatment train is:

    Greywater -> Screen -> Algae bioreactor -> Decalcification -> UV -> Treated tank -> Router

The AI picks, every hour and for each end-use stream, the cheapest softening mix
that meets that stream's hardness target:

* Ion exchange (IX, Na-cycle)      - ~95% removal, uses salt, makes regen brine, adds sodium
* Electrochemical softening (ECS)  - 45-70% removal (better when warm), electricity only, no salt
* Split-stream blending            - only a fraction f is softened and blended back
* Bypass                           - no softening when the stream does not need it

Bonus: algae photosynthesis raises pH, which precipitates a little CaCO3 inside the
reactor ("bio-induced calcification"), so the softener sees slightly softer water.

All figures are SIMULATED and indicative, not vendor performance guarantees.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import numpy as np
import pandas as pd

from aquamind.config import ELECTRICITY_TARIFF_AED_PER_KWH

# Hardness targets per end-use (mg/L as CaCO3)
HARDNESS_TARGETS_MGL = {
    "cooling": 60.0,     # soft makeup lets the tower run more cycles of concentration
    "flushing": 150.0,   # protects flush valves / cisterns in older buildings
    "irrigation": 300.0, # hardness is not a problem for landscape; sodium is
}
# Max sodium IX may add to irrigation water (mg/L) to protect soil structure (SAR)
IRRIGATION_MAX_ADDED_NA_MGL = 60.0

SALT_PRICE_AED_PER_KG = 0.65
IX_REMOVAL = 0.95
IX_ENERGY_KWH_M3 = 0.05
IX_SALT_KG_PER_KG_HARDNESS = 3.0       # NaCl per kg hardness (as CaCO3) removed
IX_REGEN_BRINE_FRACTION = 0.035        # m3 regen brine per m3 softened
NA_ADDED_PER_MGL_HARDNESS = 0.46       # mg/L Na added per mg/L CaCO3 exchanged
ECS_ENERGY_KWH_M3 = 0.55
ECS_ELECTRODE_WEAR_AED_M3 = 0.12
IX_RESIN_WEAR_AED_M3 = 0.08
TOWER_HARDNESS_LIMIT_MGL = 600.0       # calcium hardness the tower can hold with inhibitor
MAX_COC = 7.0
MIN_COC = 2.0

TECH_LABELS = {
    "bypass": "Bypass (no softening)",
    "ix": "Ion exchange (split-stream)",
    "ecs": "Electrochemical softening",
    "ecs_ix": "ECS + IX polish",
}


@dataclass
class DecalcResult:
    hourly_df: pd.DataFrame
    summary: dict
    tech_mix: list[dict]


def ecs_removal(temperature_c: float) -> float:
    """ECS removal rises with temperature (CaCO3 precipitates faster when warm)."""
    return float(np.clip(0.45 + 0.010 * (temperature_c - 20.0), 0.45, 0.70))


def bio_calcification_removal(ph: float) -> float:
    """Fraction of hardness precipitated inside the algae reactor due to pH rise."""
    return float(np.clip(0.02 + 0.09 * (ph - 7.4), 0.0, 0.15))


def langelier_index(ph: float, temp_c: float, ca_hardness: float, alkalinity: float = 120.0, tds: float = 450.0) -> float:
    """Langelier Saturation Index. >0 = scale-forming, <0 = corrosive."""
    ca = max(ca_hardness, 1.0)
    a = (math.log10(max(tds, 1.0)) - 1.0) / 10.0
    b = -13.12 * math.log10(temp_c + 273.0) + 34.55
    c = math.log10(ca) - 0.4
    d = math.log10(max(alkalinity, 1.0))
    phs = (9.3 + a + b) - (c + d)
    return round(ph - phs, 2)


def _candidates(h_in: float, temp_c: float) -> list[dict]:
    """Enumerate softening options with split-stream fractions 0..1."""
    out = [{"tech": "bypass", "fraction": 0.0, "h_out": h_in, "kwh_m3": 0.0, "salt_kg_m3": 0.0,
            "wear_aed_m3": 0.0, "na_added": 0.0, "brine_m3_m3": 0.0}]
    e_rem = ecs_removal(temp_c)
    for f in np.linspace(0.05, 1.0, 20):
        # IX split-stream
        removed = h_in * IX_REMOVAL * f
        out.append({
            "tech": "ix", "fraction": float(f), "h_out": h_in - removed,
            "kwh_m3": IX_ENERGY_KWH_M3 * f,
            "salt_kg_m3": removed / 1000.0 * IX_SALT_KG_PER_KG_HARDNESS,
            "wear_aed_m3": IX_RESIN_WEAR_AED_M3 * f,
            "na_added": removed * NA_ADDED_PER_MGL_HARDNESS,
            "brine_m3_m3": IX_REGEN_BRINE_FRACTION * f,
        })
        # ECS split-stream
        removed_e = h_in * e_rem * f
        out.append({
            "tech": "ecs", "fraction": float(f), "h_out": h_in - removed_e,
            "kwh_m3": ECS_ENERGY_KWH_M3 * f, "salt_kg_m3": 0.0,
            "wear_aed_m3": ECS_ELECTRODE_WEAR_AED_M3 * f, "na_added": 0.0, "brine_m3_m3": 0.0,
        })
        # Full ECS, then IX polish on fraction f
        h_mid = h_in * (1.0 - e_rem)
        removed_p = h_mid * IX_REMOVAL * f
        out.append({
            "tech": "ecs_ix", "fraction": float(f), "h_out": h_mid - removed_p,
            "kwh_m3": ECS_ENERGY_KWH_M3 + IX_ENERGY_KWH_M3 * f,
            "salt_kg_m3": removed_p / 1000.0 * IX_SALT_KG_PER_KG_HARDNESS,
            "wear_aed_m3": ECS_ELECTRODE_WEAR_AED_M3 + IX_RESIN_WEAR_AED_M3 * f,
            "na_added": removed_p * NA_ADDED_PER_MGL_HARDNESS,
            "brine_m3_m3": IX_REGEN_BRINE_FRACTION * f,
        })
    for c in out:
        c["cost_aed_m3"] = (c["kwh_m3"] * ELECTRICITY_TARIFF_AED_PER_KWH
                            + c["salt_kg_m3"] * SALT_PRICE_AED_PER_KG + c["wear_aed_m3"])
    return out


def choose_softening(h_in: float, temp_c: float, stream: str, target: float | None = None) -> dict:
    """Cheapest option meeting the stream's hardness target (and sodium limit for irrigation)."""
    target = HARDNESS_TARGETS_MGL[stream] if target is None else target
    cands = _candidates(h_in, temp_c)
    ok = [c for c in cands if c["h_out"] <= target + 1e-6
          and (stream != "irrigation" or c["na_added"] <= IRRIGATION_MAX_ADDED_NA_MGL)]
    if ok:
        best = min(ok, key=lambda c: (c["cost_aed_m3"], c["h_out"]))
        met = True
    else:
        best = min(cands, key=lambda c: (c["h_out"], c["cost_aed_m3"]))
        met = False
    return {**best, "target": target, "target_met": met}


def coc_for_makeup(h_makeup: float) -> float:
    return float(np.clip(TOWER_HARDNESS_LIMIT_MGL / max(h_makeup, 1.0), MIN_COC, MAX_COC))


def blowdown_saving_l(makeup_baseline_l: float, coc_base: float, coc_new: float) -> float:
    """Cooling tower mass balance: M = E*C/(C-1). Higher C -> less makeup for same evaporation."""
    evap = makeup_baseline_l * (coc_base - 1.0) / coc_base
    makeup_new = evap * coc_new / (coc_new - 1.0)
    return max(0.0, makeup_baseline_l - makeup_new)


def optimise_decalc(
    hardness_in_mgl: float = 180.0,
    temperature_c: float = 31.0,
    ph_after_algae: float = 7.9,
    cooling_l: float = 1350.0,
    flushing_l: float = 1650.0,
    irrigation_l: float = 2100.0,
    cooling_target: float | None = None,
    flushing_target: float | None = None,
    irrigation_target: float | None = None,
) -> dict:
    """Interactive single-hour decalcification optimisation for the dashboard."""
    bio = bio_calcification_removal(ph_after_algae)
    h_post_algae = hardness_in_mgl * (1.0 - bio)
    targets = {
        "cooling": cooling_target or HARDNESS_TARGETS_MGL["cooling"],
        "flushing": flushing_target or HARDNESS_TARGETS_MGL["flushing"],
        "irrigation": irrigation_target or HARDNESS_TARGETS_MGL["irrigation"],
    }
    flows = {"cooling": cooling_l, "flushing": flushing_l, "irrigation": irrigation_l}
    streams = []
    tot = {"kwh": 0.0, "salt": 0.0, "aed": 0.0, "brine": 0.0, "scale_kg": 0.0}
    always_ix_aed = 0.0
    for s in ["cooling", "flushing", "irrigation"]:
        pick = choose_softening(h_post_algae, temperature_c, s, targets[s])
        m3 = flows[s] / 1000.0
        full_ix = _candidates(h_post_algae, temperature_c)
        full_ix = [c for c in full_ix if c["tech"] == "ix" and abs(c["fraction"] - 1.0) < 1e-9][0]
        always_ix_aed += full_ix["cost_aed_m3"] * m3
        tot["kwh"] += pick["kwh_m3"] * m3
        tot["salt"] += pick["salt_kg_m3"] * m3
        tot["aed"] += pick["cost_aed_m3"] * m3
        tot["brine"] += pick["brine_m3_m3"] * m3 * 1000.0
        tot["scale_kg"] += (h_post_algae - pick["h_out"]) * m3 / 1000.0
        streams.append({
            "stream": s,
            "flow_l": round(flows[s], 0),
            "target_mgl": targets[s],
            "tech": pick["tech"],
            "tech_label": TECH_LABELS[pick["tech"]],
            "fraction_softened_pct": round(pick["fraction"] * 100.0, 0),
            "hardness_out_mgl": round(pick["h_out"], 1),
            "sodium_added_mgl": round(pick["na_added"], 1),
            "cost_aed_per_m3": round(pick["cost_aed_m3"], 3),
            "target_met": pick["target_met"],
        })

    coc_base = coc_for_makeup(hardness_in_mgl)
    coc_new = coc_for_makeup(streams[0]["hardness_out_mgl"])
    bd_saved = blowdown_saving_l(cooling_l, coc_base, coc_new)

    comparison = []
    for tech in ["ix", "ecs", "ecs_ix"]:
        c = [x for x in _candidates(h_post_algae, temperature_c) if x["tech"] == tech and abs(x["fraction"] - 1.0) < 1e-9][0]
        comparison.append({
            "tech": tech, "label": TECH_LABELS[tech],
            "hardness_out_mgl": round(c["h_out"], 1),
            "kwh_per_m3": round(c["kwh_m3"], 2),
            "salt_kg_per_m3": round(c["salt_kg_m3"], 3),
            "sodium_added_mgl": round(c["na_added"], 1),
            "cost_aed_per_m3": round(c["cost_aed_m3"], 3),
        })

    return {
        "inputs": {"hardness_in_mgl": hardness_in_mgl, "temperature_c": temperature_c, "ph_after_algae": ph_after_algae},
        "bio_calcification_pct": round(bio * 100.0, 1),
        "hardness_after_algae_mgl": round(h_post_algae, 1),
        "streams": streams,
        "totals": {
            "energy_kwh": round(tot["kwh"], 2),
            "salt_kg": round(tot["salt"], 2),
            "opex_aed": round(tot["aed"], 2),
            "always_full_ix_aed": round(always_ix_aed, 2),
            "ai_saving_pct": round((1 - tot["aed"] / always_ix_aed) * 100.0, 1) if always_ix_aed > 0 else 0.0,
            "regen_brine_l": round(tot["brine"], 1),
            "scale_prevented_kg": round(tot["scale_kg"], 3),
        },
        "cooling_tower": {
            "coc_without_softening": round(coc_base, 1),
            "coc_with_softening": round(coc_new, 1),
            "blowdown_saved_l": round(bd_saved, 0),
            # LSI of the makeup water at tower temperature (Ca hardness ~65% of total hardness)
            "lsi_makeup_before": langelier_index(7.9, 35.0, h_post_algae * 0.65),
            "lsi_makeup_after": langelier_index(7.9, 35.0, streams[0]["hardness_out_mgl"] * 0.65),
        },
        "technology_comparison": comparison,
    }


def simulate_90day_decalc(
    router_hourly_df: pd.DataFrame,
    algae_hourly_df: pd.DataFrame,
    base_hardness_mgl: float = 180.0,
    seed: int = 11,
) -> DecalcResult:
    """Run the AI softening policy hour-by-hour over the 90-day pilot."""
    rng = np.random.default_rng(seed)
    df = router_hourly_df[["timestamp", "routed_cooling_l", "routed_flushing_l", "routed_irrigation_l"]].merge(
        algae_hourly_df[["timestamp", "ph", "temperature_c"]], on="timestamp", how="left"
    )
    df["ph"] = df["ph"].fillna(7.7)
    df["temperature_c"] = df["temperature_c"].fillna(31.0)
    n = len(df)
    hrs = df["timestamp"].dt.hour.to_numpy()
    # Greywater hardness: base + laundry/detergent peaks + noise
    h_in = base_hardness_mgl * (1.0 + 0.08 * np.sin(2 * np.pi * (hrs - 9) / 24.0)) + rng.normal(0, 7.0, n)
    df["hardness_in_mgl"] = np.round(h_in, 1)

    rows = {k: np.zeros(n) for k in ["h_post", "h_cool", "h_flush", "h_irrig", "kwh", "salt", "aed",
                                     "aed_ix", "brine", "scale_kg", "bd_saved", "coc_base", "coc_new"]}
    tech_counter: dict[str, float] = {}
    cache: dict[tuple, dict] = {}
    for i in range(n):
        bio = bio_calcification_removal(float(df.at[i, "ph"]))
        hp = float(h_in[i]) * (1.0 - bio)
        temp = float(df.at[i, "temperature_c"])
        rows["h_post"][i] = hp
        flows = {"cooling": df.at[i, "routed_cooling_l"], "flushing": df.at[i, "routed_flushing_l"],
                 "irrigation": df.at[i, "routed_irrigation_l"]}
        for s, key in [("cooling", "h_cool"), ("flushing", "h_flush"), ("irrigation", "h_irrig")]:
            ck = (round(hp / 2.0), round(temp), s)
            if ck not in cache:
                cache[ck] = choose_softening(hp, temp, s)
            pick = cache[ck]
            m3 = float(flows[s]) / 1000.0
            rows[key][i] = pick["h_out"]
            rows["kwh"][i] += pick["kwh_m3"] * m3
            rows["salt"][i] += pick["salt_kg_m3"] * m3
            rows["aed"][i] += pick["cost_aed_m3"] * m3
            rows["brine"][i] += pick["brine_m3_m3"] * m3 * 1000.0
            rows["scale_kg"][i] += max(0.0, hp - pick["h_out"]) * m3 / 1000.0
            # 'always full IX' naive baseline
            removed = hp * IX_REMOVAL
            rows["aed_ix"][i] += (IX_ENERGY_KWH_M3 * ELECTRICITY_TARIFF_AED_PER_KWH
                                  + removed / 1000.0 * IX_SALT_KG_PER_KG_HARDNESS * SALT_PRICE_AED_PER_KG
                                  + IX_RESIN_WEAR_AED_M3) * m3
            label = TECH_LABELS[pick["tech"]]
            tech_counter[label] = tech_counter.get(label, 0.0) + float(flows[s])
        cb = coc_for_makeup(float(h_in[i]))
        cn = coc_for_makeup(rows["h_cool"][i])
        rows["coc_base"][i] = cb
        rows["coc_new"][i] = cn
        rows["bd_saved"][i] = blowdown_saving_l(float(flows["cooling"]), cb, cn)

    for k, v in rows.items():
        df[k] = np.round(v, 3)

    total_softened_l = float(df[["routed_cooling_l", "routed_flushing_l", "routed_irrigation_l"]].sum().sum())
    summary = {
        "disclaimer": "Simulated 90-day softening estimates for pilot BLDG-AL-NOOR; indicative only.",
        "avg_hardness_in_mgl": round(float(df["hardness_in_mgl"].mean()), 1),
        "avg_hardness_after_algae_mgl": round(float(df["h_post"].mean()), 1),
        "bio_calcification_pct": round(float((1 - df["h_post"].mean() / df["hardness_in_mgl"].mean()) * 100), 1),
        "avg_hardness_out_mgl": {
            "cooling": round(float(df.loc[df["routed_cooling_l"] > 0, "h_cool"].mean()), 1),
            "flushing": round(float(df.loc[df["routed_flushing_l"] > 0, "h_flush"].mean()), 1),
            "irrigation": round(float(df.loc[df["routed_irrigation_l"] > 0, "h_irrig"].mean()), 1),
        },
        "water_softened_l": round(total_softened_l, 0),
        "energy_kwh": round(float(df["kwh"].sum()), 1),
        "salt_kg": round(float(df["salt"].sum()), 1),
        "opex_aed": round(float(df["aed"].sum()), 2),
        "always_full_ix_opex_aed": round(float(df["aed_ix"].sum()), 2),
        "ai_opex_saving_pct": round((1 - df["aed"].sum() / df["aed_ix"].sum()) * 100.0, 1) if df["aed_ix"].sum() > 0 else 0.0,
        "regen_brine_l": round(float(df["brine"].sum()), 0),
        "scale_prevented_kg": round(float(df["scale_kg"].sum()), 1),
        "cooling_coc_before": round(float(df["coc_base"].mean()), 1),
        "cooling_coc_after": round(float(df["coc_new"].mean()), 1),
        "cooling_blowdown_saved_l": round(float(df["bd_saved"].sum()), 0),
        "targets_mgl": HARDNESS_TARGETS_MGL,
    }
    total = sum(tech_counter.values()) or 1.0
    tech_mix = [{"tech": k, "share_pct": round(v / total * 100.0, 1)}
                for k, v in sorted(tech_counter.items(), key=lambda kv: -kv[1])]
    return DecalcResult(hourly_df=df, summary=summary, tech_mix=tech_mix)
