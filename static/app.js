/* AquaMind UAE — dashboard front-end (light theme) */

const state = {
  region: "ALL",
  mapMetric: "desal_reduction_pct",
  regions: null,
  buildings: [],
  bldFilter: "Live",
  bldAll: false,
  ops: null,
  woFilter: "all",
  gtm: null,
  gtmPkg: 0,
  overview: null,
  treatment: null,
  lastLeakAlert: null,
};

const REGION_NAMES = { ALL: "All UAE", AUH: "Abu Dhabi", DXB: "Dubai", SHJ: "Sharjah", AJM: "Ajman", UAQ: "Umm Al Quwain", RAK: "Ras Al Khaimah", FUJ: "Fujairah" };
const C = {
  s1: "#257de0", s2: "#f47230", s3: "#00b894", s4: "#f2a600", neutral: "#9aa3af",
  ink: "#172033", ink2: "#4b5567", ink3: "#7a8494", grid: "#eceff3",
  good: "#0aac23", warn: "#fbb315", serious: "#f18a59", crit: "#dc3c3d",
};
const SEQ = ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"]; // blue ramp

/* ---------------- utils ---------------- */
const $ = (id) => document.getElementById(id);
const fmt = (n, d = 0) => (n == null || Number.isNaN(n) ? "—" : Number(n).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d }));
const fmtK = (n) => (n == null ? "—" : Math.abs(n) >= 1e6 ? `${fmt(n / 1e6, 2)}M` : Math.abs(n) >= 1e4 ? `${fmt(n / 1e3, 0)}k` : fmt(n));
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const hhmm = (v) => `${String(Math.floor(v)).padStart(2, "0")}:${String(Math.round((v % 1) * 60)).padStart(2, "0")}`;

async function apiGet(url) {
  if (window.StaticAPI) return window.StaticAPI.get(url);   // offline single-file build
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${url} → HTTP ${r.status}`);
  return r.json();
}
async function apiPost(url, body) {
  if (window.StaticAPI) return window.StaticAPI.post(url, body);
  const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!r.ok) throw new Error(`${url} → HTTP ${r.status}`);
  return r.json();
}
function toast(msg) {
  const t = $("toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.remove("show"), 2600);
}
const SEV = {
  critical: { cls: "pill-crit", icon: "▲", label: "Critical" },
  high: { cls: "pill-serious", icon: "●", label: "High" },
  medium: { cls: "pill-warn", icon: "◆", label: "Medium" },
};
const sevPill = (s) => `<span class="pill ${SEV[s].cls}">${SEV[s].icon} ${SEV[s].label}</span>`;
const okPill = (ok, yes = "Pass", no = "Blocked") => (ok ? `<span class="pill pill-ok">✓ ${yes}</span>` : `<span class="pill pill-crit">✕ ${no}</span>`);
const stat = (k, v, s = "") => `<div class="stat"><div class="k">${k}</div><div class="v">${v}</div>${s ? `<div class="s">${s}</div>` : ""}</div>`;
const kpi = (label, value, sub = "") => `<div class="kpi"><div class="kpi-label">${label}</div><div class="kpi-value">${value}</div><div class="kpi-sub">${sub}</div></div>`;
const legend = (id, items) => {
  $(id).innerHTML = items
    .map((it) => `<span class="legend-item"><span class="legend-swatch ${it.box ? "box" : ""} ${it.dash ? "dash" : ""}" style="background:${it.color}"></span>${it.label}</span>`)
    .join("");
};

/* ---------------- chart tooltip ---------------- */
const tipEl = () => $("chart-tip");
function showTip(evt, title, rows) {
  const t = tipEl();
  t.innerHTML = `<div class="t">${title}</div>` + rows.map((r) => `<div class="r"><span><span class="sw" style="background:${r.color}"></span>${r.name}</span><b>${r.value}</b></div>`).join("");
  t.style.display = "block";
  const w = t.offsetWidth, h = t.offsetHeight;
  let x = evt.clientX + 14, y = evt.clientY + 14;
  if (x + w > window.innerWidth - 8) x = evt.clientX - w - 14;
  if (y + h > window.innerHeight - 8) y = evt.clientY - h - 14;
  t.style.left = `${x}px`;
  t.style.top = `${y}px`;
}
const hideTip = () => (tipEl().style.display = "none");

/* ---------------- line chart (single y-axis, crosshair hover) ---------------- */
function lineChart(id, o) {
  const el = $(id);
  if (!el) return;
  const W = el.clientWidth || 640, H = el.clientHeight || 240;
  const pad = { t: 22, r: 14, b: 26, l: 44 };
  const pw = Math.max(100, W - pad.l - pad.r), ph = Math.max(80, H - pad.t - pad.b);
  const vals = o.series.flatMap((s) => (s.scaleData || s.data).filter((v) => v != null && !Number.isNaN(v)));
  if (!vals.length) { el.innerHTML = `<div class="empty">No data</div>`; return; }
  let yMin = o.yMin != null ? o.yMin : Math.min(...vals);
  let yMax = o.yMax != null ? o.yMax : Math.max(...vals);
  if (yMax <= yMin) yMax = yMin + 1;
  if (o.yMax == null) yMax += (yMax - yMin) * 0.08;
  const n = o.x.length;
  const X = (i) => pad.l + (n <= 1 ? 0 : (i / (n - 1)) * pw);
  const Y = (v) => pad.t + ph - ((v - yMin) / (yMax - yMin)) * ph;
  const yf = o.yFmt || ((v) => (Math.abs(v) >= 1000 ? fmtK(v) : v >= 100 ? Math.round(v) : v.toFixed(1)));
  const p = [`<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(o.aria || "line chart")}">`];
  for (let t = 0; t <= 4; t++) {
    const v = yMin + ((yMax - yMin) * t) / 4, y = Y(v);
    p.push(`<line x1="${pad.l}" x2="${W - pad.r}" y1="${y}" y2="${y}" stroke="${C.grid}"/>`);
    p.push(`<text x="${pad.l - 6}" y="${y + 4}" text-anchor="end" font-size="11" fill="${C.ink3}">${yf(v)}</text>`);
  }
  if (o.yUnit) p.push(`<text x="${pad.l}" y="12" font-size="11" fill="${C.ink3}">${o.yUnit}</text>`);
  (o.bands || []).forEach((b) => {
    const x1 = X(b.start), x2 = X(b.end);
    p.push(`<rect x="${x1}" y="${pad.t}" width="${Math.max(2, x2 - x1)}" height="${ph}" fill="${b.color}"/>`);
    if (b.label) p.push(`<text x="${x1 + 5}" y="${b.labelBottom ? pad.t + ph - 6 : pad.t + 13}" font-size="11" font-weight="600" fill="${b.labelColor || C.ink2}">${b.label}</text>`);
  });
  (o.yBands || []).forEach((b) => {
    const y1 = Y(Math.min(b.to, yMax)), y2 = Y(Math.max(b.from, yMin));
    p.push(`<rect x="${pad.l}" y="${y1}" width="${pw}" height="${Math.max(0, y2 - y1)}" fill="${b.color}"/>`);
    if (b.label) p.push(`<text x="${pad.l + 6}" y="${y1 + 13}" font-size="11" font-weight="600" fill="${C.ink2}">${b.label}</text>`);
  });
  (o.hlines || []).forEach((hl) => {
    const y = Y(hl.value);
    p.push(`<line x1="${pad.l}" x2="${W - pad.r}" y1="${y}" y2="${y}" stroke="${hl.color || C.ink3}" stroke-dasharray="4,3" stroke-width="1.2"/>`);
    p.push(`<text x="${W - pad.r}" y="${y - 4}" text-anchor="end" font-size="11" font-weight="600" fill="${C.ink2}">${hl.label}</text>`);
  });
  if (o.vline) {
    const x = X(o.vline.index);
    p.push(`<line x1="${x}" x2="${x}" y1="${pad.t}" y2="${pad.t + ph}" stroke="${C.ink3}" stroke-dasharray="4,3"/>`);
    p.push(`<text x="${x + 5}" y="${pad.t + 12}" font-size="11" font-weight="600" fill="${C.ink2}">${o.vline.label}</text>`);
  }
  o.series.forEach((s) => {
    const idx = s.data.map((v, i) => (v == null || Number.isNaN(v) ? -1 : i)).filter((i) => i >= 0);
    if (!idx.length) return;
    const pts = idx.map((i) => `${X(i).toFixed(1)},${Y(s.data[i]).toFixed(1)}`).join(" ");
    if (s.fill) p.push(`<polygon points="${X(idx[0])},${pad.t + ph} ${pts} ${X(idx[idx.length - 1])},${pad.t + ph}" fill="${s.fill}"/>`);
    p.push(`<polyline fill="none" stroke="${s.color}" stroke-width="${s.width || 2}" stroke-linejoin="round" stroke-linecap="round" ${s.dash ? `stroke-dasharray="${s.dash}"` : ""} points="${pts}"/>`);
  });
  (o.markers || []).forEach((m) => p.push(`<circle cx="${X(m.index)}" cy="${Y(m.value)}" r="4" fill="${m.color}" stroke="#fff" stroke-width="2"/>`));
  const ticks = Math.min(o.xTicks || 6, n);
  for (let k = 0; k < ticks; k++) {
    const i = Math.round((k * (n - 1)) / Math.max(1, ticks - 1));
    p.push(`<text x="${X(i)}" y="${H - 6}" text-anchor="${k === 0 ? "start" : k === ticks - 1 ? "end" : "middle"}" font-size="11" fill="${C.ink3}">${o.x[i]}</text>`);
  }
  p.push(`<line class="xh" x1="0" x2="0" y1="${pad.t}" y2="${pad.t + ph}" stroke="${C.ink3}" stroke-width="1" visibility="hidden"/>`);
  o.series.forEach((s, si) => p.push(`<circle class="xd" data-s="${si}" r="4.5" fill="${s.color}" stroke="#fff" stroke-width="2" visibility="hidden"/>`));
  p.push(`<rect class="hit" x="${pad.l}" y="${pad.t}" width="${pw}" height="${ph}" fill="transparent"/>`);
  p.push(`</svg>`);
  el.innerHTML = p.join("");
  const svg = el.querySelector("svg");
  const hit = svg.querySelector(".hit"), xh = svg.querySelector(".xh"), dots = svg.querySelectorAll(".xd");
  hit.addEventListener("mousemove", (evt) => {
    const r = svg.getBoundingClientRect();
    const mx = ((evt.clientX - r.left) / r.width) * W;
    const i = Math.max(0, Math.min(n - 1, Math.round(((mx - pad.l) / pw) * (n - 1))));
    xh.setAttribute("x1", X(i)); xh.setAttribute("x2", X(i)); xh.setAttribute("visibility", "visible");
    dots.forEach((d) => {
      const s = o.series[+d.dataset.s];
      const v = s.data[i];
      if (v == null) return d.setAttribute("visibility", "hidden");
      d.setAttribute("cx", X(i)); d.setAttribute("cy", Y(v)); d.setAttribute("visibility", "visible");
    });
    const rows = o.series.filter((s) => s.data[i] != null).map((s) => ({ name: s.name, color: s.color, value: s.fmt ? s.fmt(s.data[i]) : fmt(s.data[i], 1) }));
    (o.extraTip ? o.extraTip(i) : []).forEach((r) => rows.push(r));
    if (o.onHover) o.onHover(i);
    showTip(evt, o.x[i], rows);
  });
  hit.addEventListener("mouseleave", () => {
    xh.setAttribute("visibility", "hidden");
    dots.forEach((d) => d.setAttribute("visibility", "hidden"));
    hideTip();
  });
}

