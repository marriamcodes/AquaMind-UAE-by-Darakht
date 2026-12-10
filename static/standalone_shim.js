/* Offline API for the single-file build (tools/build_standalone.py).
   GET endpoints return data embedded at build time.
   POST endpoints run in the browser: routing, softening and workforce maths are exact ports
   of the Python; leak and algae AI results are looked up from a precomputed grid (sliders snap). */
(function () {
  const D = window.AQUAMIND_STATIC;
  const clip = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
  const round = (v, d = 0) => { const f = 10 ** d; return Math.round(v * f) / f; };
  const nearestIdx = (arr, v) => arr.reduce((bi, x, i) => (Math.abs(x - v) < Math.abs(arr[bi] - v) ? i : bi), 0);

  /* ---------- router (exact: LP weights are strictly ordered, so greedy == optimum) ---------- */
  function routerSolve(b) {
    const k = D.constants, t = b.treated_turbidity_ntu, th = k.thresholds;
    const ok = { c: t <= th.cooling, f: t <= th.flushing, i: t <= th.irrigation };
    let avail = Math.max(0, b.available_treated_l);
    const xc = Math.min(ok.c ? Math.max(0, b.cooling_demand_l) : 0, avail); avail -= xc;
    const xf = Math.min(ok.f ? Math.max(0, b.flushing_demand_l) : 0, avail); avail -= xf;
    const xi = Math.min(ok.i ? Math.max(0, b.irrigation_demand_l) : 0, avail);
    const tot = xc + xf + xi, dem = b.cooling_demand_l + b.flushing_demand_l + b.irrigation_demand_l;
    return {
      routed: { cooling_l: round(xc, 1), flushing_l: round(xf, 1), irrigation_l: round(xi, 1), total_reused_l: round(tot, 1) },
      mains_fallback: { cooling_l: round(Math.max(0, b.cooling_demand_l - xc), 1), flushing_l: round(Math.max(0, b.flushing_demand_l - xf), 1), irrigation_l: round(Math.max(0, b.irrigation_demand_l - xi), 1), total_mains_l: round(Math.max(0, dem - tot), 1) },
      compliance: { cooling_ok: ok.c, flushing_ok: ok.f, irrigation_ok: ok.i, treated_turbidity_ntu: round(t, 2) },
      savings: { desalinated_avoided_l: round(tot, 1), dirhams_saved_aed: round((tot * k.tariff) / 1000, 2), desal_energy_avoided_kwh: round((tot / 1000) * k.desal_kwh_m3, 2), brine_avoided_l: round(tot * k.brine_ratio, 1) },
    };
  }

  /* ---------- decalcification (exact port of decalcification.py) ---------- */
  const DC = () => D.decalc;
  const ecsRemoval = (t) => clip(0.45 + 0.01 * (t - 20), 0.45, 0.7);
  const bioRem = (ph) => clip(0.02 + 0.09 * (ph - 7.4), 0, 0.15);
  function lsi(ph, temp, ca, alk = 120, tds = 450) {
    ca = Math.max(ca, 1);
    const a = (Math.log10(Math.max(tds, 1)) - 1) / 10, b = -13.12 * Math.log10(temp + 273) + 34.55, c = Math.log10(ca) - 0.4, d = Math.log10(Math.max(alk, 1));
    return round(ph - ((9.3 + a + b) - (c + d)), 2);
  }
  function candidates(h, temp) {
    const k = DC();
    const out = [{ tech: "bypass", fraction: 0, h_out: h, kwh_m3: 0, salt_kg_m3: 0, wear_aed_m3: 0, na_added: 0, brine_m3_m3: 0 }];
    const er = ecsRemoval(temp);
    for (let j = 0; j < 20; j++) {
      const f = 0.05 + (0.95 * j) / 19;
      const rem = h * k.IX_REMOVAL * f;
      out.push({ tech: "ix", fraction: f, h_out: h - rem, kwh_m3: k.IX_ENERGY_KWH_M3 * f, salt_kg_m3: (rem / 1000) * k.IX_SALT_KG_PER_KG_HARDNESS, wear_aed_m3: k.IX_RESIN_WEAR_AED_M3 * f, na_added: rem * k.NA_ADDED_PER_MGL_HARDNESS, brine_m3_m3: k.IX_REGEN_BRINE_FRACTION * f });
      const re = h * er * f;
      out.push({ tech: "ecs", fraction: f, h_out: h - re, kwh_m3: k.ECS_ENERGY_KWH_M3 * f, salt_kg_m3: 0, wear_aed_m3: k.ECS_ELECTRODE_WEAR_AED_M3 * f, na_added: 0, brine_m3_m3: 0 });
      const hm = h * (1 - er), rp = hm * k.IX_REMOVAL * f;
      out.push({ tech: "ecs_ix", fraction: f, h_out: hm - rp, kwh_m3: k.ECS_ENERGY_KWH_M3 + k.IX_ENERGY_KWH_M3 * f, salt_kg_m3: (rp / 1000) * k.IX_SALT_KG_PER_KG_HARDNESS, wear_aed_m3: k.ECS_ELECTRODE_WEAR_AED_M3 + k.IX_RESIN_WEAR_AED_M3 * f, na_added: rp * k.NA_ADDED_PER_MGL_HARDNESS, brine_m3_m3: k.IX_REGEN_BRINE_FRACTION * f });
    }
    out.forEach((c) => (c.cost_aed_m3 = c.kwh_m3 * k.ELEC_TARIFF + c.salt_kg_m3 * k.SALT_PRICE + c.wear_aed_m3));
    return out;
  }
  const better = (a, b) => (a.cost_aed_m3 < b.cost_aed_m3 || (a.cost_aed_m3 === b.cost_aed_m3 && a.h_out < b.h_out));
  function choose(h, temp, stream, target) {
    const k = DC(), cands = candidates(h, temp);
    const ok = cands.filter((c) => c.h_out <= target + 1e-6 && (stream !== "irrigation" || c.na_added <= k.IRRIG_MAX_NA));
    let best, met;
    if (ok.length) { best = ok.reduce((a, c) => (better(c, a) ? c : a)); met = true; }
    else { best = cands.reduce((a, c) => (c.h_out < a.h_out || (c.h_out === a.h_out && c.cost_aed_m3 < a.cost_aed_m3) ? c : a)); met = false; }
    return { ...best, target, target_met: met };
  }
  const coc = (h) => clip(DC().TOWER_LIMIT / Math.max(h, 1), DC().MIN_COC, DC().MAX_COC);
  const blowdown = (m, cb, cn) => { const ev = (m * (cb - 1)) / cb; return Math.max(0, m - (ev * cn) / (cn - 1)); };
  function decalc(b) {
    const k = DC();
    const H = b.hardness_in_mgl ?? 180, T = b.temperature_c ?? 31, PH = b.ph_after_algae ?? 7.9;
    const flows = { cooling: b.cooling_l ?? 1350, flushing: b.flushing_l ?? 1650, irrigation: b.irrigation_l ?? 2100 };
    const targets = { cooling: b.cooling_target || k.TARGETS.cooling, flushing: b.flushing_target || k.TARGETS.flushing, irrigation: b.irrigation_target || k.TARGETS.irrigation };
    const bio = bioRem(PH), hp = H * (1 - bio);
    const tot = { kwh: 0, salt: 0, aed: 0, brine: 0, scale: 0 };
    let ixAed = 0;
    const all = candidates(hp, T);
    const fullIx = all.find((c) => c.tech === "ix" && Math.abs(c.fraction - 1) < 1e-9);
    const streams = ["cooling", "flushing", "irrigation"].map((s) => {
      const p = choose(hp, T, s, targets[s]), m3 = flows[s] / 1000;
      ixAed += fullIx.cost_aed_m3 * m3;
      tot.kwh += p.kwh_m3 * m3; tot.salt += p.salt_kg_m3 * m3; tot.aed += p.cost_aed_m3 * m3; tot.brine += p.brine_m3_m3 * m3 * 1000; tot.scale += ((hp - p.h_out) * m3) / 1000;
      return { stream: s, flow_l: round(flows[s]), target_mgl: targets[s], tech: p.tech, tech_label: k.LABELS[p.tech], fraction_softened_pct: round(p.fraction * 100), hardness_out_mgl: round(p.h_out, 1), sodium_added_mgl: round(p.na_added, 1), cost_aed_per_m3: round(p.cost_aed_m3, 3), target_met: p.target_met };
    });
    const cb = coc(H), cn = coc(streams[0].hardness_out_mgl);
    return {
      inputs: { hardness_in_mgl: H, temperature_c: T, ph_after_algae: PH },
      bio_calcification_pct: round(bio * 100, 1), hardness_after_algae_mgl: round(hp, 1), streams,
      totals: { energy_kwh: round(tot.kwh, 2), salt_kg: round(tot.salt, 2), opex_aed: round(tot.aed, 2), always_full_ix_aed: round(ixAed, 2), ai_saving_pct: ixAed > 0 ? round((1 - tot.aed / ixAed) * 100, 1) : 0, regen_brine_l: round(tot.brine, 1), scale_prevented_kg: round(tot.scale, 3) },
      cooling_tower: { coc_without_softening: round(cb, 1), coc_with_softening: round(cn, 1), blowdown_saved_l: round(blowdown(flows.cooling, cb, cn)), lsi_makeup_before: lsi(7.9, 35, hp * 0.65), lsi_makeup_after: lsi(7.9, 35, streams[0].hardness_out_mgl * 0.65) },
      technology_comparison: ["ix", "ecs", "ecs_ix"].map((t) => { const c = all.find((x) => x.tech === t && Math.abs(x.fraction - 1) < 1e-9); return { tech: t, label: k.LABELS[t], hardness_out_mgl: round(c.h_out, 1), kwh_per_m3: round(c.kwh_m3, 2), salt_kg_per_m3: round(c.salt_kg_m3, 3), sodium_added_mgl: round(c.na_added, 1), cost_aed_per_m3: round(c.cost_aed_m3, 3) }; }),
    };
  }

  /* ---------- workforce planner (exact port of regions.plan_workforce) ---------- */
  function plan(b) {
    const W = D.workforce, by = b.buildings_by_region && Object.keys(b.buildings_by_region).length ? b.buildings_by_region : W.default_by_region;
    const share = b.full_loop_share ?? 0.4, PH = W.productive_hours;
    const lpm = (age) => clip(0.35 + 0.03 * (age - 15), 0.15, 1.0);
    const LT = W.leak_types;
    const corr = LT.reduce((a, t) => a + t.share * Object.values(t.crew).reduce((x, y) => x + y, 0) * t.hours, 0);
    const pmAll = W.pm_tasks.filter((t) => t.applies === "all").reduce((a, t) => a + (t.hours * 30) / t.interval, 0);
    const pmFull = W.pm_tasks.filter((t) => t.applies === "full").reduce((a, t) => a + (t.hours * 30) / t.interval, 0);
    const rows = W.emirates.map((e) => {
      const n = +(by[e.id] || 0);
      if (n <= 0) return { region_id: e.id, region: e.name, buildings: 0, hours_pm: 0, hours_corrective: 0, fte: { technicians: 0, plumbers: 0, leak_specialists: 0 }, fte_total: 0, current_staff: e.staff, gap: 0, leaks_per_month: 0 };
      const lm = n * lpm(e.age), pmH = n * (pmAll + share * pmFull) * e.travel, corrH = lm * corr * e.travel;
      const rh = { plumber: 0, technician: 0, leak_specialist: 0 };
      LT.forEach((t) => Object.entries(t.crew).forEach(([role, cnt]) => (rh[role] += lm * t.share * cnt * t.hours * e.travel)));
      const tech = Math.max(1, Math.ceil((pmH + rh.technician) / PH));
      const plumb = Math.max(n >= 5 ? 2 : 1, Math.ceil(rh.plumber / PH));
      const spec = n >= 6 ? Math.max(n >= 10 ? 1 : 0, Math.ceil(rh.leak_specialist / PH)) : 0;
      const fte = { technicians: tech, plumbers: plumb, leak_specialists: spec }, total = tech + plumb + spec;
      const cur = Object.values(e.staff).reduce((x, y) => x + y, 0);
      return { region_id: e.id, region: e.name, buildings: Math.round(n), hours_pm: round(pmH), hours_corrective: round(corrH), leaks_per_month: round(lm, 1), fte, fte_total: total, current_staff: e.staff, gap: total - cur };
    });
    const totalB = rows.reduce((a, r) => a + r.buildings, 0);
    return { assumptions: { ...W.assumptions, full_loop_share: share, corrective_person_hours_per_leak: round(corr, 2), pm_hours_per_building_month: { leak_guard: round(pmAll, 2), full_loop_extra: round(pmFull, 2) } }, regions: rows, noc_analysts: Math.max(2, Math.ceil(totalB / 40)), total_field_fte: rows.reduce((a, r) => a + r.fte_total, 0), total_current_staff: W.emirates.reduce((a, e) => a + Object.values(e.staff).reduce((x, y) => x + y, 0), 0) };
  }

  /* ---------- algae optimiser (model predictions precomputed on a temperature × inflow grid) ---------- */
  function algae(b) {
    const A = D.algae;
    const ti = nearestIdx(A.temps, b.temperature_c), ii = nearestIdx(A.inflows, b.inflow_turbidity_ntu);
    const g = A.grid[ti][ii], solar = b.solar_kw ?? 35, target = b.target_turbidity_ntu ?? 2.5, minN = b.min_nitrogen_removal_pct ?? 60;
    const energy = (l, m) => { const off = clip(solar / 50, 0, 0.65); return (l / 800) * 3.8 * (1 - 0.55 * off) + 2.6 * (m / 100) ** 1.45 + 0.35; };
    const E = A.lights.map((l, k) => energy(l, A.mixes[k]));
    let best = -1, met = false;
    g.t.forEach((tb, k) => { if (tb <= target && g.n[k] >= minN && (best < 0 || E[k] < E[best])) best = k; });
    if (best >= 0) met = true;
    else g.t.forEach((tb, k) => { if (best < 0 || tb + 0.1 * E[k] < g.t[best] + 0.1 * E[best]) best = k; });
    const be = energy(620, 78), oe = E[best], saved = Math.max(0, be - oe);
    const T = A.temps[ti];
    return {
      inputs: { temperature_c: T, inflow_turbidity_ntu: A.inflows[ii], ph: 7.6, algae_density: 1.45, solar_kw: solar, target_turbidity_ntu: target, min_nitrogen_removal_pct: minN },
      target_met: met,
      baseline_fixed: { light_intensity: 620, mixing_intensity: 78, predicted_turbidity_ntu: round(g.bt, 2), nitrogen_removal_pct: round(g.bn, 1), phosphorus_removal_pct: round(g.bp, 1), energy_kwh_per_hour: round(be, 3) },
      ai_optimised: { light_intensity: round(A.lights[best], 1), mixing_intensity: round(A.mixes[best], 1), predicted_turbidity_ntu: round(g.t[best], 2), nitrogen_removal_pct: round(g.n[best], 1), phosphorus_removal_pct: round(g.p[best], 1), energy_kwh_per_hour: round(oe, 3) },
      savings: { energy_saved_kwh_per_hour: round(saved, 3), energy_saved_pct: be > 0 ? round((saved / be) * 100, 1) : 0, aed_saved_per_day: round(saved * 24 * D.constants.elec_tariff, 2) },
      advisories: [
        T > 35 ? "UAE summer heat stress (>35 °C): algal growth rate drops; AI avoids wasteful high-shear mixing." : "Optimal thermal band (≤35 °C): high nutrient uptake with low aeration energy.",
        solar >= 25 ? "High solar window active: reactor lighting offset by rooftop PV (+boost polishing now)." : "Low solar window: AI minimises artificial LED intensity and trims mixing to save grid kWh.",
        `Offline preview: computed at ${T} °C and ${A.inflows[ii]} NTU (nearest precomputed point).`,
      ],
      pareto_frontier: [],
    };
  }

  /* ---------- leak injection (all three detectors precomputed per scenario) ---------- */
  function leak(b) {
    const L = D.leak;
    let run, start = b.start_hour;
    if (b.leak_type === "none" || !b.rate_lpm) run = L.none;
    else {
      const ri = nearestIdx(L.rates, b.rate_lpm), hi = nearestIdx(L.hours, b.start_hour);
      run = L.runs[b.leak_type][ri][hi];
      start = L.hours[hi];
    }
    const base = L.base, isNone = b.leak_type === "none" || !b.rate_lpm;
    const series = base.time.map((t, i) => {
      const hh = +t.slice(0, 2) + +t.slice(3) / 60;
      return { time: t, actual_lpm: run.a[i], expected_lpm: base.expected[i], pressure_bar: run.p[i], residual_lpm: round(run.a[i] - base.expected[i], 2), occupancy_pct: base.occ[i], is_leak: !isNone && hh >= start ? 1 : 0, pred_forecast: +run.f[i], pred_baseline: +run.b[i] };
    });
    return { date: L.date, leak_type: isNone ? "none" : b.leak_type, rate_lpm: isNone ? 0 : L.rates[nearestIdx(L.rates, b.rate_lpm)], start_hour: start, detection_hours: run.d, alerts: run.al, series };
  }

  function get(url) {
    const u = new URL(url, "http://x");
    const p = u.pathname;
    let out;
    if (p === "/api/ops") out = D.get.ops[u.searchParams.get("region") || "ALL"];
    else if (p === "/api/planner") {
      const P = D.planner, si = nearestIdx(P.shares, +(u.searchParams.get("solar_share") || 0.3));
      const day = clip(+(u.searchParams.get("day") || 83), 0, P.days[si].length - 1);
      out = { ...P.days[si][day], season: P.season[si] };
    }
    else if (p.startsWith("/api/datasets/preview/")) out = D.get.csv[p.split("/").pop()];
    else out = D.get[p];
    if (!out) return Promise.reject(new Error(`offline: no data for ${url}`));
    return Promise.resolve(JSON.parse(JSON.stringify(out)));
  }
  function post(url, body) {
    const fn = { "/api/router/solve": routerSolve, "/api/treatment/decalc": decalc, "/api/ops/plan": plan, "/api/algae/optimise": algae, "/api/leak/inject": leak }[url];
    if (!fn) return Promise.reject(new Error(`offline: ${url} not available`));
    try { return Promise.resolve(fn(body || {})); } catch (e) { return Promise.reject(e); }
  }
  window.StaticAPI = { get, post };
  document.addEventListener("DOMContentLoaded", () => {
    const b = document.querySelector(".badge-sim");
    if (b) { b.textContent = "Offline · simulated"; b.title = `Built ${D.built_at}. Leak and algae sliders snap to precomputed scenarios; run the Python server for live AI.`; }
  });
})();
