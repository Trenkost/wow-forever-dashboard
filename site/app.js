"use strict";

// ---------- data ----------
const HOUSE_STYLE = {
  Horde: { color: "var(--horde)", dash: "" },
  Alliance: { color: "var(--alliance)", dash: "" },
  Blackwater: { color: "var(--blackwater)", dash: "6 4" }, // dashed: second cue besides color
};
const state = {
  meta: null, latest: null, items: {}, houses: [], rows: [],
  sort: { key: "units", dir: -1 }, metric: 1, shown: 100,
  shards: {}, watch: new Set(JSON.parse(localStorage.getItem("watch") || "[]")),
};

async function getJSON(path) {
  const r = await fetch(path, { cache: "no-cache" });
  if (!r.ok) throw new Error(`${path}: HTTP ${r.status}`);
  return r.json();
}

async function load() {
  const status = document.getElementById("status");
  try {
    const [meta, latest, items] = await Promise.all([
      getJSON("data/meta.json"), getJSON("data/latest.json"), getJSON("data/items.json"),
    ]);
    state.meta = meta; state.latest = latest; state.items = items;
  } catch (e) {
    status.textContent = "No price data yet. The first hourly update hasn't run.";
    return;
  }
  const byId = Object.fromEntries((state.meta.houses || []).map(h => [h.id, h]));
  state.houses = (state.latest.houses || []).map((id, idx) => ({
    id, idx, name: byId[id]?.name || `House ${id}`, cut: byId[id]?.cut ?? 0.05, info: byId[id],
  }));
  state.rows = Object.entries(state.latest.items || {}).map(([id, per]) => {
    const info = state.items[id];
    const units = per.reduce((s, p) => s + (p ? p[3] : 0), 0);
    return { id: +id, per, units, name: info ? info[0] : `Item ${id}`, quality: info ? info[1] : "COMMON", icon: info ? info[4] : "" };
  });
  if (!state.rows.length) {
    status.textContent = state.meta.status ? `Waiting: ${state.meta.status}.` : "No listings in the last scan.";
    return;
  }
  const t = state.latest.updatedAt || state.meta.updatedAt;
  status.textContent = `${state.rows.length.toLocaleString()} items across ${state.houses.map(h => h.name).join(", ")} · ` +
    `US Normal · updated ${t ? timeAgo(t) : "unknown"}`;
  renderPrices(); renderGaps(); renderWatch();
}