/* ---------------- bar chart (stacked or single) ---------------- */
function barChart(id, o) {
  const el = $(id);
  if (!el) return;
  const W = el.clientWidth || 600, H = el.clientHeight || 200;
  const pad = { t: 20, r: 10, b: 26, l: 40 };
  const pw = W - pad.l - pad.r, ph = H - pad.t - pad.b;
  const n = o.labels.length;
  const totals = o.labels.map((_, i) => o.series.reduce((a, s) => a + (s.data[i] || 0), 0));
  const yMax = (Math.max(...totals, 1)) * 1.15;
  const bw = Math.min(46, (pw / n) * 0.62);
  const X = (i) => pad.l + (pw / n) * (i + 0.5);
  const Y = (v) => pad.t + ph - (v / yMax) * ph;
  const p = [`<svg viewBox="0 0 ${W} ${H}">`];
  for (let t = 0; t <= 3; t++) {
    const v = (yMax * t) / 3, y = Y(v);
    p.push(`<line x1="${pad.l}" x2="${W - pad.r}" y1="${y}" y2="${y}" stroke="${C.grid}"/>`);
    p.push(`<text x="${pad.l - 6}" y="${y + 4}" text-anchor="end" font-size="11" fill="${C.ink3}">${fmtK(v)}</text>`);
  }
  if (o.yUnit) p.push(`<text x="${pad.l}" y="11" font-size="11" fill="${C.ink3}">${o.yUnit}</text>`);
  o.labels.forEach((lab, i) => {
    let acc = 0;
    o.series.forEach((s, si) => {
      const v = s.data[i] || 0;
      if (v <= 0) return;
      const y1 = Y(acc + v), y0 = Y(acc);
      const top = si === o.series.length - 1 || o.series.slice(si + 1).every((ss) => !(ss.data[i] > 0));
      const h = Math.max(1, y0 - y1 - (acc > 0 ? 2 : 0));
      p.push(`<rect x="${X(i) - bw / 2}" y="${y1}" width="${bw}" height="${h}" rx="${top ? 4 : 0}" fill="${s.color}" data-i="${i}" class="bar"/>`);
      acc += v;
    });
    if (o.valueLabels) p.push(`<text x="${X(i)}" y="${Y(totals[i]) - 5}" text-anchor="middle" font-size="11" font-weight="600" fill="${C.ink}">${o.valueLabels(i)}</text>`);
    p.push(`<text x="${X(i)}" y="${H - 7}" text-anchor="middle" font-size="11" fill="${C.ink3}">${lab}</text>`);
    p.push(`<rect x="${X(i) - pw / n / 2}" y="${pad.t}" width="${pw / n}" height="${ph}" fill="transparent" class="hitb" data-i="${i}"/>`);
  });
  p.push("</svg>");
  el.innerHTML = p.join("");
  el.querySelectorAll(".hitb").forEach((r) => {
    r.addEventListener("mousemove", (evt) => {
      const i = +r.dataset.i;
      const rows = o.series.map((s) => ({ name: s.name, color: s.color, value: s.fmt ? s.fmt(s.data[i]) : fmt(s.data[i]) }));
      (o.extraTip ? o.extraTip(i) : []).forEach((x) => rows.push(x));
      showTip(evt, o.labels[i], rows);
    });
    r.addEventListener("mouseleave", hideTip);
  });
}

/* =====================================================================
   UAE MAP (schematic emirate polygons, lon/lat → SVG)
   ===================================================================== */
const MAP = { lon0: 51.4, lat1: 26.3, kx: 163.8, ky: 180, W: 900, H: 693 };
const proj = ([lon, lat]) => [((lon - MAP.lon0) * MAP.kx).toFixed(1), ((MAP.lat1 - lat) * MAP.ky).toFixed(1)];
const poly = (pts) => pts.map((p) => proj(p).join(",")).join(" ");

const GEO = {
  AUH: [[[54.90, 24.86], [54.62, 24.68], [54.45, 24.55], [54.33, 24.46], [54.10, 24.28], [53.80, 24.13], [53.40, 24.08], [53.00, 24.14], [52.65, 24.15], [52.35, 24.18], [52.05, 24.02], [51.78, 24.02], [51.58, 24.22], [51.58, 24.05], [51.80, 23.60], [52.20, 23.10], [52.58, 22.94], [53.40, 22.80], [54.30, 22.70], [55.15, 22.62], [55.40, 23.20], [55.60, 23.75], [55.85, 24.00], [55.95, 24.25], [55.80, 24.55], [55.62, 24.70], [55.30, 24.60], [55.10, 24.70]]],
  DXB: [[[54.90, 24.86], [55.10, 24.70], [55.30, 24.60], [55.62, 24.70], [55.55, 25.00], [55.45, 25.15], [55.36, 25.29], [55.27, 25.23], [55.15, 25.13], [55.03, 24.99]],
        [[56.05, 24.75], [56.17, 24.76], [56.18, 24.86], [56.07, 24.87]]],
  SHJ: [[[55.36, 25.29], [55.45, 25.15], [55.55, 25.00], [55.62, 24.70], [55.80, 24.55], [55.95, 24.75], [56.00, 25.00], [55.95, 25.20], [55.80, 25.30], [55.65, 25.30], [55.52, 25.33], [55.47, 25.37], [55.40, 25.36]],
        [[56.33, 25.30], [56.37, 25.38], [56.36, 25.45], [56.28, 25.40], [56.27, 25.32]],
        [[56.37, 24.98], [56.37, 25.07], [56.30, 25.08], [56.28, 25.00]]],
  AJM: [[[55.40, 25.36], [55.47, 25.37], [55.52, 25.33], [55.56, 25.40], [55.48, 25.44]]],
  UAQ: [[[55.48, 25.44], [55.56, 25.40], [55.52, 25.33], [55.65, 25.30], [55.78, 25.42], [55.75, 25.58], [55.62, 25.62], [55.55, 25.55]]],
  RAK: [[[55.62, 25.62], [55.75, 25.58], [55.78, 25.42], [55.65, 25.30], [55.80, 25.30], [55.95, 25.20], [56.05, 25.30], [56.10, 25.45], [56.08, 25.62], [56.10, 25.80], [56.08, 26.05], [55.98, 25.90], [55.85, 25.72]]],
  FUJ: [[[55.95, 25.20], [56.00, 25.00], [56.10, 24.95], [56.37, 24.98], [56.37, 25.10], [56.33, 25.30], [56.37, 25.50], [56.30, 25.65], [56.20, 25.63], [56.08, 25.62], [56.10, 25.45], [56.05, 25.30]]],
};
const SEA_GULF = [[51.4, 26.3], [56.15, 26.3], [56.10, 26.15], [56.08, 26.05], [55.98, 25.90], [55.85, 25.72], [55.62, 25.62], [55.55, 25.55], [55.48, 25.44], [55.40, 25.36], [55.36, 25.29], [55.27, 25.23], [55.15, 25.13], [55.03, 24.99], [54.90, 24.86], [54.62, 24.68], [54.45, 24.55], [54.33, 24.46], [54.10, 24.28], [53.80, 24.13], [53.40, 24.08], [53.00, 24.14], [52.65, 24.15], [52.35, 24.18], [52.05, 24.02], [51.78, 24.02], [51.58, 24.22], [51.50, 24.45], [51.4, 24.6]];
const SEA_OMAN = [[56.37, 24.98], [56.37, 25.10], [56.33, 25.30], [56.37, 25.50], [56.30, 25.65], [56.27, 25.62], [56.35, 25.90], [56.45, 26.20], [56.50, 26.30], [56.95, 26.30], [56.95, 24.30], [56.60, 24.45], [56.47, 24.75], [56.42, 24.90]];
// label position, leader anchor (null = no leader)
const MAP_LABELS = {
  AUH: { at: [53.35, 23.55], to: null },
  DXB: { at: [54.45, 25.42], to: [55.18, 25.08] },
  SHJ: { at: [56.62, 24.55], to: [55.82, 24.92], anchor: "middle" },
  AJM: { at: [54.75, 25.72], to: [55.47, 25.40] },
  UAQ: { at: [55.05, 25.98], to: [55.62, 25.50] },
  RAK: { at: [55.55, 26.2], to: [55.95, 25.85] },
  FUJ: { at: [56.62, 25.72], to: [56.24, 25.35], anchor: "middle" },
};
const DISTRICT_LL = {
  "AUH|Al Reem Island": [54.40, 24.50], "AUH|Al Khalidiya": [54.35, 24.47], "AUH|Al Mushrif": [54.39, 24.44], "AUH|Khalifa City": [54.58, 24.42], "AUH|Mussafah": [54.50, 24.35], "AUH|Al Ain – Al Jimi": [55.73, 24.24], "AUH|Al Ain – Al Muwaiji": [55.70, 24.21],
  "DXB|Deira": [55.32, 25.27], "DXB|Bur Dubai": [55.29, 25.25], "DXB|Al Karama": [55.30, 25.24], "DXB|Al Qusais": [55.38, 25.28], "DXB|Dubai Marina": [55.14, 25.08], "DXB|JLT": [55.15, 25.07], "DXB|Al Nahda": [55.37, 25.29], "DXB|International City": [55.41, 25.16],
  "SHJ|Al Majaz": [55.38, 25.33], "SHJ|Al Nahda": [55.37, 25.30], "SHJ|Al Taawun": [55.37, 25.31], "SHJ|Al Khan": [55.36, 25.32], "SHJ|Rolla": [55.39, 25.36], "SHJ|Muwaileh": [55.45, 25.30],
  "AJM|Al Nuaimiya": [55.46, 25.40], "AJM|Al Rashidiya": [55.44, 25.40], "AJM|Al Jurf": [55.48, 25.42],
  "UAQ|Al Salamah": [55.60, 25.50], "UAQ|Al Raas": [55.56, 25.57],
  "RAK|Al Nakheel": [55.95, 25.80], "RAK|Al Hamra": [55.78, 25.69], "RAK|Khuzam": [55.97, 25.81], "RAK|Al Dhait": [55.98, 25.75],
  "FUJ|Al Faseel": [56.35, 25.13], "FUJ|Merashid": [56.33, 25.12], "FUJ|Dibba Al Fujairah": [56.27, 25.60],
};
const METRICS = {
  desal_reduction_pct: { label: "Water saved", fmt: (v) => `${fmt(v, 1)}%`, unit: "% of baseline" },
  open_leaks: { label: "Open leaks", fmt: (v) => fmt(v), unit: "open work orders" },
  buildings_live: { label: "Buildings live", fmt: (v) => fmt(v), unit: "buildings" },
  hardness_mgl: { label: "Water hardness", fmt: (v) => `${fmt(v)} mg/L`, unit: "mg/L as CaCO₃" },
};
function hash(s) { let h = 0; for (const c of s) h = (h * 31 + c.charCodeAt(0)) | 0; return Math.abs(h); }

