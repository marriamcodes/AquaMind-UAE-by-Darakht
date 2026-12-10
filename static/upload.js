/* AquaMind UAE — "Your Data" tab: leak detection on an uploaded meter CSV.
   Runs entirely in the browser (works with the server, offline, and on GitHub Pages);
   the file never leaves the user's computer.

   Method (same ideas as the pilot, but learned from THIS building):
   1. Read the CSV, find the time / flow / pressure columns, convert flow to L/min.
   2. Average into 15-minute windows; fill short gaps (<= 1 h), leave longer gaps empty.
   3. Learn the building's normal pattern from its first week: median flow for each
      15-minute slot of the day, separately for weekdays and weekends (Sat/Sun).
   4. Run detectors on the rest:  z-score anomaly (big sudden changes),
      CUSUM in quiet hours (small, slow leaks), night-flow rule (02:00-04:00),
      and the hybrid = anomaly OR CUSUM, which raises the alarms.
*/
(function () {
  const WIN_MS = 15 * 60 * 1000;
  const TARIFF = 10.4; // AED per m3, same as the pilot
  const U = { file: null, headers: [], rows: [], result: null, zoom: null };
  const $u = (id) => document.getElementById(id);

  /* ---------- CSV parsing ---------- */
  function parseCSV(text) {
    text = text.replace(/^﻿/, "");
    const first = text.split(/\r?\n/, 1)[0] || "";
    const delim = [",", ";", "\t"].map((d) => [d, first.split(d).length]).sort((a, b) => b[1] - a[1])[0][0];
    const rows = [];
    let row = [], cell = "", q = false;
    for (let i = 0; i < text.length; i++) {
      const ch = text[i];
      if (q) {
        if (ch === '"' && text[i + 1] === '"') { cell += '"'; i++; }
        else if (ch === '"') q = false;
        else cell += ch;
      } else if (ch === '"') q = true;
      else if (ch === delim) { row.push(cell.trim()); cell = ""; }
      else if (ch === "\n" || ch === "\r") {
        if (ch === "\r" && text[i + 1] === "\n") i++;
        row.push(cell.trim()); cell = "";
        if (row.some((c) => c !== "")) rows.push(row);
        row = [];
      } else cell += ch;
    }
    row.push(cell.trim());
    if (row.some((c) => c !== "")) rows.push(row);
    const headers = rows.shift() || [];
    return { headers, rows };
  }

  function parseTime(s) {
    if (!s) return null;
    s = String(s).trim();
    let m = s.match(/^(\d{4})-(\d{1,2})-(\d{1,2})[ T](\d{1,2}):(\d{2})(?::(\d{2}))?/);
    if (m) return Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +(m[6] || 0));
    m = s.match(/^(\d{4})-(\d{1,2})-(\d{1,2})$/);
    if (m) return Date.UTC(+m[1], +m[2] - 1, +m[3]);
    m = s.match(/^(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})(?:[ T,]+(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(AM|PM)?)?$/i);
    if (m) {
      let a = +m[1], b = +m[2], y = +m[3];
      if (y < 100) y += 2000;
      let day = a, mon = b;                 // UAE default: day first
      if (b > 12 && a <= 12) { day = b; mon = a; }
      let hh = +(m[4] || 0);
      if (m[7]) { if (/pm/i.test(m[7]) && hh < 12) hh += 12; if (/am/i.test(m[7]) && hh === 12) hh = 0; }
      return Date.UTC(y, mon - 1, day, hh, +(m[5] || 0), +(m[6] || 0));
    }
    const t = Date.parse(s);
    return Number.isNaN(t) ? null : t;
  }
  const num = (s) => { if (s == null || s === "") return null; const v = parseFloat(String(s).replace(/,/g, "")); return Number.isFinite(v) ? v : null; };

  function detectColumns(headers, rows) {
    const sample = rows.slice(0, 50);
    const isTime = (i) => sample.filter((r) => parseTime(r[i]) != null).length >= sample.length * 0.8;
    const isNum = (i) => sample.filter((r) => num(r[i]) != null).length >= sample.length * 0.8;
    const by = (re, test) => headers.findIndex((h, i) => re.test(h) && test(i));
    let t = by(/time|date|stamp/i, isTime);
    if (t < 0) t = headers.findIndex((_, i) => isTime(i));
    let f = by(/flow|litre|liter|l\/min|lpm|volume|consum|usage|reading|m3|m³|water/i, isNum);
    if (f < 0) f = headers.findIndex((_, i) => i !== t && isNum(i));
    const p = by(/press|bar\b|psi/i, isNum);
    return { t, f, p, unit: guessUnit(headers[f] || "", rows.map((r) => num(r[f]))) };
  }
  function guessUnit(h, vals) {
    const v = vals.filter((x) => x != null).slice(0, 500);
    let up = 0;
    for (let i = 1; i < v.length; i++) if (v[i] >= v[i - 1]) up++;
    const cumulative = v.length > 10 && up / (v.length - 1) > 0.97 && v[v.length - 1] > v[0];
    if (cumulative) return /m3|m³/i.test(h) ? "cum_m3" : "cum_l";
    if (/l\/min|lpm|per min/i.test(h)) return "lpm";
    if (/m3|m³/i.test(h)) return "m3_reading";
    if (/litre|liter|\(l\)|_l\b|volume/i.test(h)) return "l_reading";
    return "lpm";
  }

  /* ---------- prepare 15-minute series ---------- */
  function prepare(map) {
    const pts = [];
    U.rows.forEach((r) => {
      const t = parseTime(r[map.t]); const v = num(r[map.f]);
      if (t != null && v != null) pts.push({ t, v, p: map.p >= 0 ? num(r[map.p]) : null });
    });
    pts.sort((a, b) => a.t - b.t);
    if (pts.length < 20) throw new Error("Fewer than 20 rows with a readable time and flow value.");
    const dts = []; for (let i = 1; i < Math.min(pts.length, 2000); i++) dts.push(pts[i].t - pts[i - 1].t);
    dts.sort((a, b) => a - b);
    const interval = dts[Math.floor(dts.length / 2)] || WIN_MS;
    // convert to L/min
    const flows = pts.map((pt, i) => {
      const dtMin = Math.max(0.5, ((i ? pt.t - pts[i - 1].t : interval) || interval) / 60000);
      switch (map.unit) {
        case "lpm": return pt.v;
        case "l_reading": return pt.v / dtMin;
        case "m3_reading": return (pt.v * 1000) / dtMin;
        case "cum_l": case "cum_m3": {
          if (!i) return null;
          const d = (pt.v - pts[i - 1].v) * (map.unit === "cum_m3" ? 1000 : 1);
          return d < 0 ? null : d / dtMin;
        }
        default: return pt.v;
      }
    });
    // bucket into 15-min windows
    const t0 = Math.floor(pts[0].t / WIN_MS) * WIN_MS, t1 = Math.floor(pts[pts.length - 1].t / WIN_MS) * WIN_MS;
    const n = Math.round((t1 - t0) / WIN_MS) + 1;
    if (n > 60000) throw new Error("File covers more than about 600 days. Please upload up to a year at a time.");
    const sum = new Float64Array(n), cnt = new Uint16Array(n), psum = new Float64Array(n), pcnt = new Uint16Array(n);
    pts.forEach((pt, i) => {
      const k = Math.round((Math.floor(pt.t / WIN_MS) * WIN_MS - t0) / WIN_MS);
      if (flows[i] != null && flows[i] >= 0) { sum[k] += flows[i]; cnt[k]++; }
      if (pt.p != null) { psum[k] += pt.p; pcnt[k]++; }
    });
    const flow = Array.from({ length: n }, (_, k) => (cnt[k] ? sum[k] / cnt[k] : null));
    const press = Array.from({ length: n }, (_, k) => (pcnt[k] ? psum[k] / pcnt[k] : null));
    // fill gaps <= 4 windows by linear interpolation
    let filled = 0, missing = 0;
    for (let k = 0; k < n; k++) {
      if (flow[k] != null) continue;
      let e = k; while (e < n && flow[e] == null) e++;
      const len = e - k;
      if (k > 0 && e < n && len <= 4) {
        for (let j = k; j < e; j++) flow[j] = flow[k - 1] + ((flow[e] - flow[k - 1]) * (j - k + 1)) / (len + 1);
        filled += len;
      } else missing += len;
      k = e - 1;
    }
    return { t0, n, flow, press, interval, rowsRead: pts.length, rowsTotal: U.rows.length, filled, missing, hasPressure: map.p >= 0 && press.some((x) => x != null) };
  }

  /* ---------- learn normal pattern + detect ---------- */
  const median = (a) => { const s = a.slice().sort((x, y) => x - y); const m = s.length >> 1; return s.length ? (s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2) : null; };
  const quant = (a, q) => { const s = a.slice().sort((x, y) => x - y); return s.length ? s[Math.min(s.length - 1, Math.floor(q * s.length))] : null; };

  function analyse(series) {
    const { t0, n, flow, press } = series;
    const days = (n * WIN_MS) / 864e5;
    if (days < 3) throw new Error(`Only ${days.toFixed(1)} days of data. AquaMind needs at least 3 days: about 2 to learn the normal pattern and 1 to check.`);
    const trainDays = Math.max(2, Math.min(7, Math.floor(days * 0.4)));
    const trainEnd = Math.round((trainDays * 864e5) / WIN_MS);
    const slotOf = (k) => { const d = new Date(t0 + k * WIN_MS); return d.getUTCHours() * 4 + Math.floor(d.getUTCMinutes() / 15); };
    const weekend = (k) => { const g = new Date(t0 + k * WIN_MS).getUTCDay(); return g === 6 || g === 0; };
    const buckets = { wd: Array.from({ length: 96 }, () => []), we: Array.from({ length: 96 }, () => []), all: Array.from({ length: 96 }, () => []) };
    const pb = Array.from({ length: 96 }, () => []);
    for (let k = 0; k < trainEnd; k++) {
      if (flow[k] == null) continue;
      const s = slotOf(k);
      buckets[weekend(k) ? "we" : "wd"][s].push(flow[k]); buckets.all[s].push(flow[k]);
      if (press[k] != null) pb[s].push(press[k]);
    }
    const allTrain = flow.slice(0, trainEnd).filter((x) => x != null);
    const globalMed = median(allTrain) || 0;
    const prof = (b) => b.map((vals, s) => {
      const v = vals.length >= 2 ? vals : buckets.all[s];
      const med = median(v) ?? globalMed;
      const mad = median(v.map((x) => Math.abs(x - med))) ?? 0;
      return { exp: med, sd: Math.max(0.15, 0.08 * med, 0.03 * globalMed, 1.4826 * mad) };
    });
    const P = { wd: prof(buckets.wd), we: prof(buckets.we) };
    const pExp = pb.map((v) => median(v));
    const expected = [], sd = [], z = [];
    for (let k = 0; k < n; k++) {
      const pr = P[weekend(k) ? "we" : "wd"][slotOf(k)];
      expected.push(pr.exp); sd.push(pr.sd);
      z.push(flow[k] == null ? null : (flow[k] - pr.exp) / pr.sd);
    }
    const quietCut = quant(expected, 0.25);
    const nightVals = []; for (let k = 0; k < trainEnd; k++) { const s = slotOf(k); if (s >= 8 && s < 16 && flow[k] != null) nightVals.push(flow[k]); }
    const nightBase = quant(nightVals, 0.9) ?? 0;
    const nightLimit = nightBase + Math.max(0.3, 0.15 * nightBase);

    const anomaly = new Array(n).fill(0), cusum = new Array(n).fill(0), night = new Array(n).fill(0), cs = new Array(n).fill(0);
    let run = 0, S = 0, nrun = 0;
    const H = 5, K = 0.5;
    for (let k = trainEnd; k < n; k++) {
      if (z[k] == null) { run = 0; nrun = 0; continue; }
      run = z[k] > 3 ? run + 1 : 0;
      if (run >= 3) for (let j = k - run + 1; j <= k; j++) anomaly[j] = 1;
      if (expected[k] <= quietCut) S = Math.min(1.5 * H, Math.max(0, S + Math.max(-2, Math.min(4, z[k])) - K));
      cs[k] = S; cusum[k] = S > H ? 1 : 0;
      const s = slotOf(k);
      nrun = s >= 8 && s < 16 && flow[k] > nightLimit ? nrun + 1 : 0;
      if (nrun >= 3) for (let j = k - nrun + 1; j <= k; j++) night[j] = 1;
    }
    const hybrid = anomaly.map((a, k) => (a || cusum[k] ? 1 : 0));

    // group alarms
    const events = [];
    for (let k = trainEnd; k < n; k++) {
      if (!hybrid[k]) continue;
      let e = k, gap = 0;
      while (e + 1 < n && (hybrid[e + 1] || gap < 4)) { e++; gap = hybrid[e] ? 0 : gap + 1; }
      while (!hybrid[e]) e--;
      if (e - k + 1 >= 3) events.push(describe(k, e)); // ignore blips shorter than 45 minutes
      k = e;
    }
    function describe(a, b) {
      let litres = 0, peak = 0, sumR = 0, cnt = 0;
      const nightRes = [];
      for (let k = a; k <= b; k++) {
        if (flow[k] == null) continue;
        const r = flow[k] - expected[k];
        litres += Math.max(0, r) * 15; peak = Math.max(peak, r); sumR += r; cnt++;
        const s = slotOf(k); if (s < 24) nightRes.push(r);   // 00:00-06:00, when the building is asleep
      }
      const hours = ((b - a + 1) * 15) / 60, avg = cnt ? sumR / cnt : 0;
      const third = Math.max(1, Math.floor(nightRes.length / 3));
      const early = nightRes.slice(0, third).reduce((x, y) => x + y, 0) / third, late = nightRes.slice(-third).reduce((x, y) => x + y, 0) / third;
      const nightAvg = nightRes.length ? nightRes.reduce((x, y) => x + y, 0) / nightRes.length : 0;
      const medSd = median(sd.slice(a, b + 1)) || 1;
      const det = [];
      if (anomaly.slice(a, b + 1).some(Boolean)) det.push("Sudden change");
      if (cusum.slice(a, b + 1).some(Boolean)) det.push("CUSUM");
      if (night.slice(a, b + 1).some(Boolean)) det.push("Night rule");
      let pressureDrop = null;
      if (series.hasPressure) {
        const d = []; for (let k = a; k <= b; k++) { const pe = pExp[slotOf(k)]; if (press[k] != null && pe != null) d.push(pe - press[k]); }
        pressureDrop = d.length ? median(d) : null;
      }
      const startTxt = fmtTime(t0 + a * WIN_MS);
      let type, sev, reason;
      if (peak >= Math.max(8, 6 * medSd) && hours <= 12) {
        type = "Possible burst"; sev = "critical";
        reason = `Flow rose suddenly, up to ${peak.toFixed(1)} L/min above this building's normal for that time${pressureDrop != null && pressureDrop > 0.2 ? `, and pressure dropped by ${pressureDrop.toFixed(2)} bar` : ""}. Check risers and isolate the section.`;
      } else if (hours >= 24 && nightRes.length >= 8 && late > early * 1.5 && late - early > 0.3) {
        type = "Slow drift (hidden leak)"; sev = "medium";
        reason = `Night-time flow kept rising, from about ${Math.max(0, early).toFixed(1)} to ${late.toFixed(1)} L/min above normal over ${hours.toFixed(0)} hours. A growing hidden leak is likely; an acoustic survey is recommended.`;
      } else if (nightRes.length >= 4 && nightAvg > 0.4) {
        type = hours >= 12 ? "Continuous trickle" : "Night-time trickle"; sev = "high";
        reason = `Water kept running while the building was asleep, about ${nightAvg.toFixed(1)} L/min above normal at night, for ${hours.toFixed(1)} hours in total. Check tank float valves and toilet cisterns.`;      } else {
        type = "Unusual high use"; sev = "medium";
        reason = `Flow was about ${avg.toFixed(1)} L/min above normal for ${hours.toFixed(1)} hours. It may be a leak or a one-off event such as cleaning; confirm on site.`;
      }
      return { a, b, start: startTxt, hours, peak, avg, litres, aed: (litres / 1000) * TARIFF, type, sev, reason, detectors: det };
    }
    const liveDays = days - trainDays;
    const totalL = events.reduce((x, e) => x + e.litres, 0);
    return { ...series, days, trainDays, trainEnd, expected, z, cs, anomaly, cusum, night, hybrid, events, nightBase, liveDays, totalL };
  }

  /* ---------- rendering ---------- */
  const fmtTime = (ms) => { const d = new Date(ms); return `${String(d.getUTCDate()).padStart(2, "0")} ${["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][d.getUTCMonth()]} ${String(d.getUTCHours()).padStart(2, "0")}:${String(d.getUTCMinutes()).padStart(2, "0")}`; };
  const fmtDay = (ms) => fmtTime(ms).slice(0, 6);

  function showMapping() {
    const det = detectColumns(U.headers, U.rows);
    const opts = (sel, allowNone) => (allowNone ? `<option value="-1">None</option>` : "") + U.headers.map((h, i) => `<option value="${i}" ${i === sel ? "selected" : ""}>${esc(h || `Column ${i + 1}`)}</option>`).join("");
    $u("up-time").innerHTML = opts(det.t, false);
    $u("up-flow").innerHTML = opts(det.f, false);
    $u("up-press").innerHTML = opts(det.p, true);
    $u("up-unit").value = det.unit;
    $u("up-map").style.display = "block";
    $u("up-file").textContent = `${U.file} · ${fmt(U.rows.length)} rows · columns found automatically, check them below`;
  }

  function run() {
    try {
      const map = { t: +$u("up-time").value, f: +$u("up-flow").value, p: +$u("up-press").value, unit: $u("up-unit").value };
      const series = prepare(map);
      U.result = analyse(series);
      U.zoom = null;
      render();
      $u("up-results").scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (e) {
      $u("up-checks").innerHTML = `<div class="advisory" style="border-color:#f4c0c0;background:var(--crit-soft);color:var(--crit-ink)">✕ ${esc(e.message)}</div>`;
      $u("up-results").style.display = "none";
    }
  }

  function render() {
    const R = U.result;
    if (!R) return;
    $u("up-results").style.display = "block";
    const sk = R.rowsTotal - R.rowsRead;
    $u("up-checks").innerHTML = [
      `✓ ${fmt(R.rowsRead)} readings over ${R.days.toFixed(1)} days (${fmtDay(R.t0)} to ${fmtDay(R.t0 + (R.n - 1) * WIN_MS)})`,
      `✓ Reading interval detected: every ${Math.round(R.interval / 60000)} min, averaged into 15-minute windows`,
      sk ? `◆ ${fmt(sk)} rows skipped (time or flow could not be read)` : "✓ Every row could be read",
      R.filled ? `◆ ${fmt(R.filled)} missing 15-minute windows filled in (gaps of 1 hour or less)` : "✓ No short gaps",
      R.missing ? `◆ ${fmt(R.missing)} windows left empty (gaps longer than 1 hour)` : "✓ No long gaps",
      `✓ First ${R.trainDays} days used to learn this building's normal pattern; ${R.liveDays.toFixed(1)} days checked for leaks`,
      R.hasPressure ? "✓ Pressure column found: used to confirm bursts" : "◆ No pressure column: bursts are judged on flow alone",
    ].map((t) => `<div class="advisory">${t}</div>`).join("");
    const crit = R.events.filter((e) => e.sev === "critical").length;
    $u("up-pill").className = R.events.length ? (crit ? "pill pill-crit" : "pill pill-serious") : "pill pill-ok";
    $u("up-pill").textContent = R.events.length ? `▲ ${R.events.length} alarm${R.events.length > 1 ? "s" : ""} found` : "✓ No leaks found";
    $u("up-tiles").innerHTML = [
      stat("Alarms", fmt(R.events.length), crit ? `${crit} possible burst${crit > 1 ? "s" : ""}` : "none critical"),
      stat("Water wasted in alarms", `${fmt(R.totalL)} L`, `≈ AED ${fmt((R.totalL / 1000) * TARIFF, 0)} at AED ${TARIFF}/m³`),
      stat("Normal night flow", `${R.nightBase.toFixed(2)} L/min`, "02:00–04:00, learning period"),
      stat("Days checked", R.liveDays.toFixed(1), `after ${R.trainDays} learning days`),
    ].join("");
    drawChart();
    $u("up-events").innerHTML = R.events.length ? `<table><thead><tr><th>Started</th><th>What AquaMind thinks</th><th class="num">Duration</th><th class="num">Extra flow</th><th class="num">Water wasted</th><th>Detectors</th><th></th></tr></thead><tbody>
      ${R.events.map((e, i) => `<tr><td><b class="nowrap">${e.start}</b></td><td>${sevPill(e.sev)} <b>${e.type}</b><span class="sub">${esc(e.reason)}</span></td><td class="num nowrap">${e.hours.toFixed(1)} h</td><td class="num nowrap">${e.avg.toFixed(1)} L/min<span class="sub">peak ${e.peak.toFixed(1)}</span></td><td class="num nowrap">${fmt(e.litres)} L<span class="sub">AED ${fmt(e.aed, 0)}</span></td><td>${e.detectors.join(", ")}</td><td><button class="btn-ghost" data-zoom="${i}">View</button></td></tr>`).join("")}</tbody></table>`
      : `<div class="empty">No alarms. Flow stayed within this building's normal pattern after the learning period.</div>`;
    $u("up-events").querySelectorAll("[data-zoom]").forEach((b) => b.addEventListener("click", () => { U.zoom = +b.dataset.zoom; drawChart(); $u("chart-upload").scrollIntoView({ behavior: "smooth", block: "center" }); }));
  }

  function drawChart() {
    const R = U.result;
    if (!R) return;
    let a = 0, b = R.n - 1, step = 4; // hourly by default
    if (U.zoom != null) {
      const e = R.events[U.zoom];
      a = Math.max(0, e.a - 48); b = Math.min(R.n - 1, Math.max(e.b + 48, a + 96));
      if (b - a > 5 * 96) b = a + 5 * 96;
      step = 1;
    } else if (R.n / 4 > 3000) step = Math.ceil(R.n / 3000);
    const idx = []; for (let k = a; k <= b; k += step) idx.push(k);
    const avg = (arr, k) => { let s = 0, c = 0; for (let j = k; j < Math.min(k + step, R.n); j++) if (arr[j] != null) { s += arr[j]; c++; } return c ? s / c : null; };
    const flag = (k) => { for (let j = k; j < Math.min(k + step, R.n); j++) if (R.hybrid[j]) return true; return false; };
    const bands = [];
    idx.forEach((k, i) => { if (flag(k)) { if (bands.length && bands[bands.length - 1].end === i - 1) bands[bands.length - 1].end = i; else bands.push({ start: i, end: i, color: "rgba(220,60,61,0.12)" }); } });
    if (bands.length) bands[0].label = "alarm", bands[0].labelColor = C.crit;
    const trainI = idx.findIndex((k) => k >= R.trainEnd);
    lineChart("chart-upload", {
      x: idx.map((k) => fmtTime(R.t0 + k * WIN_MS)), xTicks: 6, yUnit: step === 1 ? "L / min (15-minute)" : "L / min (hourly average)", yMin: 0,
      bands,
      vline: U.zoom == null && trainI > 0 ? { index: trainI, label: "learning ends" } : null,
      series: [
        { name: "Expected (learned)", data: idx.map((k) => avg(R.expected, k)), color: C.neutral, dash: "4,3", fmt: (v) => `${fmt(v, 2)} L/min` },
        { name: "Your meter", data: idx.map((k) => avg(R.flow, k)), color: C.s1, width: 1.6, fmt: (v) => `${fmt(v, 2)} L/min` },
      ],
      extraTip: (i) => [{ name: "CUSUM score", color: "transparent", value: `${(R.cs[idx[i]] || 0).toFixed(1)} (alarm > 5)` }],
    });
    legend("legend-upload", [{ label: "Your meter", color: C.s1 }, { label: "Expected from learned pattern", color: C.neutral, dash: true }, { label: "Alarm", color: "rgba(220,60,61,0.35)", box: true }]);
    $u("up-zoom").innerHTML = U.zoom != null ? `Showing alarm ${U.zoom + 1} at 15-minute detail · <button class="btn-ghost" id="up-unzoom">Show whole period</button>` : "Click View on an alarm to zoom in.";
    const uz = $u("up-unzoom"); if (uz) uz.addEventListener("click", () => { U.zoom = null; drawChart(); });
  }

  function load(text, name) {
    const p = parseCSV(text);
    if (!p.headers.length || !p.rows.length) { toast("That file looks empty."); return; }
    U.headers = p.headers; U.rows = p.rows; U.file = name; U.result = null;
    showMapping();
    run();
  }
  async function sampleText() {
    if (window.AQUAMIND_SAMPLE_CSV) return window.AQUAMIND_SAMPLE_CSV;
    const r = await fetch("/static/sample_meter_data.csv");
    if (!r.ok) throw new Error("sample not found");
    return r.text();
  }

  document.addEventListener("DOMContentLoaded", () => {
    if (!$u("tab-upload")) return;
    const input = $u("up-input"), drop = $u("up-drop");
    input.addEventListener("change", () => { const f = input.files[0]; if (!f) return; const rd = new FileReader(); rd.onload = () => load(rd.result, f.name); rd.readAsText(f); input.value = ""; });
    ["dragover", "dragenter"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
    ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, () => drop.classList.remove("over")));
    drop.addEventListener("drop", (e) => { e.preventDefault(); const f = e.dataTransfer.files[0]; if (!f) return; const rd = new FileReader(); rd.onload = () => load(rd.result, f.name); rd.readAsText(f); });
    $u("up-sample").addEventListener("click", async () => { try { load(await sampleText(), "sample_meter_data.csv (pilot building, 42 days)"); } catch (e) { toast("Could not load the sample file."); } });
    $u("up-download").addEventListener("click", async () => {
      try {
        const blob = new Blob([await sampleText()], { type: "text/csv" });
        const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = "sample_meter_data.csv";
        document.body.appendChild(a); a.click(); a.remove();
      } catch (e) { toast("Download is not available here. Use Try sample data instead."); }
    });
    $u("up-run").addEventListener("click", run);
    document.querySelector('.tab-btn[data-tab="upload"]').addEventListener("click", () => requestAnimationFrame(() => { if (U.result) drawChart(); }));
    let rt; window.addEventListener("resize", () => { clearTimeout(rt); rt = setTimeout(() => { if (U.result && $u("tab-upload").classList.contains("active")) drawChart(); }, 160); });
  });
  window.AquaMindUpload = { parseCSV, parseTime, detectColumns, prepare, analyse, _state: U };
})();