// ---------- formatting ----------
function money(c) {
  if (c == null) return "–";
  c = Math.round(c);
  const g = Math.floor(c / 10000), s = Math.floor((c % 10000) / 100), cu = c % 100;
  const parts = [];
  if (g) parts.push(`${g.toLocaleString()}<span class="gold">g</span>`);
  if (g || s) parts.push(`${g ? String(s).padStart(2, "0") : s}<span class="silver">s</span>`);
  parts.push(`${(g || s) ? String(cu).padStart(2, "0") : cu}<span class="copper">c</span>`);
  return parts.join(" ");
}
function moneyText(c) { return money(c).replace(/<[^>]+>/g, ""); }
function timeAgo(sec) {
  const m = Math.round((Date.now() / 1000 - sec) / 60);
  if (m < 1) return "just now";
  if (m < 60) return `${m} min ago`;
  const h = Math.round(m / 60);
  return h < 48 ? `${h} h ago` : `${Math.round(h / 24)} days ago`;
}
function esc(s) { return String(s).replace(/[&<>"]/g, ch => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[ch])); }
function itemCell(r) {
  const icon = r.icon ? `<img src="${esc(r.icon)}" alt="" loading="lazy">` : `<span class="noicon"></span>`;
  return `<span class="item">${icon}<span class="q-${esc(r.quality)}">${esc(r.name)}</span></span>`;
}
function swatch(h) { return `<span class="sw" style="background:${HOUSE_STYLE[h.name]?.color || "var(--accent)"}"></span>`; }
function starBtn(id) {
  const on = state.watch.has(id);
  return `<button class="star ${on ? "on" : ""}" data-star="${id}" aria-label="${on ? "Remove from" : "Add to"} watchlist">${on ? "★" : "☆"}</button>`;
}

// ---------- prices table ----------
function priceHeader() {
  const cols = state.houses.map(h =>
    `<th class="num" data-sort="p${h.idx}">${swatch(h)}${esc(h.name)}</th><th class="num hide-sm" data-sort="q${h.idx}">Qty</th>`).join("");
  return `<tr><th></th><th data-sort="name">Item</th>${cols}</tr>`;
}
function priceRow(r) {
  const cells = state.houses.map(h => {
    const p = r.per[h.idx];
    return p ? `<td class="num">${money(p[state.metric])}</td><td class="num dim hide-sm">${p[3].toLocaleString()}</td>`
             : `<td class="num dim">–</td><td class="num dim hide-sm">–</td>`;
  }).join("");
  return `<tr data-id="${r.id}"><td>${starBtn(r.id)}</td><td>${itemCell(r)}</td>${cells}</tr>`;
}
function sortRows(rows, sort) {
  const { key, dir } = sort;
  const val = r => {
    if (key === "name") return r.name.toLowerCase();
    if (key === "units") return r.units;
    const idx = +key.slice(1);
    const p = r.per[idx];
    if (!p) return null;
    return key[0] === "p" ? p[state.metric] : p[3];
  };
  return rows.slice().sort((a, b) => {
    const va = val(a), vb = val(b);
    if (va == null) return 1;
    if (vb == null) return -1;
    return va < vb ? -dir : va > vb ? dir : 0;
  });
}
function filteredRows() {
  const q = document.getElementById("search").value.trim().toLowerCase();
  if (!q) return state.rows;
  return state.rows.filter(r => r.name.toLowerCase().includes(q) || String(r.id) === q);
}
function renderPrices() {
  const table = document.getElementById("price-table");
  table.tHead.innerHTML = priceHeader();
  const rows = sortRows(filteredRows(), state.sort);
  table.tBodies[0].innerHTML = rows.slice(0, state.shown).map(priceRow).join("") ||
    `<tr><td colspan="${2 + state.houses.length * 2}" class="dim">No items match.</td></tr>`;
  const more = document.getElementById("more");
  more.hidden = rows.length <= state.shown;
  more.textContent = `Show more (${(rows.length - state.shown).toLocaleString()} left)`;
}
function renderWatch() {
  const table = document.getElementById("watch-table");
  table.tHead.innerHTML = priceHeader();
  const rows = sortRows(state.rows.filter(r => state.watch.has(r.id)), { key: "name", dir: 1 });
  table.tBodies[0].innerHTML = rows.map(priceRow).join("") ||
    `<tr><td colspan="${2 + state.houses.length * 2}" class="dim">Star items in the Prices tab to track them here.</td></tr>`;
}

// ---------- faction gaps ----------
function renderGaps() {
  const route = document.getElementById("gap-route").value;
  const minQty = +document.getElementById("gap-qty").value || 1;
  const houses = state.houses.filter(h => route === "all" || h.name !== "Alliance");
  const out = [];
  for (const r of state.rows) {
    let best = null;
    for (const b of houses) for (const s of houses) {
      if (b === s) continue;
      const pb = r.per[b.idx], ps = r.per[s.idx];
      if (!pb || !ps || ps[3] < minQty) continue;
      const buy = pb[0], sell = ps[1] * (1 - s.cut), profit = sell - buy;
      if (profit > 0 && (!best || profit > best.profit)) best = { r, b, s, buy, sell, profit, margin: profit / buy };
    }
    if (best) out.push(best);
  }
  out.sort((x, y) => y.profit - x.profit);
  document.querySelector("#gap-table tbody").innerHTML = out.slice(0, 200).map(g => `
    <tr data-id="${g.r.id}"><td>${itemCell(g.r)}</td>
      <td>${swatch(g.b)}${esc(g.b.name)}</td><td class="num">${money(g.buy)}</td>
      <td>${swatch(g.s)}${esc(g.s.name)}</td><td class="num">${money(g.sell)}</td>
      <td class="num good">${money(g.profit)}</td><td class="num">${Math.round(g.margin * 100)}%</td></tr>`).join("") ||
    `<tr><td colspan="7" class="dim">No profitable gaps right now with these filters.</td></tr>`;
}

// ---------- item detail ----------
async function history(id) {
  const shard = id % (state.meta.shards || 64);
  if (!state.shards[shard]) state.shards[shard] = getJSON(`data/history/${shard}.json`).catch(() => ({}));
  return (await state.shards[shard])[id] || {};
}
async function openDetail(id) {
  const r = state.rows.find(x => x.id === id);
  if (!r) return;
  const info = state.items[id];
  const sub = info ? [info[2], info[3]].filter(Boolean).join(" · ") : "Name not in Blizzard's Forever item data yet";
  const stats = state.houses.map(h => {
    const p = r.per[h.idx];
    return `<div class="stat"><div class="label">${swatch(h)}${esc(h.name)} <span>(${Math.round(h.cut * 100)}% cut)</span></div>
      <div class="value">${p ? money(p[1]) : "Not listed"}</div>
      <div class="small">${p ? `Lowest ${moneyText(p[0])} · median ${moneyText(p[2])} · ${p[3].toLocaleString()} units in ${p[4]} listings` : ""}</div></div>`;
  }).join("");
  const body = document.getElementById("detail-body");
  body.innerHTML = `
    <div class="detail-head">${r.icon ? `<img src="${esc(r.icon)}" alt="">` : ""}
      <div><h2 class="q-${esc(r.quality)}">${esc(r.name)}</h2><div class="meta">Item ${id}${sub ? " · " + esc(sub) : ""}</div></div>
      <span style="margin-left:auto">${starBtn(id)}</span></div>
    <div class="stat-row">${stats}</div>
    <div class="chart-controls">
      <strong>Market value over time</strong>
      <div class="legend">${state.houses.map(h => `<span><i style="border-color:${HOUSE_STYLE[h.name]?.color};${HOUSE_STYLE[h.name]?.dash ? "border-top-style:dashed" : ""}"></i>${esc(h.name)}</span>`).join("")}</div>
      <div class="seg" role="group">${["1d", "7d", "14d", "All"].map((k, i) => `<button data-range="${k}" aria-pressed="${i === 1}">${k}</button>`).join("")}</div>
    </div>
    <div class="chart-wrap" id="chart"></div>
    <details class="table-view"><summary>Show as table</summary><div id="chart-table"></div></details>`;
  document.getElementById("detail").showModal();
  const hist = await history(id);
  const draw = range => drawChart(hist, range);
  body.querySelectorAll("[data-range]").forEach(b => b.onclick = () => {
    body.querySelectorAll("[data-range]").forEach(x => x.setAttribute("aria-pressed", x === b));
    draw(b.dataset.range);
  });
  draw("7d");
}

function seriesFor(hist, range) {
  const nowH = Math.floor(Date.now() / 3600000);
  const span = { "1d": 24, "7d": 168, "14d": 336 }[range];
  return state.houses.map(h => {
    const e = hist[h.id] || { h: [], d: [] };
    let pts;
    if (span) pts = e.h.filter(p => p[0] > nowH - span).map(p => ({ t: p[0] * 3600, min: p[1], mkt: p[2], qty: p[3] }));
    else pts = e.d.map(p => ({ t: p[0] * 86400 + 43200, min: p[1], mkt: p[2], qty: p[3] }))
      .concat(e.h.map(p => ({ t: p[0] * 3600, min: p[1], mkt: p[2], qty: p[3] })));
    return { house: h, pts };
  });
}

function drawChart(hist, range) {
  const el = document.getElementById("chart");
  const series = seriesFor(hist, range);
  const all = series.flatMap(s => s.pts);
  const tableEl = document.getElementById("chart-table");
  if (all.length < 2) {
    el.innerHTML = `<p class="note" style="padding:30px 0;text-align:center">Not enough history yet for this range. A point is added every hour.</p>`;
    tableEl.innerHTML = "";
    return;
  }
  const W = 800, H = 280, m = { l: 70, r: 84, t: 12, b: 28 };
  const t0 = Math.min(...all.map(p => p.t)), t1 = Math.max(...all.map(p => p.t));
  const yMax = niceMax(Math.max(...all.map(p => p.mkt)));
  const x = t => m.l + (t1 === t0 ? 0 : (t - t0) / (t1 - t0)) * (W - m.l - m.r);
  const y = v => H - m.b - (v / yMax) * (H - m.t - m.b);
  const gap = range === "All" ? 2 * 86400 : 2 * 3600; // break the line across missing scans
  const yTicks = [0, .25, .5, .75, 1].map(f => f * yMax);
  const xTicks = 5;
  let svg = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Market value over time by auction house">`;
  svg += `<g class="axis">` + yTicks.map(v => `<line class="gridline" x1="${m.l}" x2="${W - m.r}" y1="${y(v)}" y2="${y(v)}"/>
    <text x="${m.l - 8}" y="${y(v) + 4}" text-anchor="end">${moneyText(v)}</text>`).join("");
  for (let i = 0; i <= xTicks; i++) {
    const t = t0 + (t1 - t0) * i / xTicks;
    svg += `<text x="${x(t)}" y="${H - 8}" text-anchor="middle">${fmtTime(t, t1 - t0)}</text>`;
  }
  svg += `</g>`;
  const ends = [];
  for (const s of series) {
    if (!s.pts.length) continue;
    const st = HOUSE_STYLE[s.house.name] || { color: "var(--accent)", dash: "" };
    let d = "", prev = null;
    for (const p of s.pts) {
      d += `${prev && p.t - prev.t <= gap ? "L" : "M"}${x(p.t).toFixed(1)},${y(p.mkt).toFixed(1)}`;
      prev = p;
    }
    svg += `<path d="${d}" fill="none" stroke="${st.color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" ${st.dash ? `stroke-dasharray="${st.dash}"` : ""}/>`;
    const last = s.pts[s.pts.length - 1];
    if (s.pts.length === 1 || s.pts.every(p => p === last)) svg += `<circle cx="${x(last.t)}" cy="${y(last.mkt)}" r="4" fill="${st.color}"/>`;
    ends.push({ y: y(last.mkt), x: x(last.t), name: s.house.name });
  }
  // Direct labels at line ends, nudged apart so they never overlap.
  ends.sort((a, b) => a.y - b.y);
  for (let i = 1; i < ends.length; i++) if (ends[i].y - ends[i - 1].y < 14) ends[i].y = ends[i - 1].y + 14;
  svg += ends.map(e => `<text x="${W - m.r + 6}" y="${e.y + 4}" font-size="11" fill="var(--text-secondary)">${esc(e.name)}</text>`).join("");
  svg += `<line id="xh" y1="${m.t}" y2="${H - m.b}" stroke="var(--text-secondary)" stroke-width="1" opacity="0"/>`;
  svg += `<g id="xh-dots"></g><rect x="${m.l}" y="${m.t}" width="${W - m.l - m.r}" height="${H - m.t - m.b}" fill="transparent" id="hit"/></svg><div class="tip" hidden></div>`;
  el.innerHTML = svg;

  // Crosshair + tooltip
  const svgEl = el.querySelector("svg"), tip = el.querySelector(".tip"), xh = el.querySelector("#xh"), dots = el.querySelector("#xh-dots");
  const times = [...new Set(all.map(p => p.t))].sort((a, b) => a - b);
  svgEl.querySelector("#hit").addEventListener("mousemove", ev => {
    const box = svgEl.getBoundingClientRect();
    const px = (ev.clientX - box.left) * W / box.width;
    const tAt = t0 + (px - m.l) / (W - m.l - m.r) * (t1 - t0);
    const t = times.reduce((a, b) => Math.abs(b - tAt) < Math.abs(a - tAt) ? b : a);
    xh.setAttribute("x1", x(t)); xh.setAttribute("x2", x(t)); xh.setAttribute("opacity", .5);
    let rows = "", dotSvg = "";
    for (const s of series) {
      const p = s.pts.find(q => q.t === t);
      const c = HOUSE_STYLE[s.house.name]?.color;
      if (p) dotSvg += `<circle cx="${x(t)}" cy="${y(p.mkt)}" r="4" fill="${c}" stroke="var(--surface-1)" stroke-width="2"/>`;
      rows += `<div class="row"><span><i style="background:${c}"></i> ${esc(s.house.name)}</span><span>${p ? moneyText(p.mkt) + ` · ${p.qty.toLocaleString()} units` : "no data"}</span></div>`;
    }
    dots.innerHTML = dotSvg;
    tip.innerHTML = `<div style="margin-bottom:3px;color:var(--text-secondary)">${new Date(t * 1000).toLocaleString([], { month: "short", day: "numeric", hour: range === "All" ? undefined : "numeric" })}</div>${rows}`;
    tip.hidden = false;
    const left = x(t) * box.width / W;
    tip.style.left = `${Math.min(left + 12, box.width - tip.offsetWidth - 4)}px`;
    tip.style.top = `8px`;
  });
  svgEl.querySelector("#hit").addEventListener("mouseleave", () => { tip.hidden = true; xh.setAttribute("opacity", 0); dots.innerHTML = ""; });

  // Table view of the same points
  const rowsByT = times.slice().reverse().map(t => `<tr><td>${new Date(t * 1000).toLocaleString()}</td>${series.map(s => {
    const p = s.pts.find(q => q.t === t);
    return `<td class="num">${p ? money(p.mkt) : "–"}</td><td class="num dim">${p ? p.qty.toLocaleString() : ""}</td>`;
  }).join("")}</tr>`).join("");
  tableEl.innerHTML = `<table class="grid"><thead><tr><th>Time</th>${series.map(s => `<th class="num">${esc(s.house.name)}</th><th class="num">Qty</th>`).join("")}</tr></thead><tbody>${rowsByT}</tbody></table>`;
}
function niceMax(v) {
  if (v <= 0) return 1;
  const p = Math.pow(10, Math.floor(Math.log10(v)));
  for (const k of [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10]) if (v <= k * p) return k * p;
  return 10 * p;
}
function fmtTime(t, span) {
  const d = new Date(t * 1000);
  return span <= 2 * 86400 ? d.toLocaleTimeString([], { hour: "numeric" }) : d.toLocaleDateString([], { month: "short", day: "numeric" });
}

// ---------- wiring ----------
document.querySelectorAll(".tabs button").forEach(b => b.onclick = () => {
  document.querySelectorAll(".tabs button").forEach(x => x.setAttribute("aria-selected", x === b));
  document.querySelectorAll(".view").forEach(v => v.hidden = v.id !== `view-${b.dataset.view}`);
  if (b.dataset.view === "watch") renderWatch();
});
document.getElementById("search").addEventListener("input", () => { state.shown = 100; renderPrices(); });
document.getElementById("metric").addEventListener("change", e => { state.metric = +e.target.value; renderPrices(); renderWatch(); });
document.getElementById("more").onclick = () => { state.shown += 200; renderPrices(); };
document.getElementById("gap-route").onchange = renderGaps;
document.getElementById("gap-qty").oninput = renderGaps;
document.addEventListener("click", e => {
  const star = e.target.closest("[data-star]");
  if (star) {
    const id = +star.dataset.star;
    state.watch.has(id) ? state.watch.delete(id) : state.watch.add(id);
    localStorage.setItem("watch", JSON.stringify([...state.watch]));
    document.querySelectorAll(`[data-star="${id}"]`).forEach(s => s.outerHTML = starBtn(id));
    renderWatch();
    return;
  }
  const th = e.target.closest("th[data-sort]");
  if (th) {
    const key = th.dataset.sort;
    state.sort = { key, dir: state.sort.key === key ? -state.sort.dir : (key === "name" ? 1 : -1) };
    renderPrices();
    return;
  }
  const tr = e.target.closest("tbody tr[data-id]");
  if (tr && !e.target.closest("#detail")) openDetail(+tr.dataset.id);
});

load();