function renderMap() {
  const regs = state.regions.regions;
  const m = state.mapMetric;
  const vals = regs.map((r) => r[m]);
  const lo = Math.min(...vals), hi = Math.max(...vals);
  const colorFor = (v) => SEQ[Math.min(SEQ.length - 1, Math.floor(((v - lo) / (hi - lo || 1)) * (SEQ.length - 0.001)))];
  const p = [`<svg viewBox="0 0 ${MAP.W} ${MAP.H}" role="img" aria-label="Map of the UAE coloured by ${METRICS[m].label}">`];
  p.push(`<rect width="${MAP.W}" height="${MAP.H}" fill="#f1efe9"/>`);
  p.push(`<polygon points="${poly(SEA_GULF)}" fill="#e3eef8"/><polygon points="${poly(SEA_OMAN)}" fill="#e3eef8"/>`);
  const geoLbl = (t, ll) => { const [x, y] = proj(ll); return `<text class="geo-lbl" x="${x}" y="${y}">${t}</text>`; };
  p.push(geoLbl("Arabian Gulf", [52.6, 25.5]), geoLbl("Saudi Arabia", [51.75, 22.75]), geoLbl("Oman", [56.25, 24.15]), geoLbl("Gulf of Oman", [56.42, 26.12]));
  regs.forEach((r) => {
    const cls = ["emirate", state.region === r.region_id ? "selected" : "", state.region !== "ALL" && state.region !== r.region_id ? "dim" : ""].join(" ");
    GEO[r.region_id].forEach((ring) => p.push(`<polygon class="${cls}" data-r="${r.region_id}" points="${poly(ring)}" fill="${colorFor(r[m])}"/>`));
  });
  // city markers
  regs.forEach((r) => {
    const [x, y] = proj([r.lon, r.lat]);
    p.push(`<circle cx="${x}" cy="${y}" r="3" fill="${C.ink}" pointer-events="none"/>`);
  });
  // open leak dots
  if ($("map-show-leaks").checked && state.ops) {
    state.ops.work_orders_all.forEach((w) => {
      const ll = DISTRICT_LL[`${w.region_id}|${w.district}`] || [w.lon, w.lat];
      const h = hash(w.wo_id);
      const jl = ll[0] + ((h % 100) / 100 - 0.5) * 0.06, jt = ll[1] + (((h >> 7) % 100) / 100 - 0.5) * 0.05;
      const [x, y] = proj([jl, jt]);
      const col = w.severity === "critical" ? C.crit : w.severity === "high" ? C.serious : C.warn;
      p.push(`<circle class="leakdot" data-wo="${w.wo_id}" cx="${x}" cy="${y}" r="${w.severity === "critical" ? 7 : 5.5}" fill="${col}" stroke="#fff" stroke-width="2"/>`);
    });
  }
  // labels with leaders
  regs.forEach((r) => {
    const L = MAP_LABELS[r.region_id];
    const [lx, ly] = proj(L.at);
    if (L.to) {
      const [tx, ty] = proj(L.to);
      p.push(`<line x1="${lx}" y1="${+ly + 4}" x2="${tx}" y2="${ty}" stroke="${C.ink3}" stroke-width="1" pointer-events="none"/>`);
    }
    const anchor = L.anchor || "start";
    p.push(`<text class="lbl" x="${lx}" y="${ly}" text-anchor="${anchor}">${r.name}</text>`);
    p.push(`<text class="lbl lbl-sub" x="${lx}" y="${+ly + 15}" text-anchor="${anchor}">${METRICS[m].fmt(r[m])}</text>`);
  });
  p.push(`</svg>`);
  $("uae-map").innerHTML = p.join("");

  // legend
  $("map-legend").innerHTML = `<span>${METRICS[m].fmt(lo)}</span><span class="ramp">${SEQ.map((c) => `<span style="background:${c}"></span>`).join("")}</span><span>${METRICS[m].fmt(hi)}</span><span style="color:${C.ink3}">${METRICS[m].unit}</span>`
    + ($("map-show-leaks").checked ? `<span style="margin-left:10px" class="legend-item"><span class="legend-swatch box" style="background:${C.crit};border-radius:50%"></span>Critical</span><span class="legend-item"><span class="legend-swatch box" style="background:${C.serious};border-radius:50%"></span>High</span><span class="legend-item"><span class="legend-swatch box" style="background:${C.warn};border-radius:50%"></span>Medium leak</span>` : "");

  const tt = $("map-tooltip"), wrap = $("uae-map");
  wrap.querySelectorAll(".emirate").forEach((pg) => {
    const rid = pg.dataset.r;
    pg.addEventListener("mousemove", (evt) => {
      wrap.querySelectorAll(`.emirate[data-r="${rid}"]`).forEach((x) => x.classList.add("hover"));
      const r = regs.find((x) => x.region_id === rid);
      tt.innerHTML = `<h4>${r.name}</h4><div class="u">${r.utility} · hardness ${r.hardness_mgl} mg/L</div>
        <div class="kv">
          <span>Buildings live / pipeline</span><b>${r.buildings_live} / ${r.buildings_pipeline}</b>
          <span>Water saved (90 d)</span><b>${fmt(r.water_saved_m3_90d)} m³</b>
          <span>Saved vs baseline</span><b>${fmt(r.desal_reduction_pct, 1)}%</b>
          <span>AED saved (90 d)</span><b>${fmt(r.aed_saved_90d)}</b>
          <span>Open leaks (critical)</span><b>${r.open_leaks} (${r.critical_open})</b>
          <span>Avg time to detect</span><b>${r.avg_detect_h} h</b>
          <span>Devices online</span><b>${r.devices_online_pct}%</b>
          <span>SLA compliance</span><b>${r.sla_compliance_pct}%</b>
          <span>Field crew now / needed</span><b>${r.staff_now} / ${r.staff_required}</b>
        </div><div class="hint">Click to open ${r.name} →</div>`;
      tt.style.display = "block";
      const cr = tt.parentElement.getBoundingClientRect();
      let x = evt.clientX - cr.left + 16, y = evt.clientY - cr.top + 16;
      if (x + tt.offsetWidth > cr.width - 8) x = evt.clientX - cr.left - tt.offsetWidth - 16;
      if (y + tt.offsetHeight > cr.height - 8) y = evt.clientY - cr.top - tt.offsetHeight - 16;
      tt.style.left = `${Math.max(8, x)}px`;
      tt.style.top = `${Math.max(8, y)}px`;
    });
    pg.addEventListener("mouseleave", () => {
      wrap.querySelectorAll(`.emirate[data-r="${rid}"]`).forEach((x) => x.classList.remove("hover"));
      tt.style.display = "none";
    });
    pg.addEventListener("click", () => setRegion(state.region === rid ? "ALL" : rid));
  });
  wrap.querySelectorAll(".leakdot").forEach((d) => {
    const w = state.ops.work_orders_all.find((x) => x.wo_id === d.dataset.wo);
    d.addEventListener("mousemove", (evt) => showTip(evt, `${w.wo_id} · ${w.issue}`, [
      { name: "Building", color: "transparent", value: w.building },
      { name: "Where", color: "transparent", value: w.location },
      { name: "Severity", color: d.getAttribute("fill"), value: SEV[w.severity].label },
      { name: "Crew ETA", color: "transparent", value: `${w.eta_at} (${w.people_required} people)` },
    ]));
    d.addEventListener("mouseleave", hideTip);
    d.addEventListener("click", () => { setRegion(w.region_id); switchTab("ops"); });
  });
}

/* ---------------- overview ---------------- */
function regionData() {
  if (state.region === "ALL") return { ...state.regions.totals, name: "All UAE", region_id: "ALL" };
  return state.regions.regions.find((r) => r.region_id === state.region);
}
function renderOverviewKpis() {
  const r = regionData();
  $("ov-title").textContent = state.region === "ALL" ? "Portfolio across the UAE" : `${r.name} portfolio`;
  $("ov-sub").textContent = state.region === "ALL" ? "Hover an emirate for its KPIs · click it to drill in" : `${r.utility} service area · click the emirate again to return to all UAE`;
  $("ov-kpis").innerHTML = [
    kpi("Buildings live", fmt(r.buildings_live), `${fmt(r.buildings_pipeline)} in pipeline`),
    kpi("Water saved (90 d)", `${fmt(r.water_saved_m3_90d)} m³`, `${fmt(r.desal_reduction_pct, 1)}% of baseline use`),
    kpi("AED saved (90 d)", fmt(r.aed_saved_90d), "water bill reduction"),
    kpi("Open leaks", fmt(r.open_leaks), `${r.critical_open} critical`),
    kpi("Devices online", `${fmt(r.devices_online_pct, 1)}%`, `${fmt(r.devices)} sensors`),
    kpi("SLA compliance", `${fmt(r.sla_compliance_pct, 1)}%`, `${r.staff_now} field staff · ${r.staff_required} needed`),
  ].join("");
}
function renderRegionPanel() {
  const el = $("region-panel");
  const m = state.mapMetric;
  if (state.region === "ALL") {
    const regs = [...state.regions.regions].sort((a, b) => b[m] - a[m]);
    const mx = Math.max(...regs.map((r) => r[m]), 1);
    const t = state.regions.totals;
    el.innerHTML = `<h2>All UAE</h2><div class="rp-sub">Ranked by ${METRICS[m].label.toLowerCase()} · click a row to drill in</div>
      <div class="rank-list">${regs.map((r) => `<button class="rank-row" data-r="${r.region_id}"><span>${r.name}</span><span class="track"><span class="fill" style="width:${(r[m] / mx) * 100}%"></span></span><span class="n">${METRICS[m].fmt(r[m])}</span></button>`).join("")}</div>
      <div class="stat-tiles">${stat("Residents covered", fmt(t.residents_est))}${stat("Leaks found (90 d)", fmt(t.leaks_detected_90d))}${stat("Crew needed", `${t.staff_required}`, `${t.staff_now} on staff`)}${stat("Units covered", fmt(t.units_covered))}</div>`;
    el.querySelectorAll(".rank-row").forEach((b) => b.addEventListener("click", () => setRegion(b.dataset.r)));
    return;
  }
  const r = regionData();
  const short = r.staff_required - r.staff_now;
  el.innerHTML = `<h2>${r.name}</h2><div class="rp-sub">${r.utility} · avg building age ${r.avg_building_age} yrs · hardness ${r.hardness_mgl} mg/L</div>
    <div class="stat-tiles">
      ${stat("Coverage", `${fmt(r.coverage_pct, 1)}%`, `${r.buildings_live} of ~${fmt(r.addressable_buildings)} older bldgs`)}
      ${stat("Leaks found (90 d)", fmt(r.leaks_detected_90d), `avg ${r.avg_detect_h} h to detect`)}
      ${stat("Scale prevented", `${fmt(r.scale_prevented_kg_90d, 0)} kg`, "CaCO₃, 90 d")}
      ${stat("Residents", fmt(r.residents_est), `${fmt(r.units_covered)} units`)}
    </div>
    ${short > 0 ? `<div class="rp-alert pill-serious">● Understaffed: ${r.staff_now} of ${r.staff_required} field staff. SLA is ${r.sla_compliance_pct}%. See the hiring plan.</div>` : `<div class="rp-alert pill-ok">✓ Crew covers current workload (${r.staff_now} of ${r.staff_required}).</div>`}
    ${r.critical_open ? `<div class="rp-alert pill-crit">▲ ${r.critical_open} critical leak open now</div>` : ""}
    <div class="rp-actions">
      <button class="btn-primary" data-act="ops">Open work orders</button>
      <button class="btn-ghost" data-act="plan">Plan crews</button>
      <button class="btn-ghost" data-act="treat">Treatment for ${r.hardness_mgl} mg/L</button>
      <button class="btn-ghost" data-act="gtm">Growth plan</button>
      <button class="btn-ghost" data-act="all" style="grid-column:1/-1">← Back to all UAE</button>
    </div>`;
  el.querySelectorAll("[data-act]").forEach((b) => b.addEventListener("click", () => {
    const a = b.dataset.act;
    if (a === "ops") switchTab("ops");
    if (a === "plan") { switchTab("ops"); setTimeout(() => $("wf-mult").scrollIntoView({ behavior: "smooth", block: "center" }), 50); }
    if (a === "treat") { switchTab("treatment"); setTimeout(() => $("dc-h").scrollIntoView({ behavior: "smooth", block: "center" }), 50); }
    if (a === "gtm") switchTab("gtm");
    if (a === "all") setRegion("ALL");
  }));
}
function renderBuildings() {
  let rows = state.buildings.filter((b) => state.region === "ALL" || b.region_id === state.region);
  if (state.bldFilter !== "All") rows = rows.filter((b) => b.status === state.bldFilter);
  rows.sort((a, b) => (b.is_pilot - a.is_pilot) || (b.water_saved_l_90d - a.water_saved_l_90d) || (a.name > b.name ? 1 : -1));
  const mx = Math.max(...rows.map((b) => b.water_saved_l_90d), 1);
  $("bld-title").textContent = `Buildings · ${REGION_NAMES[state.region]} (${rows.length})`;
  $("bld-table").innerHTML = rows.length ? `<table><thead><tr><th>Building</th><th>Emirate</th><th>Package</th><th class="num">Units</th><th class="num">Built</th><th>Water saved (90 d)</th><th class="num">Saved %</th><th class="num">Leaks</th><th class="num">Detect</th><th class="num">Devices</th></tr></thead><tbody>
    ${rows.slice(0, state.bldAll ? rows.length : 12).map((b) => `<tr class="${b.is_pilot ? "hl" : ""}"><td><b>${esc(b.name)}</b><span class="sub">${b.building_id}</span></td><td>${b.region}<span class="sub">${esc(b.district)}</span></td>
      <td>${b.status === "Live" ? `<span class="pill ${b.package === "Full Loop" ? "pill-info" : ""}">${b.package}</span>` : `<span class="pill">Pipeline</span>`}</td>
      <td class="num">${b.units}</td><td class="num">${b.year_built}</td>
      <td><div class="bar-cell"><span class="bar" style="width:${(b.water_saved_l_90d / mx) * 90}px"></span>${fmt(b.water_saved_l_90d / 1000, 0)} m³</div></td>
      <td class="num">${b.status === "Live" ? fmt(b.desal_reduction_pct, 1) + "%" : "—"}</td><td class="num">${b.status === "Live" ? b.leaks_detected_90d : "—"}</td>
      <td class="num">${b.avg_detect_h != null ? b.avg_detect_h + " h" : "—"}</td><td class="num">${b.status === "Live" ? `${b.devices_online}/${b.devices}` : b.devices}</td></tr>`).join("")}
    </tbody></table>${rows.length > 12 ? `<button class="btn-ghost show-more" id="bld-more">${state.bldAll ? "Show top 12" : `Show all ${rows.length} buildings`}</button>` : ""}` : `<div class="empty">No buildings for this filter.</div>`;
  const more = $("bld-more");
  if (more) more.addEventListener("click", () => { state.bldAll = !state.bldAll; renderBuildings(); });
}

/* ---------------- leak tab ---------------- */
function renderLeakRun(res) {
  const d = res.detection_hours;
  const isNone = res.leak_type === "none";
  const show = (v) => (isNone ? (v != null ? `False alarm at ${v} h` : "No false alarm") : v != null ? `${v} h` : "Not yet (needs more nights)");
  $("det-base").textContent = show(d.baseline_rule);
  $("det-iso").textContent = show(d.anomaly_iforest);
  $("det-gbr").textContent = show(d.forecast_gbr);
  $("det-cusum").textContent = show(d.cusum);
  $("det-hybrid").textContent = show(d.hybrid);
  const pill = $("leak-status-pill");
  if (res.leak_type === "none") { pill.className = "pill pill-ok"; pill.textContent = "✓ Clean day"; }
  else if (d.hybrid != null) { pill.className = "pill pill-crit"; pill.textContent = `▲ Caught in ${d.hybrid} h`; }
  else { pill.className = "pill pill-warn"; pill.textContent = "◆ Not flagged"; }
  state.leakRun = res;
  drawLeakChart(res, res.series.length);
  legend("legend-leak", [{ label: "Observed flow", color: C.s1 }, { label: "AI expected (occupancy + time + weather)", color: C.neutral, dash: true }, { label: "Alarm (AI or CUSUM)", color: C.crit, box: true }]);
  $("leak-clock").textContent = "";
  state.lastLeakAlert = res.alerts && res.alerts[0] ? res.alerts[0] : null;
  renderAlerts("leak-live-alerts", res.alerts);
}
function drawLeakChart(res, upto) {
  const s = res.series;
  const li = s.map((pt, i) => (pt.is_leak ? i : -1)).filter((i) => i >= 0 && i < upto);
  const cut = (arr) => arr.map((v, i) => (i < upto ? v : null));
  const yMax = Math.max(...s.map((pt) => Math.max(pt.actual_lpm, pt.expected_lpm))) * 1.08;
  lineChart("chart-leak-live", {
    x: s.map((pt) => pt.time), yUnit: "L / min", yMin: 0, yMax,
    bands: li.length ? [{ start: li[0], end: li[li.length - 1], color: "rgba(220,60,61,0.07)", label: "Injected leak", labelColor: C.crit }] : [],
    markers: s.map((pt, i) => (i < upto && (pt.pred_forecast || pt.pred_cusum) ? { index: i, value: pt.actual_lpm, color: C.crit } : null)).filter(Boolean),
    vline: upto < s.length ? { index: Math.max(0, upto - 1), label: s[Math.max(0, upto - 1)].time } : null,
    series: [
      { name: "AI expected", data: s.map((pt) => pt.expected_lpm), color: C.neutral, dash: "5,4", width: 2, fmt: (v) => `${fmt(v, 2)} L/min` },
      { name: "Observed", data: cut(s.map((pt) => pt.actual_lpm)), color: C.s1, fill: "rgba(37,125,224,0.08)", width: 2, fmt: (v) => `${fmt(v, 2)} L/min` },
    ],
    extraTip: (i) => [{ name: "Pressure", color: "transparent", value: `${s[i].pressure_bar} bar` }, { name: "Occupancy", color: "transparent", value: `${s[i].occupancy_pct}%` }, { name: "CUSUM score", color: "transparent", value: `${s[i].cusum_s ?? 0} (alarm > 2)` }],
  });
}
function replayLeak() {
  const res = state.leakRun;
  if (!res) return;
  clearInterval(state.leakTimer);
  const s = res.series, n = s.length;
  const first = s.findIndex((pt) => pt.pred_forecast || pt.pred_cusum);
  let k = 1;
  $("btn-leak-replay").textContent = "■ Stop";
  state.leakTimer = setInterval(() => {
    drawLeakChart(res, k);
    const t = s[k - 1].time;
    $("leak-clock").innerHTML = first >= 0 && k - 1 >= first ? `${t} · <b>▲ Alarm raised at ${s[first].time}</b>` : `${t} · watching…`;
    if (k >= n) { clearInterval(state.leakTimer); $("btn-leak-replay").textContent = "▶ Replay the day"; }
    k += 1;
  }, 70);
}
function renderAlerts(id, alerts) {
  const el = $(id);
  if (!alerts || !alerts.length) { el.innerHTML = `<div class="empty">No leak detected. Flow matches the expected daily + occupancy pattern.</div>`; return; }
  el.innerHTML = alerts.map((a) => `<div class="alert-item sev-${a.severity}">
      <div class="alert-top"><b>${a.pattern}</b>${sevPill(a.severity)}</div>
      <div class="alert-reason">${esc(a.explanation)}</div>
      <div class="alert-meta">${a.start_time.slice(0, 16).replace("T", " ")} · +${a.residual_lpm} L/min above expected · est. waste ${fmt(a.estimated_waste_litres)} L (AED ${fmt(a.estimated_cost_aed, 2)})</div>
    </div>`).join("");
}
async function runLeakInjection() {
  const leak_type = $("leak-type").value;
  const res = await apiPost("/api/leak/inject", { day_index: 83, leak_type, rate_lpm: leak_type === "none" ? 0 : +$("leak-rate").value, start_hour: +$("leak-hour").value });
  renderLeakRun(res);
}
function setLeak(type, rate, hour) {
  $("leak-type").value = type; $("leak-rate").value = rate; $("leak-hour").value = hour;
  $("leak-rate-val").textContent = `${(+rate).toFixed(1)} L/min`; $("leak-hour-val").textContent = hhmm(+hour);
  return runLeakInjection();
}
function renderLeakByType(rows) {
  const M = [["baseline_rule", "Night rule"], ["anomaly_iforest", "Isolation Forest"], ["forecast_gbr", "AI forecast"], ["cusum", "CUSUM"], ["hybrid", "Hybrid"]];
  $("leak-by-type").innerHTML = `<table><thead><tr><th>Leak type</th><th class="num">Events</th>${M.map(([, l]) => `<th class="num">${l}</th>`).join("")}</tr></thead><tbody>
    ${rows.map((r) => { const vals = M.map(([k]) => r.models[k].avg_hours).filter((v) => v != null); const best = Math.min(...vals);
      return `<tr><td><b>${r.label}</b></td><td class="num">${r.events}</td>${M.map(([k]) => { const m = r.models[k]; return m.avg_hours == null ? `<td class="num" style="color:${C.ink3}">missed</td>` : `<td class="num ${m.avg_hours === best ? "best" : ""}">${m.avg_hours} h${m.caught < r.events ? `<span class="sub">${m.caught}/${r.events} caught</span>` : ""}</td>`; }).join("")}</tr>`; }).join("")}</tbody></table>`;
}
function renderLeakBench(metrics) {
  $("leak-bench").innerHTML = metrics.map((m) => `<tr class="${m.model_id === "hybrid" ? "hl" : ""}"><td><b>${m.name}</b></td><td class="num">${fmt(m.precision * 100, 0)}%</td><td class="num">${fmt(m.recall * 100, 0)}%</td><td class="num">${m.events_caught}/${m.total_events}</td><td class="num">${m.avg_hours_to_detect != null ? m.avg_hours_to_detect + " h" : "—"}</td></tr>`).join("");
  const g = metrics.find((m) => m.model_id === "forecast_gbr"), h = metrics.find((m) => m.model_id === "hybrid");
  $("leak-bench-note").innerHTML = `The AI forecast alone has no false alarms but flags only ${fmt(g.recall * 100, 0)}% of leaking windows and averages ${g.avg_hours_to_detect} h. Adding CUSUM lifts that to ${fmt(h.recall * 100, 0)}% and ${h.avg_hours_to_detect} h, catching all ${h.total_events} leaks, at ${fmt(h.false_positive_rate * 100, 1)}% false-alarm windows (mostly the night after a leak is fixed, before the score resets).`;
}

/* ---------------- treatment ---------------- */
function renderProcessFlow() {
  const a = state.overview, t = state.treatment.summary;
  const steps = [
    { n: "Source", t: "Greywater", d: "Showers, sinks, laundry, ablution", m: `${fmt(a.summary.greywater_reused_litres / 1000)} m³ reused` },
    { n: "Stage 0", t: "Screen + buffer", d: "Hair/lint screen, 18 m³ tank", m: "" },
    { n: "Stage 1 · AI", t: "Algae bioreactor", d: "Removes N, P, turbidity", m: `−${fmt(a.summary.reactor_energy_saved_pct, 0)}% energy`, ai: true },
    { n: "Stage 2 · AI", t: "Decalcification", d: "IX / ECS split-stream softening", m: `${fmt(t.avg_hardness_in_mgl)} → ${fmt(t.avg_hardness_out_mgl.cooling)} mg/L`, ai: true },
    { n: "Stage 3", t: "UV disinfection", d: "Recommended before reuse", m: "" },
    { n: "Store", t: "Treated tank", d: "24 m³", m: "" },
    { n: "AI", t: "Smart router", d: "Cooling · flushing · irrigation", m: `${fmt(a.summary.desalinated_reduction_pct, 1)}% less desal water`, ai: true },
  ];
  $("process-flow").innerHTML = steps.map((s, i) => `${i ? '<div class="flow-arrow">→</div>' : ""}<div class="flow-step ${s.ai ? "ai" : ""}"><div class="n">${s.n}</div><div class="t">${s.t}</div><div class="d">${s.d}</div>${s.m ? `<div class="m">${s.m}</div>` : ""}</div>`).join("");
}
function renderAlgaeResult(res) {
  const b = res.baseline_fixed, o = res.ai_optimised, sv = res.savings;
  const pill = $("algae-target-pill");
  pill.className = res.target_met ? "pill pill-ok" : "pill pill-warn";
  pill.textContent = res.target_met ? `✓ Meets ≤ ${res.inputs.target_turbidity_ntu} NTU` : "◆ Best effort (heat stress)";
  const row = (k, v) => `<div class="stat-row"><span>${k}</span><strong>${v}</strong></div>`;
  $("algae-compare").innerHTML = `<div class="compare-box"><h4>Fixed schedule</h4>${row("Light", `${b.light_intensity} µmol/m²/s`)}${row("Mixing", `${b.mixing_intensity}%`)}${row("Turbidity out", `${b.predicted_turbidity_ntu} NTU`)}${row("N removal", `${b.nitrogen_removal_pct}%`)}${row("Power", `${b.energy_kwh_per_hour} kWh/h`)}</div>
    <div class="compare-box ai"><h4>AI control</h4>${row("Light", `${o.light_intensity} µmol/m²/s`)}${row("Mixing", `${o.mixing_intensity}%`)}${row("Turbidity out", `${o.predicted_turbidity_ntu} NTU`)}${row("N removal", `${o.nitrogen_removal_pct}%`)}${row("Power", `${o.energy_kwh_per_hour} kWh/h (−${sv.energy_saved_pct}%)`)}</div>`;
  $("algae-advisories").innerHTML = res.advisories.map((m) => `<div class="advisory">${esc(m)}</div>`).join("");
}
function renderAlgaeCharts(d) {
  const tc = d.thermal_curve;
  lineChart("chart-algae-thermal", {
    x: tc.map((p) => `${p.temperature_c}°C`), yUnit: "N removal %", yMin: 0,
    vline: { index: tc.findIndex((p) => p.temperature_c >= 35), label: "35 °C" },
    series: [{ name: "N removal", data: tc.map((p) => p.nitrogen_removal_pct), color: C.s1, width: 2, fmt: (v) => `${fmt(v, 1)}%` }],
    extraTip: (i) => [{ name: "Turbidity out", color: "transparent", value: `${tc[i].predicted_turbidity_ntu} NTU` }],
  });
  const r = d.recent_72h;
  lineChart("chart-algae-energy", {
    x: r.map((p) => p.time), xTicks: 4, yUnit: "kWh / h", yMin: 0,
    series: [
      { name: "Fixed schedule", data: r.map((p) => p.baseline_kwh), color: C.neutral, dash: "4,3", fmt: (v) => fmt(v, 2) },
      { name: "AI control", data: r.map((p) => p.opt_kwh), color: C.s1, fill: "rgba(37,125,224,0.08)", fmt: (v) => fmt(v, 2) },
    ],
  });
  legend("legend-algae-energy", [{ label: "AI control", color: C.s1 }, { label: "Fixed schedule", color: C.neutral, dash: true }]);
  $("algae-dropout-note").textContent = `${fmt(d.dropout_stats.total_dropouts_imputed)} sensor dropouts filled automatically`;
}
function renderHarvest(h) {
  const r = h.recommendation, ai = h.ai, fx = h.fixed;
  $("hv-pill").className = r ? "pill pill-warn" : "pill pill-ok";
  $("hv-pill").textContent = r ? `◆ Harvest ${r.weekday} ${r.slot}` : "✓ No harvest needed this week";
  $("hv-tiles").innerHTML = [
    stat("Density now", `${fmt(h.now.density, 2)} g/L`, `healthy range ${h.band.low}–${h.band.high}`),
    stat("Next harvest", r ? `${r.weekday} ${r.date.slice(5)}` : "Not this week", r ? `${r.slot}, coolest morning slot (${r.slot_temp_c} °C)` : ""),
    stat("Expected biomass", r ? `${r.biomass_kg} kg` : "—", r ? "usable as fertiliser" : ""),
    stat("Crew", r ? "1 technician" : "—", r ? "about 1.5 hours" : ""),
  ].join("");
  const fcPad = h.forecast_7d.map((f) => f.density);
  const x = h.dates.concat(h.forecast_7d.map((f) => `${f.date} (fcst)`));
  const nH = h.dates.length;
  lineChart("chart-harvest", {
    x, xTicks: 6, yUnit: "algae density, g/L", yMin: 1.0, yMax: 2.0,
    yBands: [{ from: h.band.low, to: h.band.high, color: "rgba(10,172,35,0.07)", label: "healthy range" }],
    vline: { index: nH - 1, label: "today" },
    series: [
      { name: "Fixed weekly harvest", data: fx.density.concat(Array(fcPad.length).fill(null)), color: C.neutral, dash: "4,3", fmt: (v) => `${fmt(v, 2)} g/L` },
      { name: "AI timing", data: ai.density.concat(fcPad), color: C.s1, width: 2.2, fmt: (v) => `${fmt(v, 2)} g/L` },
    ],
    extraTip: (i) => [{ name: "Avg reactor temp", color: "transparent", value: i < nH ? `${h.temp_c[i]} °C` : `${h.forecast_7d[i - nH].temp_c} °C (fcst)` }],
  });
  legend("legend-harvest", [{ label: "AI timing (with 7-day forecast)", color: C.s1 }, { label: "Fixed weekly harvest", color: C.neutral, dash: true }, { label: "Healthy range", color: "rgba(10,172,35,0.25)", box: true }]);
  $("hv-compare").innerHTML = `<table><thead><tr><th>90 days</th><th class="num">Days in healthy range</th><th class="num">Days too thick</th><th class="num">Treatment efficiency</th><th class="num">Harvests (crew visits)</th><th class="num">Biomass</th></tr></thead><tbody>
    <tr><td>Fixed weekly</td><td class="num">${fx.days_in_band_pct}%</td><td class="num">${fx.days_too_thick}</td><td class="num">${fx.avg_efficiency_pct}%</td><td class="num">${fx.harvest_count}</td><td class="num">${fx.biomass_kg} kg</td></tr>
    <tr class="hl"><td><b>AI timing</b></td><td class="num"><b>${ai.days_in_band_pct}%</b></td><td class="num"><b>${ai.days_too_thick}</b></td><td class="num"><b>${ai.avg_efficiency_pct}%</b></td><td class="num">${ai.harvest_count}</td><td class="num">${ai.biomass_kg} kg</td></tr></tbody></table>`;
}
async function runAlgae() {
  renderAlgaeResult(await apiPost("/api/algae/optimise", { temperature_c: +$("alg-temp").value, inflow_turbidity_ntu: +$("alg-inflow").value, solar_kw: +$("alg-solar").value, target_turbidity_ntu: +$("alg-target").value, ph: 7.6, algae_density: 1.45, min_nitrogen_removal_pct: 60 }));
}
function setAlgae(t, s) {
  $("alg-temp").value = t; $("alg-temp-val").textContent = `${(+t).toFixed(1)} °C`;
  $("alg-solar").value = s; $("alg-solar-val").textContent = `${s} kW`;
  return runAlgae();
}
const STREAM_LABEL = { cooling: "Cooling tower", flushing: "Toilet flushing", irrigation: "Irrigation" };
function renderDecalc(res) {
  $("dc-sub").textContent = `Inflow ${res.inputs.hardness_in_mgl} mg/L → ${res.hardness_after_algae_mgl} mg/L after algae (${res.bio_calcification_pct}% bio-calcification)`;
  const allOk = res.streams.every((s) => s.target_met);
  $("dc-pill").className = allOk ? "pill pill-ok" : "pill pill-warn";
  $("dc-pill").textContent = allOk ? "✓ All targets met" : "◆ Target missed";
  $("dc-streams").innerHTML = res.streams.map((s) => `<tr><td><b>${STREAM_LABEL[s.stream]}</b><span class="sub">${fmt(s.flow_l)} L this hour</span></td><td class="num">≤ ${s.target_mgl}</td><td>${s.tech_label}</td><td class="num">${s.fraction_softened_pct}%</td><td class="num">${s.hardness_out_mgl} ${s.target_met ? "✓" : "✕"}</td><td class="num">${s.sodium_added_mgl}</td><td class="num">${s.cost_aed_per_m3.toFixed(3)}</td></tr>`).join("");
  const t = res.totals, ct = res.cooling_tower;
  $("dc-tiles").innerHTML = [
    stat("Softening cost", `AED ${fmt(t.opex_aed, 2)}`, `${t.ai_saving_pct}% cheaper than full IX`),
    stat("Salt used", `${fmt(t.salt_kg, 2)} kg`, `${fmt(t.regen_brine_l, 0)} L regen brine`),
    stat("Cooling-tower cycles", `${ct.coc_without_softening} → ${ct.coc_with_softening}`, `${fmt(ct.blowdown_saved_l)} L blowdown saved`),
    stat("Makeup LSI", `${ct.lsi_makeup_before} → ${ct.lsi_makeup_after}`, ">0 means scale-forming"),
  ].join("");
  $("dc-tech").innerHTML = res.technology_comparison.map((c) => `<tr><td>${c.label}</td><td class="num">${c.hardness_out_mgl}</td><td class="num">${c.kwh_per_m3}</td><td class="num">${c.salt_kg_per_m3}</td><td class="num">${c.cost_aed_per_m3.toFixed(3)}</td></tr>`).join("");
}
function renderDecalcStatic() {
  const d = state.treatment, s = d.summary;
  const r = d.recent_72h;
  lineChart("chart-decalc", {
    x: r.map((p) => p.time), xTicks: 4, yUnit: "mg/L as CaCO₃", yMin: 0,
    series: [
      { name: "Greywater in", data: r.map((p) => p.hardness_in), color: C.neutral, dash: "4,3", fmt: (v) => fmt(v, 0) },
      { name: "Flushing out", data: r.map((p) => p.flushing_out), color: C.s2, fmt: (v) => fmt(v, 0) },
      { name: "Cooling out", data: r.map((p) => p.cooling_out), color: C.s1, fmt: (v) => fmt(v, 0) },
    ],
  });
  legend("legend-decalc", [{ label: "Cooling makeup", color: C.s1 }, { label: "Flushing", color: C.s2 }, { label: "Greywater in", color: C.neutral, dash: true }]);
  $("dc-90").innerHTML = [
    stat("Water softened", `${fmt(s.water_softened_l / 1000)} m³`, `avg ${s.avg_hardness_in_mgl} mg/L in`),
    stat("Cooling makeup hardness", `${s.avg_hardness_out_mgl.cooling} mg/L`, `target ≤ ${s.targets_mgl.cooling}`),
    stat("Flushing hardness", `${s.avg_hardness_out_mgl.flushing} mg/L`, `target ≤ ${s.targets_mgl.flushing}`),
    stat("Scale prevented", `${fmt(s.scale_prevented_kg, 1)} kg`, "CaCO₃ kept out of pipes"),
    stat("Cooling blowdown saved", `${fmt(s.cooling_blowdown_saved_l / 1000, 1)} m³`, `cycles ${s.cooling_coc_before} → ${s.cooling_coc_after}`),
    stat("Softening opex", `AED ${fmt(s.opex_aed, 0)}`, `vs AED ${fmt(s.always_full_ix_opex_aed, 0)} full IX (−${s.ai_opex_saving_pct}%)`),
    stat("Salt / brine", `${fmt(s.salt_kg, 0)} kg`, `${fmt(s.regen_brine_l / 1000, 1)} m³ regen brine`),
    stat("Mix chosen by AI", d.tech_mix[0] ? `${d.tech_mix[0].share_pct}%` : "—", d.tech_mix[0] ? d.tech_mix[0].tech : ""),
  ].join("");
  const regH = d.region_hardness;
  $("decalc-presets").innerHTML = Object.entries(regH).map(([k, v]) => `<button class="chip" data-h="${v}" data-r="${k}">${REGION_NAMES[k]} ${v}</button>`).join("");
  $("decalc-presets").querySelectorAll(".chip").forEach((c) => c.addEventListener("click", () => { setDecalcHardness(+c.dataset.h); }));
}
function setDecalcHardness(h) {
  $("dc-h").value = h; $("dc-h-val").textContent = `${h} mg/L`;
  $("decalc-presets").querySelectorAll(".chip").forEach((c) => c.classList.toggle("active", +c.dataset.h === h && (state.region === "ALL" || c.dataset.r === state.region)));
  return runDecalc();
}
async function runDecalc() {
  renderDecalc(await apiPost("/api/treatment/decalc", { hardness_in_mgl: +$("dc-h").value, temperature_c: +$("dc-t").value, ph_after_algae: +$("dc-ph").value, cooling_target: +$("dc-ct").value }));
}

/* ---------------- router ---------------- */
function renderRouter(res) {
  const c = res.compliance;
  $("rt-gates").innerHTML = `${okPill(c.cooling_ok, "Cooling", "Cooling")} ${okPill(c.flushing_ok, "Flushing", "Flushing")} ${okPill(c.irrigation_ok, "Irrigation", "Irrigation")}`;
  const r = res.routed, m = res.mains_fallback;
  const total = Math.max(1, r.total_reused_l + m.total_mains_l);
  const segs = [
    { label: "Cooling", val: r.cooling_l, color: C.s1 },
    { label: "Flushing", val: r.flushing_l, color: C.s2 },
    { label: "Irrigation", val: r.irrigation_l, color: C.s3 },
    { label: "Mains (desal)", val: m.total_mains_l, color: C.neutral },
  ];
  $("rt-alloc-bar").innerHTML = segs.filter((s) => s.val > 0).map((s) => { const p = (s.val / total) * 100; return `<div class="alloc-seg" style="width:${p}%;background:${s.color}" title="${s.label}: ${fmt(s.val)} L">${p > 11 ? `${s.label} ${Math.round(p)}%` : ""}</div>`; }).join("");
  legend("legend-router", segs.map((s) => ({ label: `${s.label} · ${fmt(s.val)} L`, color: s.color, box: true })));
  $("rt-tiles").innerHTML = [
    stat("Reused this hour", `${fmt(r.total_reused_l)} L`, `${fmt((r.total_reused_l / total) * 100, 0)}% of demand`),
    stat("Saved this hour", `AED ${fmt(res.savings.dirhams_saved_aed, 2)}`),
    stat("Desal energy avoided", `${fmt(res.savings.desal_energy_avoided_kwh, 2)} kWh`),
    stat("RO brine avoided", `${fmt(res.savings.brine_avoided_l)} L`),
  ].join("");
}
function renderRouterHistory(d) {
  const r = d.recent_72h;
  lineChart("chart-router-72h", {
    x: r.map((p) => p.time), xTicks: 4, yUnit: "litres", yMin: 0,
    series: [
      { name: "Treated tank", data: r.map((p) => p.treated_tank_l), color: C.s1, fill: "rgba(37,125,224,0.08)", fmt: (v) => `${fmt(v)} L` },
      { name: "Greywater buffer", data: r.map((p) => p.gw_tank_l), color: C.s2, fmt: (v) => `${fmt(v)} L` },
    ],
  });
  legend("legend-router-72", [{ label: "Treated tank", color: C.s1 }, { label: "Greywater buffer", color: C.s2 }]);
}
async function runRouter() {
  renderRouter(await apiPost("/api/router/solve", { available_treated_l: +$("rt-tank").value, treated_turbidity_ntu: +$("rt-turb").value, cooling_demand_l: +$("rt-cool").value, flushing_demand_l: +$("rt-flush").value, irrigation_demand_l: +$("rt-irrig").value }));
}

/* ---------------- 24-h lookahead planner + playback ---------------- */
async function loadPlanner() {
  const day = +$("pl-day").value, sh = +$("pl-solar").value;
  state.plan = await apiGet(`/api/planner?day=${day}&solar_share=${sh}`);
  stopPlay();
  renderPlanner(+$("pl-scrub").value);
}
function plannerHour(i) {
  const p = state.plan, L = p.lookahead.hourly, M = p.myopic.hourly, F = p.forecast;
  $("pl-time").textContent = F.hour[i];
  $("pl-scrub").value = i;
  const tot = Math.max(1, L.cooling_l[i] + L.flushing_l[i] + L.irrigation_l[i] + L.mains_l[i]);
  const seg = [["Cooling", L.cooling_l[i], C.s1], ["Flushing", L.flushing_l[i], C.s2], ["Irrigation", L.irrigation_l[i], C.s3], ["Mains", L.mains_l[i], C.neutral]];
  $("pl-live").innerHTML = [
    stat("Sun now", `${fmt(F.solar_kw[i], 1)} kW`, F.solar_kw[i] > 1 ? "free power for treatment" : "night: grid power"),
    stat("Greywater in", `${fmt(F.greywater_l[i])} L`),
    stat("Treating (AI plan)", `${fmt(L.treated_l[i])} L`, `hour-by-hour: ${fmt(M.treated_l[i])} L`),
    stat("Buffer / treated tank", `${fmtK(L.gw_tank_l[i])} / ${fmtK(L.treated_tank_l[i])} L`),
    stat("Grid power used", `${fmt(L.grid_kwh[i], 2)} kWh`, `hour-by-hour: ${fmt(M.grid_kwh[i], 2)} kWh`),
  ].join("") + `<div class="live-split"><div class="alloc-bar">${seg.filter((x) => x[1] > 0).map(([l, v, c]) => `<div class="alloc-seg" style="width:${(v / tot) * 100}%;background:${c}" title="${l}: ${fmt(v)} L">${(v / tot) > 0.14 ? l : ""}</div>`).join("")}</div></div>`;
  drawPlannerCharts(i);
}
function drawPlannerCharts(cur) {
  const p = state.plan, L = p.lookahead.hourly, M = p.myopic.hourly, F = p.forecast;
  const sunny = F.solar_kw.map((v, i) => (v > 1 ? i : -1)).filter((i) => i >= 0);
  const bands = sunny.length ? [{ start: sunny[0], end: sunny[sunny.length - 1], color: "rgba(242,166,0,0.10)", label: "sunny hours", labelColor: "#8a5a00", labelBottom: true }] : [];
  const vline = cur != null ? { index: cur, label: F.hour[cur] } : null;
  lineChart("chart-pl-treat", {
    x: F.hour, xTicks: 7, yUnit: "greywater treated, L / hour", yMin: 0, bands, vline,
    series: [
      { name: "Hour-by-hour", data: M.treated_l, color: C.neutral, dash: "4,3", fmt: (v) => `${fmt(v)} L` },
      { name: "24-h lookahead", data: L.treated_l, color: C.s1, width: 2.2, fmt: (v) => `${fmt(v)} L` },
    ],
    extraTip: (i) => [{ name: "Solar", color: "transparent", value: `${F.solar_kw[i]} kW` }],
    onHover: null,
  });
  legend("legend-pl-treat", [{ label: "24-h lookahead plan", color: C.s1 }, { label: "Hour-by-hour rule", color: C.neutral, dash: true }, { label: "Sunny hours", color: "rgba(242,166,0,0.35)", box: true }]);
  lineChart("chart-pl-tank", {
    x: F.hour, xTicks: 7, yUnit: "greywater buffer, L (overflows at 18,000)", yMin: 0, yMax: 19000, vline,
    hlines: [{ value: 18000, label: "full" }],
    series: [
      { name: "Hour-by-hour", data: M.gw_tank_l, color: C.neutral, dash: "4,3", fmt: (v) => `${fmt(v)} L` },
      { name: "24-h lookahead", data: L.gw_tank_l, color: C.s1, width: 2.2, fmt: (v) => `${fmt(v)} L` },
    ],
  });
  legend("legend-pl-tank", [{ label: "Buffer level, lookahead", color: C.s1 }, { label: "Buffer level, hour-by-hour", color: C.neutral, dash: true }]);
}
function renderPlanner(i = 0) {
  const p = state.plan, g = p.gain, a = p.myopic.totals, b = p.lookahead.totals, S = p.season.summary;
  const dt = new Date(p.date + "T00:00:00");
  $("pl-date").textContent = dt.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" });
  $("pl-day-val").textContent = `Day ${p.day_index + 1} · ${p.date.slice(5)}`;
  $("pl-solar-val").textContent = `${Math.round(p.solar_share * 100)}%`;
  $("pl-tiles").innerHTML = [
    stat("Grid power for treatment", `${fmt(b.grid_kwh, 1)} kWh`, `hour-by-hour ${fmt(a.grid_kwh, 1)} kWh (−${fmt(g.grid_kwh_saved_pct, 0)}%)`),
    stat("Treated on solar", `${fmt(b.solar_share_pct, 0)}%`, `hour-by-hour ${fmt(a.solar_share_pct, 0)}%`),
    stat("Greywater spilled", `${fmt(b.overflow_l)} L`, `hour-by-hour ${fmt(a.overflow_l)} L`),
    stat("Water reused", `${fmtK(b.reused_l)} L`, g.extra_reused_l > 0 ? `+${fmt(g.extra_reused_l)} L more` : "same as hour-by-hour"),
  ].join("");
  $("pl-season").textContent = `Across all 90 days: ${fmt(S.grid_kwh_saved_pct, 1)}% less grid power for treatment (${fmt(S.grid_kwh_myopic)} → ${fmt(S.grid_kwh_lookahead)} kWh) and untreated greywater spilled to sewer falls from ${fmt(S.overflow_myopic_l / 1000)} to ${fmt(S.overflow_lookahead_l / 1000)} m³. Reuse is the same, because demand, not treatment, is the limit; the money saved is small (AED ${fmt(S.aed_saved)}), so the bigger value is greener treatment and less spill.`;
  plannerHour(i);
}
function stopPlay() {
  clearInterval(state.playTimer); state.playTimer = null;
  if ($("pl-play")) $("pl-play").textContent = "▶ Play 24 h";
}
function togglePlay() {
  if (state.playTimer) return stopPlay();
  let i = +$("pl-scrub").value;
  if (i >= 23) i = 0;
  $("pl-play").textContent = "■ Pause";
  plannerHour(i);
  state.playTimer = setInterval(() => {
    i += 1;
    if (i > 23) return stopPlay();
    plannerHour(i);
  }, 650);
}

/* ---------------- field ops ---------------- */
async function loadOps() {
  const [regional, all] = await Promise.all([apiGet(`/api/ops?region=${state.region}`), state.ops && state.ops.work_orders_all ? null : apiGet("/api/ops?region=ALL")]);
  const keepAll = state.ops ? state.ops.work_orders_all : all.work_orders;
  state.ops = { ...regional, work_orders_all: keepAll };
  renderOps();
}
const ROLE = { technician: "Technician", plumber: "Plumber", leak_specialist: "Leak specialist" };
function crewNeed(cr) { return Object.entries(cr).map(([k, v]) => `${v}× ${ROLE[k]}`).join(", "); }
function renderOps() {
  const o = state.ops, s = o.summary;
  $("ops-title").textContent = `Field operations · ${REGION_NAMES[state.region]}`;
  $("ops-kpis").innerHTML = [
    kpi("Open work orders", fmt(s.open_work_orders), `${s.critical} critical`),
    kpi("SLA at risk", fmt(s.sla_at_risk), "at risk or breached"),
    kpi("People short right now", fmt(s.people_needed_now), "on jobs not fully crewed"),
    kpi("Crew available", `${s.crew_available} / ${s.crew_total}`, "not on a job"),
    kpi("Water lost on open leaks", `${fmt(s.litres_lost_open)} L`, "since detection"),
    kpi("Maintenance, next 28 d", fmt(s.pm_tasks_28d), `${fmt(s.pm_hours_28d)} person-hours`),
  ].join("");

  let wos = o.work_orders;
  if (state.woFilter === "critical") wos = wos.filter((w) => w.severity === "critical");
  if (state.woFilter === "risk") wos = wos.filter((w) => w.predicted_breach || w.sla_status !== "On track");
  $("wo-table").innerHTML = wos.length ? `<table><thead><tr><th>#</th><th>Issue · where</th><th>Building</th><th>Severity</th><th>Crew needed</th><th>AI dispatch</th><th class="num">SLA left</th><th>AI action</th></tr></thead><tbody>
    ${wos.map((w) => `<tr>
      <td><b class="nowrap">${w.wo_id}</b><span class="sub">${w.detected_at.slice(11)}</span></td>
      <td><b>${w.issue}</b><span class="sub">${esc(w.location)}</span><span class="sub" title="Why AI raised it">${esc(w.ai_reason)}</span></td>
      <td>${esc(w.building)}<span class="sub">${w.region} · ${esc(w.district)}</span></td>
      <td>${sevPill(w.severity)}</td>
      <td>${crewNeed(w.crew_required)}<span class="sub">~${w.est_hours_on_site} h on site</span></td>
      <td>${w.crew_short ? `<span class="pill pill-crit">✕ ${w.crew_short} short</span>` : `<span class="pill ${w.status === "Crew en route" ? "pill-ok" : "pill-info"}">${w.status === "Crew en route" ? "✓" : "◷"} ${w.status}</span>`}<span class="sub">ETA ${w.eta_at} · ${w.assigned_crew.join(", ")}</span></td>
      <td class="num">${w.hours_left < 0 ? `<span class="pill pill-crit">✕ ${fmt(-w.hours_left, 1)} h over</span>` : `${fmt(w.hours_left, 1)} h`}${w.predicted_breach && w.hours_left >= 0 ? `<span class="sub" style="color:${C.crit}">ETA misses SLA</span>` : ""}</td>
      <td style="max-width:220px">${esc(w.ai_action)}</td></tr>`).join("")}</tbody></table>` : `<div class="empty">No work orders match this filter.</div>`;

  $("crew-table").innerHTML = o.crews.length ? `<table><thead><tr><th>Crew</th><th>Role</th><th>Shift</th><th>Status</th><th class="num">Queue</th><th>Busy until</th></tr></thead><tbody>
    ${o.crews.map((c) => `<tr><td><b>${c.crew_id}</b></td><td>${ROLE[c.role]}</td><td>${c.shift}</td><td>${c.status === "Available" ? `<span class="pill pill-ok">✓ Available</span>` : `<span class="pill pill-info">◷ ${c.current_job}</span>`}</td><td class="num">${c.jobs_queued}</td><td>${c.busy_until || "—"}</td></tr>`).join("")}</tbody></table>`
    : `<div class="empty">No field staff based here yet. Jobs are covered by neighbouring emirates.</div>`;

  const weeks = o.maintenance_weeks;
  const tasks = [...new Set(weeks.flatMap((w) => w.by_task.map((t) => t.task)))];
  const top = tasks.slice(0, 3);
  const seriesCols = [C.s1, C.s2, C.s3, C.neutral];
  const pmSeries = top.map((t, i) => ({ name: t, color: seriesCols[i], data: weeks.map((w) => (w.by_task.find((x) => x.task === t) || { hours: 0 }).hours), fmt: (v) => `${fmt(v, 1)} h` }));
  pmSeries.push({ name: "Other tasks", color: C.neutral, data: weeks.map((w) => w.by_task.filter((x) => !top.includes(x.task)).reduce((a, x) => a + x.hours, 0)), fmt: (v) => `${fmt(v, 1)} h` });
  $("pm-sub").textContent = `${fmt(s.pm_tasks_28d)} visits · ${fmt(s.pm_hours_28d)} person-hours · hover a week for the breakdown`;
  barChart("chart-pm", { labels: weeks.map((w) => `Week ${w.week}`), series: pmSeries, yUnit: "person-hours", valueLabels: (i) => `${fmt(weeks[i].hours, 0)} h` });
  $("pm-list").innerHTML = o.upcoming_maintenance.map((m) => `<div class="pm-item"><span class="d">${m.date.slice(5)}</span><span>${m.task}<span class="sub" style="display:block;color:${C.ink3};font-size:11.5px">${esc(m.building)} · ${m.region}</span></span><span>${m.hours} h</span></div>`).join("");

  renderHiring(o.hiring_plan);
  runWorkforce();
}
function renderHiring(plan) {
  barChart("chart-hiring", {
    labels: plan.map((q) => q.quarter.replace(" 20", " ’")),
    series: [
      { name: "Field crew", color: C.s1, data: plan.map((q) => q.field_fte) },
      { name: "Remote monitoring (NOC)", color: C.s2, data: plan.map((q) => q.noc_analysts) },
    ],
    yUnit: "people", valueLabels: (i) => `${plan[i].total_fte}`,
    extraTip: (i) => [{ name: "Buildings", color: "transparent", value: fmt(plan[i].buildings) }, { name: "New hires", color: "transparent", value: `+${Math.max(0, plan[i].new_hires)}` }],
  });
  const regs = Object.keys(plan[0].by_region_fte);
  $("hiring-table").innerHTML = `<table><thead><tr><th>Quarter</th><th class="num">Buildings</th><th class="num">Total people</th><th class="num">Hire this quarter</th>${regs.map((r) => `<th class="num">${r}</th>`).join("")}</tr></thead><tbody>
    ${plan.map((q) => `<tr><td><b>${q.quarter}</b></td><td class="num">${q.buildings}</td><td class="num">${q.total_fte}</td><td class="num">${q.new_hires > 0 ? `+${q.new_hires}` : "—"}</td>${regs.map((r) => `<td class="num">${q.by_region_fte[r]}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
}
async function runWorkforce() {
  const mult = +$("wf-mult").value, full = +$("wf-full").value / 100;
  const by = {};
  state.regions.regions.forEach((r) => { if (state.region === "ALL" || r.region_id === state.region) by[r.region_id] = Math.round(r.buildings_live * mult); });
  const plan = await apiPost("/api/ops/plan", { buildings_by_region: by, full_loop_share: full });
  const rows = plan.regions.filter((r) => r.buildings > 0);
  const tot = rows.reduce((a, r) => a + r.fte_total, 0);
  const cur = rows.reduce((a, r) => a + Object.values(r.current_staff).reduce((x, y) => x + y, 0), 0);
  const nb = rows.reduce((a, r) => a + r.buildings, 0);
  $("wf-tiles").innerHTML = [
    stat("Buildings", fmt(nb)),
    stat("Field people needed", fmt(tot), `${cur} on staff today`),
    stat("To hire", tot - cur > 0 ? `+${tot - cur}` : "0", tot - cur > 0 ? "before this base goes live" : "covered"),
    stat("NOC analysts", fmt(plan.noc_analysts), "24/7 remote monitoring"),
  ].join("");
  const a = plan.assumptions;
  $("wf-assume").innerHTML = `<b>Assumptions</b><ul><li>${a.productive_hours_per_fte_month} productive hours per person per month</li><li>Leak Guard upkeep ${a.pm_hours_per_building_month.leak_guard} h/building/month; Full Loop adds ${a.pm_hours_per_building_month.full_loop_extra} h (weekly reactor service)</li><li>${a.corrective_person_hours_per_leak} person-hours per leak; leak rate rises with building age</li><li>${a.oncall_rule}</li><li>${a.noc_rule}</li></ul>`;
  $("wf-table").innerHTML = `<table><thead><tr><th>Emirate</th><th class="num">Buildings</th><th class="num">Leaks/mo</th><th class="num">Technicians</th><th class="num">Plumbers</th><th class="num">Leak specialists</th><th class="num">Total</th><th class="num">On staff</th><th>Gap</th></tr></thead><tbody>
    ${rows.map((r) => { const c = Object.values(r.current_staff).reduce((x, y) => x + y, 0), g = r.fte_total - c; return `<tr><td><b>${r.region}</b></td><td class="num">${r.buildings}</td><td class="num">${r.leaks_per_month}</td><td class="num">${r.fte.technicians}</td><td class="num">${r.fte.plumbers}</td><td class="num">${r.fte.leak_specialists}</td><td class="num"><b>${r.fte_total}</b></td><td class="num">${c}</td><td>${g > 0 ? `<span class="pill pill-serious">● hire ${g}</span>` : `<span class="pill pill-ok">✓ ok</span>`}</td></tr>`; }).join("")}</tbody></table>`;
}

/* ---------------- GTM ---------------- */
function renderGtmStatic() {
  const g = state.gtm;
  $("gtm-insight").innerHTML = `<b>Why buildings, not the network:</b> ${esc(g.insight)}<div class="policy"><b>Policy fit:</b> ${esc(g.policy_hook)}</div>`;
  $("gtm-segments").innerHTML = g.segments.map((s) => `<div class="seg-card"><h4>${s.name}</h4><div class="row"><span class="pill ${s.priority === 1 ? "pill-info" : ""}">Priority ${s.priority}</span></div><div class="row"><b>Where:</b> ${s.where}</div><div class="row"><b>Pain:</b> ${s.pain}</div><div class="row"><b>Offer:</b> ${s.package}</div><div class="row"><b>Buyer:</b> ${s.buyer}</div></div>`).join("");
  $("gtm-phases").innerHTML = g.phases.map((p) => `<div class="tl-item"><div class="tl-dot"></div><div><h4>${p.phase}</h4><div class="w">${p.when}</div><div class="g">${p.goal}</div><div class="g" style="color:${C.ink3}">KPI: ${p.kpi}</div></div></div>`).join("");
  $("gtm-packages").innerHTML = `<table><thead><tr><th>Package</th><th>What's included</th><th class="num">Hardware</th><th class="num">SaaS / unit / mo</th><th class="num">Install</th></tr></thead><tbody>${g.packages.map((p) => `<tr><td><b>${p.name}</b></td><td>${p.what}</td><td class="num">${p.hardware_aed ? "AED " + fmt(p.hardware_aed) : "—"}</td><td class="num">${p.saas_aed_unit_month ? "AED " + p.saas_aed_unit_month : "40% of savings"}</td><td class="num">${p.install_days} d</td></tr>`).join("")}</tbody></table>`;
  $("gtm-service").innerHTML = `<table><thead><tr><th>Service level</th><th>Response</th><th>Who</th></tr></thead><tbody>
    <tr><td>${sevPill("critical")} Burst</td><td>Remote valve close at once · on site ≤ 2 h, 24/7</td><td>2 plumbers + technician</td></tr>
    <tr><td>${sevPill("high")} Trickle / overflow</td><td>On site ≤ 8 h</td><td>Plumber + technician</td></tr>
    <tr><td>${sevPill("medium")} Slow drift</td><td>Acoustic survey ≤ 48 h</td><td>Leak specialist + plumber</td></tr>
    <tr><td><span class="pill">◷ Preventive</span></td><td>Weekly reactor · monthly softener · quarterly calibration</td><td>Technician</td></tr></tbody></table>`;
  $("gtm-partners").innerHTML = `<table><thead><tr><th>Partner</th><th>Who</th><th>Role</th></tr></thead><tbody>${g.partners.map((p) => `<tr><td><b>${p.type}</b></td><td>${p.names}</td><td>${p.role}</td></tr>`).join("")}</tbody></table>`;
  renderGtmRegions();
}
function renderGtmRegions() {
  const g = state.gtm;
  const mx = Math.max(...g.regions.map((r) => r.addressable));
  $("gtm-regions").innerHTML = `<table><thead><tr><th>Emirate</th><th>Utility</th><th>Addressable older buildings</th><th class="num">Live</th><th class="num">Pipeline</th><th class="num">Hardness</th><th>Lead offer</th></tr></thead><tbody>
    ${g.regions.map((r) => `<tr class="${state.region === r.region_id ? "hl" : ""}"><td><b>${r.name}</b></td><td>${r.utility}</td><td><div class="bar-cell"><span class="bar" style="width:${(r.addressable / mx) * 90}px"></span>${fmt(r.addressable)}</div></td><td class="num">${r.live}</td><td class="num">${r.pipeline}</td><td class="num">${r.hardness_mgl}</td><td>${r.hardness_mgl >= 220 ? "Leak Guard + softening" : "Leak Guard → Full Loop"}</td></tr>`).join("")}</tbody></table>`;
}
function runGtmCalc() {
  const g = state.gtm, pkg = g.packages[state.gtmPkg];
  const units = +$("g-units").value, leakPct = +$("g-leak").value / 100, bursts = +$("g-burst").value, tariff = +$("g-tariff").value;
  const pu = g.pilot_per_unit, ps = g.pilot_summary;
  const yr = 365 / 90;
  const consumption_m3 = (pu.baseline_l / 1000) * yr * units;
  const leakAed = consumption_m3 * leakPct * 0.8 * tariff + bursts * 4000;
  const reuseAed = ((pu.reuse_l / 1000) * tariff + ps.reactor_electricity_saved_aed / 120) * yr * units;
  const gross = state.gtmPkg === 0 ? leakAed : leakAed + reuseAed;
  const fees = state.gtmPkg === 2 ? gross * 0.4 : pkg.saas_aed_unit_month * units * 12;
  const capex = pkg.hardware_aed * (state.gtmPkg === 1 ? Math.max(0.6, units / 120) : 1);
  const net = gross - fees;
  const payback = net > 0 && capex > 0 ? capex / (net / 12) : null;
  $("gtm-calc-title").textContent = `${pkg.name} · one ${units}-unit building`;
  $("gtm-tiles").innerHTML = [
    stat("Building saves / yr", `AED ${fmt(gross)}`, state.gtmPkg === 0 ? "leaks + avoided damage" : "leaks + reuse + energy"),
    stat("Pays AquaMind / yr", `AED ${fmt(fees)}`, state.gtmPkg === 2 ? "40% shared savings" : `AED ${pkg.saas_aed_unit_month}/unit/mo`),
    stat("Net to building / yr", `AED ${fmt(net)}`, net < 0 ? "not viable at these inputs" : ""),
    stat("Upfront", capex ? `AED ${fmt(capex)}` : "AED 0", state.gtmPkg === 2 ? "AquaMind funds the kit" : "hardware + install"),
    stat("Payback", capex === 0 ? "Immediate" : payback ? `${fmt(payback, 0)} months` : "Never", ""),
    stat("5-year net", `AED ${fmt(net * 5 - capex)}`, ""),
    stat("5-year ROI", capex > 0 ? `${fmt(((net * 5 - capex) / capex) * 100, 0)}%` : "n/a", capex > 0 ? "net gain ÷ upfront cost" : "no upfront cost"),
  ].join("");
  const years = [0, 1, 2, 3, 4, 5];
  lineChart("chart-gtm", {
    x: years.map((y) => `Yr ${y}`), yUnit: "cumulative AED", yFmt: (v) => (Math.abs(v) >= 1000 ? `${fmt(v / 1000, 0)}k` : fmt(v, 0)),
    hlines: [{ value: 0, label: "break-even" }],
    series: [{ name: "Cumulative net to building", data: years.map((y) => net * y - capex), color: C.s1, width: 2.4, fmt: (v) => `AED ${fmt(v)}` }],
  });
  legend("legend-gtm", [{ label: "Cumulative net cash to the building owner", color: C.s1 }]);
}

/* ---------------- impact ---------------- */
function renderImpact() {
  const d = state.overview, s = d.summary, dc = d.decalc_summary;
  $("impact-kpis").innerHTML = [
    kpi("Desalinated water avoided", `${fmtK(s.desalinated_water_avoided_litres)} L`, `${s.desalinated_reduction_pct}% of baseline`),
    kpi("Total saved", `AED ${fmt(s.total_dirhams_saved_aed)}`, `water ${fmt(s.water_bill_saved_aed)} + power ${fmt(s.reactor_electricity_saved_aed)}`),
    kpi("Leak water saved", `${fmt(s.leak_water_saved_litres)} L`, `of ${fmt(s.leak_water_total_litres)} L leaked`),
    kpi("Reactor energy saved", `${s.reactor_energy_saved_pct}%`, `${fmt(s.reactor_energy_saved_kwh)} kWh`),
    kpi("RO brine avoided", `${fmtK(s.brine_avoided_litres)} L`, `${fmt(s.co2_avoided_kg)} kg CO₂e avoided`),
    kpi("Scale prevented", `${fmt(dc.scale_prevented_kg)} kg`, `+${fmt(dc.cooling_blowdown_saved_l / 1000, 1)} m³ blowdown saved`),
  ].join("");
  const ds = d.daily_series;
  lineChart("chart-overview-daily", {
    x: ds.map((p) => p.date.slice(5)), yUnit: "m³ / day", yMin: 0, xTicks: 7,
    series: [
      { name: "Baseline mains", data: ds.map((p) => p.baseline_m3), color: C.s1, fmt: (v) => `${fmt(v, 1)} m³` },
      { name: "Reused greywater", data: ds.map((p) => p.reused_m3), color: C.s3, fill: "rgba(0,184,148,0.10)", fmt: (v) => `${fmt(v, 1)} m³` },
    ],
    extraTip: (i) => [{ name: "Outdoor temp", color: "transparent", value: `${ds[i].outdoor_temp} °C` }],
  });
  legend("legend-daily", [{ label: "Baseline mains (without AquaMind)", color: C.s1 }, { label: "Treated greywater reused", color: C.s3 }]);
  const ev = s.leak_events || [];
  const TL = { small_trickle: "Night trickle", burst: "Burst", slow_drift: "Slow drift" };
  $("leak-events").innerHTML = `<table><thead><tr><th>Start</th><th>Type</th><th class="num">Detected after</th><th class="num">Would leak</th><th class="num">Lost with AI</th><th class="num">Saved</th></tr></thead><tbody>
    ${ev.map((e) => `<tr><td>${e.start.slice(0, 16).replace("T", " ")}</td><td>${TL[e.type] || e.type}</td><td class="num">${e.detect_delay_h != null ? e.detect_delay_h + " h" : "missed"}</td><td class="num">${fmt(e.litres_total)} L</td><td class="num">${fmt(e.litres_lost_with_ai)} L</td><td class="num"><b>${fmt(e.litres_total - e.litres_lost_with_ai)} L</b></td></tr>`).join("")}</tbody></table>`;
  const rb = s.reused_breakdown_litres, am = d.algae_metrics;
  $("reuse-tiles").innerHTML = [stat("Cooling makeup", `${fmtK(rb.cooling)} L`), stat("Toilet flushing", `${fmtK(rb.flushing)} L`), stat("Irrigation", `${fmtK(rb.irrigation)} L`)].join("");
  $("model-tiles").innerHTML = [stat("Turbidity model R²", am.turbidity_r2, `MAE ${am.turbidity_mae_ntu} NTU`), stat("Nitrogen model R²", am.nitrogen_r2), stat("Phosphorus model R²", am.phosphorus_r2)].join("");
  $("citizen-table").innerHTML = `<table><thead><tr><th>#</th><th>Building</th><th>AquaMind</th><th class="num">L saved / unit</th><th class="num">AED / unit</th><th class="num">Score</th></tr></thead><tbody>
    ${d.citizen_leaderboard.map((b) => `<tr class="${b.building_id === "BLDG-AL-NOOR" ? "hl" : ""}"><td>${b.rank}</td><td><b>${b.name}</b><span class="sub">${b.district} · ${b.units} units</span></td><td>${b.aquamind_active ? '<span class="pill pill-ok">✓ Active</span>' : '<span class="pill">Not installed</span>'}</td><td class="num">${fmt(b.litres_saved_per_unit)}</td><td class="num">${fmt(b.aed_saved_per_unit, 2)}</td><td class="num"><b>${b.green_score}</b></td></tr>`).join("")}</tbody></table>`;
  const br = d.brine_module, bs = br.simulated_ro_brine_stream, mk = bs.recoverable_minerals_estimate_kg;
  $("brine-note").textContent = br.honest_note;
  $("brine-metrics").innerHTML = [stat("RO reject salinity", `${bs.salinity_tds_g_per_l} g/L`), stat("NaCl potential", `${fmt(mk.NaCl_industrial_salt)} kg`), stat("Mg(OH)₂ potential", `${fmt(mk.Mg_magnesium_hydroxide)} kg`), stat("Gypsum potential", `${fmt(mk.Ca_gypsum_stream)} kg`)].join("");
}
async function loadCsv(name) {
  const d = await apiGet(`/api/datasets/preview/${name}`);
  $("csv-row-count").textContent = `${fmt(d.rows)} rows`;
  const cols = d.columns.slice(0, 9);
  $("csv-preview-wrap").innerHTML = `<table><thead><tr>${cols.map((c) => `<th>${c}</th>`).join("")}</tr></thead><tbody>${d.sample.map((r) => `<tr>${cols.map((c) => `<td>${r[c] == null ? `<span style="color:${C.crit}">NaN</span>` : esc(r[c])}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
}

/* ---------------- navigation ---------------- */
function switchTab(tab) {
  document.querySelectorAll(".tab-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${tab}`));
  window.scrollTo({ top: 0, behavior: "smooth" });
  // charts measure their container, so redraw visible tab
  requestAnimationFrame(() => redraw(tab));
}
function redraw(tab) {
  try {
    if (tab === "leak" && state.leakRun) renderLeakRun(state.leakRun);
    if (tab === "treatment") { renderAlgaeCharts(state.algae); renderDecalcStatic(); if (state.harvest) renderHarvest(state.harvest); }
    if (tab === "router") { renderRouterHistory(state.router); if (state.plan) drawPlannerCharts(+$("pl-scrub").value); }
    if (tab === "ops" && state.ops) renderOps();
    if (tab === "gtm") runGtmCalc();
    if (tab === "impact") renderImpact();
  } catch (e) { console.error(e); }
}
async function setRegion(r) {
  state.region = r;
  $("region-filter").value = r;
  renderOverviewKpis();
  renderRegionPanel();
  renderBuildings();
  renderGtmRegions();
  await loadOps();
  renderMap();
  if (r !== "ALL") {
    const h = state.treatment.region_hardness[r];
    $("dc-h").value = h; $("dc-h-val").textContent = `${h} mg/L`;
    $("decalc-presets").querySelectorAll(".chip").forEach((c) => c.classList.toggle("active", c.dataset.r === r));
    runDecalc();
  }
}

async function demo(step) {
  document.querySelectorAll(".demo-step").forEach((b) => b.classList.toggle("active", +b.dataset.demo === step));
  if (step === 1) { await setRegion("ALL"); switchTab("overview"); }
  if (step === 2) { switchTab("leak"); await setLeak("small_trickle", 2.2, 1.5); }
  if (step === 3) { await setRegion("SHJ"); switchTab("ops"); toast("Night leak → work order raised → AI picks the nearest free crew"); }
  if (step === 4) { switchTab("treatment"); await setAlgae(38.5, 44); await setDecalcHardness(260); }
  if (step === 5) { switchTab("router"); await runRouter(); setTimeout(() => { $("planner-card").scrollIntoView({ behavior: "smooth", block: "start" }); $("pl-scrub").value = 0; togglePlay(); }, 400); }
  if (step === 6) { switchTab("impact"); }
}

function bindSlider(id, valId, f, onChange) {
  const el = $(id);
  el.addEventListener("input", () => ($(valId).textContent = f(+el.value)));
  if (onChange) el.addEventListener("change", onChange);
}
function bindSeg(id, attr, cb) {
  $(id).querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
    $(id).querySelectorAll("button").forEach((x) => x.classList.toggle("active", x === b));
    cb(b.dataset[attr]);
  }));
}

function wire() {
  document.querySelectorAll(".tab-btn").forEach((b) => b.addEventListener("click", () => switchTab(b.dataset.tab)));
  document.querySelectorAll(".demo-step").forEach((b) => b.addEventListener("click", () => demo(+b.dataset.demo)));
  $("region-filter").addEventListener("change", (e) => setRegion(e.target.value));
  bindSeg("map-metric", "metric", (m) => { state.mapMetric = m; renderMap(); renderRegionPanel(); });
  bindSeg("bld-filter", "f", (f) => { state.bldFilter = f; renderBuildings(); });
  bindSeg("wo-filter", "f", (f) => { state.woFilter = f; renderOps(); });
  bindSeg("gtm-pkg", "p", (p) => { state.gtmPkg = +p; runGtmCalc(); });
  $("map-show-leaks").addEventListener("change", renderMap);

  bindSlider("leak-rate", "leak-rate-val", (v) => `${v.toFixed(1)} L/min`);
  bindSlider("leak-hour", "leak-hour-val", hhmm);
  $("btn-run-leak").addEventListener("click", runLeakInjection);
  $("preset-normal").addEventListener("click", () => setLeak("none", 0, 1.5));
  $("preset-trickle").addEventListener("click", () => setLeak("small_trickle", 2.2, 1.5));
  $("preset-burst").addEventListener("click", () => setLeak("burst", 22, 13));
  $("preset-drift").addEventListener("click", () => setLeak("slow_drift", 4.5, 4));
  $("btn-leak-replay").addEventListener("click", () => {
    if (state.leakTimer && $("btn-leak-replay").textContent.startsWith("■")) { clearInterval(state.leakTimer); $("btn-leak-replay").textContent = "▶ Replay the day"; drawLeakChart(state.leakRun, state.leakRun.series.length); $("leak-clock").textContent = ""; return; }
    replayLeak();
  });
  bindSlider("pl-day", "pl-day-val", (v) => `Day ${v + 1}`, loadPlanner);
  bindSlider("pl-solar", "pl-solar-val", (v) => `${Math.round(v * 100)}%`, loadPlanner);
  $("pl-scrub").addEventListener("input", () => { stopPlay(); plannerHour(+$("pl-scrub").value); });
  $("pl-play").addEventListener("click", togglePlay);
  $("btn-leak-dispatch").addEventListener("click", () => { setRegion("AUH"); switchTab("ops"); toast("Work order created for Al Noor Residences · AI dispatching the nearest crew"); });

  bindSlider("alg-temp", "alg-temp-val", (v) => `${v.toFixed(1)} °C`);
  bindSlider("alg-inflow", "alg-inflow-val", (v) => `${v} NTU`);
  bindSlider("alg-solar", "alg-solar-val", (v) => `${v} kW`);
  bindSlider("alg-target", "alg-target-val", (v) => `${v.toFixed(1)} NTU`);
  $("btn-run-algae").addEventListener("click", runAlgae);
  $("algae-preset-mild").addEventListener("click", () => setAlgae(28, 25));
  $("algae-preset-summer").addEventListener("click", () => setAlgae(40, 45));
  $("algae-preset-solar").addEventListener("click", () => setAlgae(32, 48));

  bindSlider("dc-h", "dc-h-val", (v) => `${v} mg/L`, runDecalc);
  bindSlider("dc-t", "dc-t-val", (v) => `${v} °C`, runDecalc);
  bindSlider("dc-ph", "dc-ph-val", (v) => v.toFixed(1), runDecalc);
  bindSlider("dc-ct", "dc-ct-val", (v) => `${v} mg/L`, runDecalc);
  $("btn-run-decalc").addEventListener("click", runDecalc);

  [["rt-tank", (v) => `${fmt(v)} L`], ["rt-turb", (v) => `${v.toFixed(1)} NTU`], ["rt-cool", (v) => `${fmt(v)} L`], ["rt-flush", (v) => `${fmt(v)} L`], ["rt-irrig", (v) => `${fmt(v)} L`]]
    .forEach(([id, f]) => bindSlider(id, `${id}-val`, f, runRouter));
  $("btn-run-router").addEventListener("click", runRouter);

  bindSlider("wf-mult", "wf-mult-val", (v) => `×${v.toFixed(1)}`, runWorkforce);
  bindSlider("wf-full", "wf-full-val", (v) => `${v}%`, runWorkforce);

  bindSlider("g-units", "g-units-val", (v) => `${v}`, runGtmCalc);
  bindSlider("g-leak", "g-leak-val", (v) => `${v}%`, runGtmCalc);
  bindSlider("g-burst", "g-burst-val", (v) => `${v}`, runGtmCalc);
  bindSlider("g-tariff", "g-tariff-val", (v) => `AED ${v.toFixed(2)}/m³`, runGtmCalc);
  ["g-units", "g-leak", "g-burst", "g-tariff"].forEach((id) => $(id).addEventListener("input", runGtmCalc));

  $("csv-selector").addEventListener("change", (e) => loadCsv(e.target.value));
  let rt;
  window.addEventListener("resize", () => { clearTimeout(rt); rt = setTimeout(() => { const a = document.querySelector(".tab-btn.active"); redraw(a.dataset.tab); }, 150); });
}

async function init() {
  wire();
  const [overview, regions, buildings, leak, algae, router, treatment, gtm, harvest, plan] = await Promise.all([
    apiGet("/api/overview"), apiGet("/api/regions"), apiGet("/api/buildings"), apiGet("/api/leak/overview"),
    apiGet("/api/algae/overview"), apiGet("/api/router/overview"), apiGet("/api/treatment/overview"), apiGet("/api/gtm"),
    apiGet("/api/algae/harvest"), apiGet("/api/planner?day=83&solar_share=0.3"),
  ]);
  Object.assign(state, { overview, regions, buildings: buildings.buildings, algae, router, treatment, gtm, harvest, plan });
  state.leakRun = leak.normal_day;

  renderOverviewKpis();
  renderRegionPanel();
  renderBuildings();
  await loadOps();
  renderMap();

  renderLeakBench(leak.model_metrics);
  renderLeakByType(leak.detection_by_type);
  $("overview-alert-count").textContent = `${leak.alerts.length} alerts`;
  renderAlerts("overview-alert-list", leak.alerts);
  renderLeakRun(leak.normal_day);

  renderProcessFlow();
  renderAlgaeResult(algae.default_optimisation);
  renderDecalc(treatment.default_optimisation);
  renderDecalcStatic();
  renderRouter(router.default_allocation);
  renderHarvest(harvest);
  renderPlanner(0);
  renderGtmStatic();
  runGtmCalc();
  renderImpact();
  loadCsv("mains_flow");
}

window.addEventListener("DOMContentLoaded", () => init().catch((e) => { console.error(e); toast(`Could not load data: ${e.message}`); }));
