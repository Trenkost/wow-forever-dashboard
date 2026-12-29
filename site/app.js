"use strict";

// ---------- data ----------
const HOUSE_STYLE = {
  Horde: { color: "var(--horde)", dash: "" },
  Alliance: { color: "var(--alliance)", dash: "" },
  Blackwater: { color: "var(--blackwater)", dash: "5 4" }, // dashed: second cue besides color
};
const state = {
  meta: null, latest: null, items: {}, houses: [], rows: [],
  sort: { key: "units", dir: -1 }, metric: +(localStorage.getItem("metric") ?? 10), shown: 100,
  shards: {}, watch: new Set(JSON.parse(localStorage.getItem("watch") || "[]")),
  chartHidden: new Set(JSON.parse(localStorage.getItem("chartHidden") || "[]")), // house ids (as strings) and "classic"
  // Houses each tab (F2-F7) shows, by view name: house ids. Missing = all houses of the region and ruleset.
  // Houses shown everywhere (the Houses menu at the top right). Older saves kept a list per tab: F2's wins.
  houseSel: (() => { try { return JSON.parse(localStorage.getItem("houses") || "null") ?? JSON.parse(localStorage.getItem("tabHouses") || "{}").prices ?? null; } catch { return null; } })(),
  view: "news", allHouses: [], rowsAll: [],
  // Extra panes under the item price chart: listing volume (on by default) and RSI (off by default).
  chartPanes: { bids: true, low: true, left: true, ...JSON.parse(localStorage.getItem("chartPanes") || '{"volume":true,"rsi":false}') },
  profs: new Set(JSON.parse(localStorage.getItem("profs") || "[]")), craft: null,
};

async function getJSON(path) {
  const r = await fetch(path, { cache: "no-cache" });
  if (!r.ok) throw new Error(`${path}: HTTP ${r.status}`);
  return r.json();
}

// Every file the tables are built from, fetched together. Optional ones come back null when missing.
async function fetchCore() {
  const [meta, latest, items, trends, invest, market, retailLaunches, variants, liquidity, spreads, gapLad, vendor, flipFills] = await Promise.all([
    getJSON("data/meta.json"), getJSON("data/latest.json"), getJSON("data/items.json"),
    getJSON("data/trends.json").catch(() => null), // optional: written by newer collector runs
    getJSON("data/invest.json").catch(() => null),  // optional: investment signals
    getJSON("data/market.json").catch(() => null),  // optional: gold traded per day
    getJSON("data/retail_launches.json").catch(() => null),  // optional: retail prices around expansion launches
    getJSON("data/variants.json").catch(() => null),  // optional: random-suffix variants ("of the Bear")
    getJSON("data/liquidity.json").catch(() => null),  // optional: sold per day and sell-through per house
    getJSON("data/spreads.json").catch(() => null),  // optional: same-house undercuts and gear bids
    getJSON("data/gaps.json").catch(() => null),  // optional: cheap listings per house, for "how many to buy"
    getJSON("data/vendor.json").catch(() => null),  // optional: vendor sell prices, for deposits
    getJSON("data/flip_fills.json").catch(() => null),  // optional: flip backtest re-scored without expiries
  ]);
  return { meta, latest, items, trends, invest, market, retailLaunches, variants, liquidity, spreads, gapLad, vendor, flipFills };
}
// Put fetched data into state and build the item rows (state.rowsAll).
function applyCore(d) {
  state.vendor = d.vendor || {};
  state.flipFills = d.flipFills;
  state.spreads = d.spreads;
  state.gapLad = d.gapLad;
  state.variants = d.variants;
  state.liq = d.liquidity;
  state.meta = d.meta; state.latest = d.latest; state.items = d.items; state.trends = d.trends; state.invest = d.invest; state.market = d.market;
  state.retailLaunches = d.retailLaunches;
  state.flipSets = null;
  const byId = Object.fromEntries((state.meta.houses || []).map(h => [h.id, h]));
  state.allHouses = (state.latest.houses || []).map((id, idx) => ({
    id, idx, name: byId[id]?.name || `House ${id}`, cut: byId[id]?.cut ?? 0.05, info: byId[id],
  }));
  // trends.json lists houses in its own order; map them onto latest.json's.
  const tIdx = state.allHouses.map(h => (state.trends?.houses || []).indexOf(h.id));
  state.rowsAll = Object.entries(state.latest.items || {}).map(([id, per]) => {
    const info = state.items[id];
    const units = per.reduce((s, p) => s + (p ? p[3] : 0), 0);
    const t = state.trends?.items?.[id];
    const chg = state.allHouses.map((h, i) => (t && tIdx[i] >= 0 && t[0][tIdx[i]] != null) ? t[0][tIdx[i]] / 10 : null);
    const chg7 = state.allHouses.map((h, i) => (t?.[3] && tIdx[i] >= 0 && t[3][tIdx[i]] != null) ? t[3][tIdx[i]] / 10 : null);
    const chg1 = state.allHouses.map((h, i) => (t?.[4] && tIdx[i] >= 0 && t[4][tIdx[i]] != null) ? t[4][tIdx[i]] / 10 : null);
    const sparkHouse = t ? state.allHouses.find((h, i) => tIdx[i] === t[1]) : null;
    return {
      id: +id, per, units, name: info ? info[0] : `Item ${id}`, quality: info ? info[1] : "COMMON", icon: info ? info[4] : "",
      cls: info ? info[2] || "" : "", sub: info ? info[3] || "" : "",
      chg, chg7, chg1, spark: t && t[2].length ? t[2] : null, sparkHouse,
    };
  });
  state.rowsAll.push(...variantRows(tIdx));
  state.engineRows = null;
  injectFair();
  finishRows(state.rowsAll);
}
// The two files that load after the tables (they are large): refetched on every live update too.
function loadLate() {
  // Market-wide heatmap loads on its own so it never delays the prices.
  getJSON("data/heatmap.json").then(hm => { state.heat = hm; renderMarketHeat(); }).catch(() => renderMarketHeat());
  // Blizzard hotfix and patch notes matched to items (collector/patchnotes.py): the News tab's Patch notes section, the item
  // window's notes and the hotfix markers on its chart.
  getJSON("data/patchnotes.json").then(pn => {
    state.patch = pn; state.pnIdx = null; renderPatch();
    if (state.detailId != null) { renderPatchPanel(state.detailId); state.redrawDetail?.(); }
  }).catch(() => { state.patch = state.patch || { missing: true }; renderPatch(); });
  // Market bulletin (collector/bulletin.py): the F1 News tab.
  // Live updates refetch it every hour; News redraws only when the bulletin actually changed, so an
  // unchanged one doesn't reset charts someone is zoomed into.
  getJSON("data/bulletin.json").then(b => {
    if (state.news && !state.news.missing && state.news.updatedAt === b.updatedAt) return;
    state.news = b; renderNews();
  })
    .catch(() => { state.news = state.news || { missing: true }; renderNews(); });
  // How long faction gaps last (collector/gap_history.py): a few MB, so it loads after the tables.
  getJSON("data/refs.json").then(rf => { state.refs = rf; renderGaps(); }).catch(() => { state.refs = { items: {}, houses: [] }; renderGaps(); });
  // Pricing engine (collector/engine.py): fair price, forecasts and engine buys. F3 and the item window.
  getJSON("data/engine.json").then(en => {
    state.engine = en;
    renderGaps();  // F4's engine check; it also redraws F3 (grades, engine buys)
    onEngine();
  }).catch(() => { state.engine = { missing: true }; renderEngineBuys(); });
  getJSON("data/gap_history.json").then(gh => {
    state.gapHist = gh; renderGaps();
    if (state.detailId != null) renderGapHist(state.detailId);
  }).catch(() => { state.gapHist = { missing: true }; renderGaps(); if (state.detailId != null) renderGapHist(state.detailId); });
}

async function load() {
  const status = document.getElementById("status");
  try {
    applyCore(await fetchCore());
  } catch (e) {
    status.textContent = "No price data yet. The first hourly update hasn't run.";
    live.start();  // the first update may land while this page is open
    return;
  }
  if (!state.rowsAll.length) {
    status.textContent = state.meta.status ? `Waiting: ${state.meta.status}.` : "No listings in the last scan.";
    live.start();
    return;
  }
  initRealm();
  applyMarket();
  initFilters(); renderTicker(); renderPrices(); renderGaps(); renderWatch(); renderMovers(); renderInvest(); renderMarket(); renderTrades();
  loadLate();
  state.loaded = true;
  alCheck();
  live.start();
}

// ---------- patch notes (News › Patch notes) ----------
// patchnotes.json: notes [{d, cat, sub, text, src, items: [{id, name, role, dir, why, conf, move, score}]}],
// newest first. dir is the collector's rule-based guess (1 up, -1 down, 0 none); move is what the
// market value actually did, the 3 days after the note against the 3 days before (all houses averaged).
function pnIndex() {
  if (state.pnIdx) return state.pnIdx;
  const idx = {};
  for (const n of state.patch?.notes || []) for (const h of n.items || []) (idx[h.id] ||= []).push({ n, h });
  return (state.pnIdx = idx);
}
const pnFor = id => pnIndex()[baseOf(id)] || [];
function pnCall(h) {
  const k = h.dir > 0 ? "up" : h.dir < 0 ? "down" : "none";
  const txt = { up: "▲ Up", down: "▼ Down", none: "– No call" }[k];
  return `<span class="pn-call ${k}${h.conf === "low" && k !== "none" ? " low" : ""}" title="${esc(h.why)} (${esc(h.conf)} confidence)">${txt}</span>`;
}
// The score uses net: the item's move with the whole market's move over the same days taken out
// (collector/patchnotes.py), so a call isn't marked wrong only because every price fell that week.
function pnMove(h, d) {
  if (h.move == null) return Date.now() / 1000 - Date.parse(d + "T00:00:00Z") / 1000 > 5 * 86400
    ? `<span class="dim" title="Not enough price history on both sides of the note">no price data</span>`
    : `<span class="dim" title="Scored once 1 to 3 days of prices after the note are in">waiting</span>`;
  const v = h.net ?? h.move;
  const pct = n => `${Math.round(n * 100) > 0 ? "+" : ""}${Math.round(n * 100)}%`;
  const cls = Math.abs(v) < (state.patch?.minMove ?? 0.05) ? "" : v > 0 ? "up" : "down";
  const tip = h.mkt != null ? `Item ${pct(h.move)}, whole market ${pct(h.mkt)} over the same days: ${pct(v)} against the market` : "";
  const badge = h.score ? ` <span class="pn-score ${h.score}">${{ hit: "right", miss: "wrong", flat: "flat" }[h.score]}</span>` : "";
  return `<span class="chg ${cls}" title="${esc(tip)}">${pct(v)}${h.mkt != null ? ` <span class="dim">vs mkt</span>` : ""}</span>${badge}`;
}
const pnDate = d => new Date(d + "T12:00:00Z").toLocaleDateString(undefined, { month: "short", day: "numeric", timeZone: "UTC" });
function pnItemLine(h, d, link = true) {
  const r = state.rowsAll?.find(x => x.id === h.id);
  const tag = { material: "reagent", recipe: "recipe", group: "in a group the note names", product: "crafted from a changed reagent" }[h.role];
  const name = esc(h.name) + (tag ? ` <span class="dim">(${tag})</span>` : "");
  const label = link ? `<a href="#" data-open="${h.id}" class="q-${esc(r?.quality || "COMMON")}">${name}</a>` : name;
  return `<div class="pn-item">${label} ${pnCall(h)} <span class="pn-why dim">${esc(h.why)}</span> <span class="pn-move">${pnMove(h, d)}</span></div>`;
}
function renderPatch() {
  const tb = document.querySelector("#pn-table tbody");
  if (!tb) return;
  const pn = state.patch;
  if (!pn || pn.missing) {
    tb.innerHTML = `<tr><td colspan="4" class="note">${pn?.missing ? "No patch notes yet: they are fetched by the hourly update." : "Loading…"}</td></tr>`;
    return;
  }
  const onlyItems = document.getElementById("pn-items").checked;
  const q = document.getElementById("pn-q").value.trim().toLowerCase();
  const notes = (pn.notes || []).filter(n => (!onlyItems || n.items.length)
    && (!q || n.text.toLowerCase().includes(q) || n.items.some(h => h.name.toLowerCase().includes(q))));
  const sc = pn.score || {}, scored = (sc.hit || 0) + (sc.miss || 0) + (sc.flat || 0);
  const withItems = (pn.notes || []).filter(n => n.items.length).length;
  document.getElementById("pn-strip").innerHTML =
    `<span><b>${withItems}</b> changes name auction house items</span>` +
    `<span title="Each guess is checked against the market value 3 days after the note vs 3 days before, with the whole market's move over the same days taken out. Flat: moved less than ${Math.round((pn.minMove ?? 0.05) * 100)}% against the market">Guesses so far: <span class="pn-score hit">right</span> ${sc.hit || 0} · <span class="pn-score miss">wrong</span> ${sc.miss || 0} · <span class="pn-score flat">flat</span> ${sc.flat || 0}${(sc.hit || 0) + (sc.miss || 0) ? ` <span class="dim">(${Math.round(100 * (sc.hit || 0) / ((sc.hit || 0) + (sc.miss || 0)))}% of calls that moved)</span>` : ""}</span>` +
    (pn.scoreSure ? `<span class="dim" title="Supply and recipe guesses (solid arrows), which have an economic reason to move the price">solid arrows only: ${pn.scoreSure.hit} right · ${pn.scoreSure.miss} wrong · ${pn.scoreSure.flat} flat</span>` : "") +
    `<span class="dim">LATEST: ${pn.notes?.[0] ? esc(pnDate(pn.notes[0].d)) : "–"}</span>`;
  document.getElementById("pn-asof").textContent = pn.updatedAt ? `checked ${new Date(pn.updatedAt * 1000).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}` : "";
  tb.innerHTML = notes.slice(0, 400).map(n => `<tr class="pn-row">
      <td class="nowrap">${esc(pnDate(n.d))}</td>
      <td class="hide-sm dim">${esc(n.cat)}${n.sub ? ` · ${esc(n.sub)}` : ""}</td>
      <td>${esc(n.text)}</td>
      <td>${n.items.map(h => pnItemLine(h, n.d)).join("") || `<span class="dim">–</span>`}</td>
    </tr>`).join("") || `<tr><td colspan="4" class="note">Nothing matches.</td></tr>`;
  document.getElementById("pn-sources").innerHTML = "Source: " + (pn.sources || []).map(s =>
    `<a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.title || s.url)}</a>`).join(" · ");
}
document.getElementById("pn-items")?.addEventListener("change", renderPatch);
document.getElementById("pn-q")?.addEventListener("input", renderPatch);
// The item window's "Blizzard changes" panel; empty when no note names the item.
function renderPatchPanel(id) {
  const el = document.getElementById("pn-detail");
  if (!el) return;
  const list = pnFor(id);
  el.hidden = !list.length;
  el.innerHTML = list.length ? `<h3 class="panel-head">Blizzard changes to this item <span>hotfixes and patch notes · ◆ on the chart</span></h3>
    <ul class="pn-list">${list.map(({ n, h }) => `<li><span class="nowrap"><b>${esc(pnDate(n.d))}</b></span> ${esc(n.text)}
      <div class="pn-meta">${pnCall(h)} <span class="dim">${esc(h.why)}</span> · 3 days after, against the market: ${pnMove(h, n.d)}</div></li>`).join("")}</ul>
    <p class="note">Guesses come from simple rules (more supply, less demand and so on) and are often wrong; the score in News › Patch notes shows how often. Not financial advice.</p>` : "";
}

// ---------- market bulletin (F1) ----------
// bulletin.json (collector/bulletin.py): {rolling, editions: [newest first], schedule}. Each edition has
// start/end (UTC hour numbers), headline, summary sentences with [[id|name]] item tokens, houses
// [{id, name, mkt, low, n, listed: [start, end, yesterday], units: [start, end], traded: [gold, hours,
// gold yesterday, hours, gold 24h before, hours]}], sectors {up, down}, movers {house: {up, down:
// [[id, before, now, chg, sold/day]]}}, swings [[id, house, before, now, chg]], supply [[id, house,
// units before, now, gold]], dips {new, open: [[id, house, cheapest, usual, off, units, sold/day]]}, hotfix.
const nwItem = id => {
  const info = state.items?.[id];
  return `<a href="#" data-open="${id}" class="q-${esc(info?.[1] || "COMMON")}">${esc(info?.[0] || `Item ${id}`)}</a>`;
};
const nwPct = (x, d = 1) => x == null ? "–" : `<span class="chg ${x > 0.0005 ? "up" : x < -0.0005 ? "down" : ""}">${x > 0 ? "+" : x < 0 ? "−" : ""}${Math.abs(x * 100).toFixed(Math.abs(x) >= 0.1 ? 0 : d)}%</span>`;
const nwHouse = id => state.allHouses?.find(h => h.id === +id);
const nwHouseName = id => { const h = nwHouse(id); return h ? `${swatch(h)}${esc(h.name)}` : esc(id); };
// News always covers every house, whatever the Houses picker shows on the other tabs.
const nwShown = () => true;
const nwText = s => esc(s).replace(/\[\[(\d+)\|([^\]]*)\]\]/g, (m, id) => nwItem(id));
function nwGold(c) {
  if (c == null) return "–";
  const g = c / 10000;
  return Math.abs(g) >= 10000 ? `${(g / 1000).toFixed(0)}k<span class="gold">g</span>` : Math.abs(g) >= 100 ? gold(c) : money(c);
}
// One hotfix item in an edition: the guess, its move in this window (and where), and the 3-day score
// or when it will be scored. Older editions carry only [id, guess, change].
function nwHotItem(i, d) {
  const [id, dir, chg, hid, sold, move, score] = i;
  const guess = `<span class="dim">guess</span> ${dir > 0 ? "▲ up" : dir < 0 ? "▼ down" : "– none"}`;
  const where = hid != null && nwHouse(hid) ? ` in ${esc(nwHouse(hid).name)}` : "";
  const thin = sold != null && sold < 5 ? ` <span class="dim" title="Few sales, so one listing can move this">(${sold < 1 ? "under 1" : Math.round(sold)} sold a day)</span>` : "";
  const win = chg == null ? `<span class="dim">not listed at both ends of this window</span>`
    : `<span class="dim">this window${where}</span> ${nwPct(chg)}${thin}`;
  const due = new Date(Date.parse(d + "T12:00:00Z") + 4 * 86400000);
  const sc = move != null ? ` · <span class="dim">3-day check</span> ${nwPct(move)} <span class="pn-score ${esc(score || "")}">${{ hit: "right", miss: "wrong", flat: "flat" }[score] || "–"}</span>`
    : i.length > 3 ? ` · <span class="dim">scored ${due < new Date() ? "once 3 days of prices are in" : `around ${esc(due.toLocaleDateString(undefined, { month: "short", day: "numeric" }))}`}</span>` : "";
  return `${nwItem(id)} ${guess} · ${win}${sc}`;
}
function nwEditionLabel(e) { return e.id === "rolling" ? "Last 6 hours · updated hourly" : e.title; }
function renderNews() {
  const body = document.getElementById("nw-body"), pick = document.getElementById("nw-pick");
  if (!body || !pick) return;
  const nb = state.news;
  if (!nb || nb.missing || !nb.rolling) {
    body.innerHTML = `<p class="note">${nb?.missing ? "No bulletin yet: the hourly update writes the first one." : "Loading…"}</p>`;
    return;
  }
  const eds = [nb.rolling, ...(nb.editions || [])];
  // Until someone picks an edition, News follows the newest one, so a new edition shows up on its own.
  if (!state.newsPicked || !eds.some(e => e.id === state.newsSel)) state.newsSel = (nb.editions?.[0] || nb.rolling).id;
  const want = eds.map(e => e.id).join();
  if (pick.dataset.ids !== want) {
    pick.innerHTML = eds.map(e => `<option value="${esc(e.id)}">${esc(nwEditionLabel(e))}</option>`).join("");
    pick.dataset.ids = want;
  }
  pick.value = state.newsSel;
  const ed = eds.find(e => e.id === state.newsSel);
  renderSplash(ed);
  document.getElementById("nw-asof").textContent = `written ${new Date(ed.at * 1000).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}`;
  const next = nwNext(nb);
  document.getElementById("nw-sched").textContent = next ? `Next edition: ${next}` : "";
  const local = h => new Date(h * 3600 * 1000).toLocaleString(undefined, { weekday: "short", hour: "numeric" });
  const houses = (ed.houses || []).filter(h => nwShown(h.id));
  const card = h => {
    const [l0, l1, ly] = h.listed, [u0, u1] = h.units, [g, n, gy, ny, gp, np] = h.traded;
    const vs = n && ny >= Math.max(1, Math.floor(n / 2)) && gy ? `${nwPct(g / n / (gy / ny) - 1)} <span class="dim">vs same hours yesterday</span>`
      : n && np && gp ? `${nwPct(g / n / (gp / np) - 1)} <span class="dim">hourly pace vs the ${np} h before</span>` : "";
    return `<div class="nw-card"><div class="nw-card-h">${nwHouseName(h.id)}</div>
      <div><span class="dim">Market value</span> ${nwPct(h.mkt)}</div>
      <div><span class="dim">Lowest buyout</span> ${nwPct(h.low)}</div>
      <div><span class="dim">Gold listed</span> ${nwGold(l1)} ${l0 ? nwPct(l1 / l0 - 1) : ""}${ly ? ` <span class="dim">· ${nwPct(l1 / ly - 1)} vs yesterday</span>` : ""}</div>
      <div><span class="dim">Units listed</span> ${u1.toLocaleString()} ${u0 ? nwPct(u1 / u0 - 1) : ""}</div>
      <div><span class="dim">Gold traded</span> ${n ? nwGold(g) : "–"} ${vs}</div>
      <div class="dim nw-small">${h.n} liquid items in the index</div></div>`;
  };
  const table = (title, head, rows, empty) => `<div class="nw-block"><h3 class="nw-h">${title}</h3>${rows.length
    ? `<div class="scroll"><table class="grid"><thead><tr>${head}</tr></thead><tbody>${rows.join("")}</tbody></table></div>`
    : `<p class="note">${empty}</p>`}</div>`;
  const moverRows = (list, hid) => list.map(r => `<tr><td>${nwItem(r[0])}</td><td class="num">${money(r[1])} → ${money(r[2])}</td><td class="num">${nwPct(r[3])}</td><td class="num hide-sm">${Math.round(r[4]).toLocaleString()}</td></tr>`);
  const moverHead = `<th>Item</th><th class="num">Market value</th><th class="num">Change</th><th class="num hide-sm" title="Units sold a day, last 7 days">Sold / day</th>`;
  const movers = (ed.houses || []).map(h => [h.id, ed.movers?.[h.id]]).filter(([hid, m]) => m && nwShown(hid)).map(([hid, m]) =>
    `<div class="nw-pair">${table(`${nwHouseName(hid)} · risers`, moverHead, moverRows(m.up, hid), "No item rose.")}${table(`${nwHouseName(hid)} · fallers`, moverHead, moverRows(m.down, hid), "No item fell.")}</div>`).join("");
  const swings = (ed.swings || []).filter(r => nwShown(r[1])).map(r => `<tr><td>${nwItem(r[0])}</td><td>${nwHouseName(r[1])}</td><td class="num">${money(r[2])} → ${money(r[3])}</td><td class="num">${nwPct(r[4])}</td></tr>`);
  const supply = (ed.supply || []).filter(r => nwShown(r[1])).map(r => `<tr><td>${nwItem(r[0])}</td><td>${nwHouseName(r[1])}</td><td class="num">${r[2].toLocaleString()} → ${r[3].toLocaleString()}</td><td class="num">${nwPct(r[3] / Math.max(r[2], 1) - 1)}</td><td class="num">${r[4] < 0 ? "−" : "+"}${nwGold(Math.abs(r[4]))}</td></tr>`);
  const dipRow = r => `<tr><td>${nwItem(r[0])}</td><td>${nwHouseName(r[1])}</td><td class="num">${money(r[2])}</td><td class="num">${money(r[3])}</td><td class="num">${nwPct(r[4])}</td><td class="num hide-sm">${r[5].toLocaleString()}</td><td class="num hide-sm">${Math.round(r[6]).toLocaleString()}</td></tr>`;
  const dipHead = `<th>Item</th><th>House</th><th class="num">Cheapest</th><th class="num" title="Median daily low, last 7 days">Usual</th><th class="num">Off</th><th class="num hide-sm" title="Units listed under the dip line">Units</th><th class="num hide-sm">Sold / day</th>`;
  const d = ed.dips || {};
  // Pricing engine outlook (bulletin.py outlook): biggest expected 3-day moves among items selling 20+ a day.
  const olRows = list => (list || []).map(r => `<tr><td>${nwItem(r[0])}</td><td class="num">${money(r[2])} → ${money(r[3])}</td><td class="num">${nwPct(r[1])}</td><td class="num hide-sm">${Math.round(r[4]).toLocaleString()}</td></tr>`);
  const olHead = `<th>Item</th><th class="num" title="Engine fair price now (next day) → expected in 3 days">Fair → 3 days</th><th class="num">Expected</th><th class="num hide-sm" title="Units sold a day, last 7 days">Sold / day</th>`;
  const outlook = Object.entries(ed.outlook || {}).filter(([hid]) => nwShown(+hid)).map(([hid, o]) =>
    `<div class="nw-pair">${table(`<span title="${esc(ENGINE_TIP)}">${nwHouseName(+hid)} · engine sees rising</span>`, olHead, olRows(o.up), "No 5%+ rises expected.")}${table(`${nwHouseName(+hid)} · engine sees falling`, olHead, olRows(o.down), "No 5%+ falls expected.")}</div>`).join("");
  const secName = s => esc(s.sub && s.sub !== s.cls ? `${s.sub} (${s.cls})` : s.sub || s.cls);
  const secList = (list, empty) => list?.length ? `<ul class="nw-list">${list.map(s => `<li>${secName(s)} ${nwPct(s.chg)} <span class="dim">${s.n} items</span></li>`).join("")}</ul>` : `<p class="note">${empty}</p>`;
  const hot = (ed.hotfix || []).map(n => `<li><b>${esc(pnDate(n.d))}</b> ${esc(n.text)}<div class="pn-meta">${n.items.map(i => nwHotItem(i, n.d)).join(" · ")}</div></li>`).join("");
  body.innerHTML = `<div class="nw-head">
      <div class="nw-when dim">${esc(nwEditionLabel(ed))} · ${esc(local(ed.start))} to ${esc(local(ed.end))} your time</div>
      <div class="nw-headline">${nwText(ed.headline)}</div>
      <ul class="nw-summary">${(ed.summary || []).map(s => `<li>${nwText(s)}</li>`).join("")}</ul>
    </div>
    <div class="nw-cards">${houses.map(card).join("")}</div>
    <div class="nw-pair"><div class="nw-block"><h3 class="nw-h">Sectors up</h3>${secList(ed.sectors?.up, "No sector rose 0.5% or more.")}</div>
      <div class="nw-block"><h3 class="nw-h">Sectors down</h3>${secList(ed.sectors?.down, "No sector fell 0.5% or more.")}</div></div>
    ${movers}
    <div class="nw-pair">${table("Lowest-buyout swings", `<th>Item</th><th>House</th><th class="num">Lowest buyout</th><th class="num">Change</th>`, swings, "No swings of 15% or more.")}
      ${table("Supply shifts", `<th>Item</th><th>House</th><th class="num">Units listed</th><th class="num">Change</th><th class="num" title="Change in units × market value">Gold</th>`, supply, "No big changes in listings.")}</div>
    <div class="nw-pair">${table(`New dips <span class="dim">${d.n_new || 0}</span>`, dipHead, (d.new || []).filter(r => nwShown(r[1])).map(dipRow), "No new dips in this window.")}
      ${table(`Dips still open <span class="dim">${d.n_open || 0}</span>`, dipHead, (d.open || []).filter(r => nwShown(r[1])).map(dipRow), "No older dips open.")}</div>
    ${outlook}
    ${hot ? `<div class="nw-block"><h3 class="nw-h">Hotfix watch</h3><ul class="pn-list">${hot}</ul></div>` : ""}`;
}
// The next scheduled edition, in the reader's own time zone.
function nwNext(nb) {
  const hour = nb.hour, sched = nb.schedule || [];
  if (hour == null || !sched.length) return "";
  for (let h = hour + 1; h <= hour + 25; h++) {
    const t = new Date(h * 3600 * 1000);
    const ct = +new Intl.DateTimeFormat("en-US", { timeZone: "America/Chicago", hour: "numeric", hourCycle: "h23" }).format(t);
    const s = sched.find(x => x.hour === ct);
    if (s) return `${s.name}, ${t.toLocaleString(undefined, { weekday: "short", hour: "numeric", minute: "2-digit" }).replace(":00", "")} (after the scan that hour)`;
  }
  return "";
}
document.getElementById("nw-pick")?.addEventListener("change", e => {
  state.newsSel = e.target.value;
  state.newsPicked = e.target.value !== (state.news?.editions?.[0] || state.news?.rolling)?.id;   // back on the newest: follow again
  renderNews();
});

// ---------- briefing splash (top of the page) ----------
// The F1 News tab's front page (the landing view) for the edition picked, in four
// sections: Top (the lead story with its price chart, the latest stories, and a column per house)
// and one per house (that house's lead story, its other stories, and its numbers). Charts: each
// story's item over 48 hours (market value solid, lowest buyout dashed) and a market index per house
// (bulletin.json "index": gold-weighted market value of liquid items over the last 24 hours).
const SPLASH_KINDS = { outlook: "Outlook", rise: "Movers", fall: "Movers", supply: "Supply", expire: "Expiries", dips: "Bargains", sector: "Sectors", hotfix: "Hotfixes", gap: "Cross-house" };
// A line chart of [[x, y], ...] series as SVG. series: [{pts, cls, area}]; w/h in px.
function splashChart(series, w, h, { pad = 2, axis = false, mark = null, bars = null } = {}) {
  const all = series.flatMap(s => s.pts).filter(p => p[1] != null);
  if (all.length < 2) return `<svg class="sp-chart empty" viewBox="0 0 ${w} ${h}" width="100%" height="${h}"></svg>`;
  const xs = all.map(p => p[0]), ys = all.map(p => p[1]);
  const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys);
  const base = h - pad - (axis ? 12 : 0);
  const X = x => pad + (x1 === x0 ? 0 : (x - x0) / (x1 - x0)) * (w - 2 * pad);
  const Y = y => base - (y1 === y0 ? 0.5 : (y - y0) / (y1 - y0)) * (base - pad);
  // Units listed as bars along the bottom third (supply stories), on their own scale.
  const bmax = bars?.length ? Math.max(1, ...bars.map(b => b[1] || 0)) : 0;
  const bw = bars?.length ? Math.max(1, (w - 2 * pad) / bars.length * 0.7) : 0;
  const barSvg = bmax ? bars.map(b => { const bh = (b[1] || 0) / bmax * (base - pad) * 0.4; return `<rect class="sp-ubar" x="${(X(b[0]) - bw / 2).toFixed(1)}" y="${(base - bh).toFixed(1)}" width="${bw.toFixed(1)}" height="${bh.toFixed(1)}"/>`; }).join("") : "";
  const body = barSvg + series.map(s => {
    const pts = s.pts.filter(p => p[1] != null);
    if (pts.length < 2) return "";
    const d = pts.map((p, i) => `${i ? "L" : "M"}${X(p[0]).toFixed(1)},${Y(p[1]).toFixed(1)}`).join("");
    const area = s.area ? `<path class="sp-area ${s.cls}" d="${d}L${X(pts.at(-1)[0]).toFixed(1)},${base}L${X(pts[0][0]).toFixed(1)},${base}Z"/>` : "";
    return `${area}<path class="sp-line ${s.cls}" d="${d}"/>`;
  }).join("");
  const mk = mark != null && mark >= x0 && mark <= x1 ? `<line class="sp-mark" x1="${X(mark).toFixed(1)}" x2="${X(mark).toFixed(1)}" y1="${pad}" y2="${base}"/>${axis ? `<text class="sp-ax sp-mark-t" x="${(X(mark) + 4).toFixed(1)}" y="${pad + 9}">◆ note</text>` : ""}` : "";
  const ax = axis ? `<text class="sp-ax" x="${pad}" y="${h - 1}">${esc(new Date(x0 * 3600000).toLocaleString(undefined, { weekday: "short", hour: "numeric" }))}</text><text class="sp-ax" x="${w - pad}" y="${h - 1}" text-anchor="end">now</text>` : "";
  return `<svg class="sp-chart" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" role="img" aria-label="Price chart">${body}${mk}${ax}</svg>`;
}
// Direction of a series of [x, y] points, first to last: "up", "down" or "flat" (within ±0.5%).
const SP_FLAT = 0.005;
function spDir(pts) {
  const v = (pts || []).filter(p => p[1] != null && p[1] > 0);
  if (v.length < 2) return "flat";
  const c = v.at(-1)[1] / v[0][1] - 1;
  return c > SP_FLAT ? "up" : c < -SP_FLAT ? "down" : "flat";
}
// Sparklines: market value coloured by direction (green up, red down, gold flat), lowest buyout dashed.
const splashStoryChart = (st, w, h, opts) => {
  const mkt = (st[4] || []).map(p => [p[0], p[2]]);
  const bars = st[0] === "supply" || st[0] === "expire" ? (st[4] || []).filter(p => p[3] != null).map(p => [p[0], p[3]]) : null;
  return splashChart([{ pts: (st[4] || []).map(p => [p[0], p[1]]), cls: "low" }, { pts: mkt, cls: `mkt ${spDir(mkt)}`, area: !bars }], w, h, { ...opts, bars });
};
const splashHouseChart = (nb, hid, w, h, opts) => {
  const hh = nwHouse(hid);
  return splashChart([{ pts: nb.index?.[hid] || [], cls: `house h-${(hh?.name || "").toLowerCase()}`, area: true }], w, h, opts);
};
function splashIcon(id, cls = "sp-icon") {
  const src = id != null && state.items?.[id]?.[4];
  return src ? `<img class="${cls}" src="${esc(src)}" alt="" loading="lazy" onerror="this.removeAttribute('src');this.classList.add('sp-noicon')">` : `<span class="${cls} sp-noicon"></span>`;
}
const splashKicker = (st, house = true) => `<span class="sp-kicker">${esc(SPLASH_KINDS[st[0]] || "Markets")}${house && st[3] != null && nwHouse(st[3]) ? ` · ${esc(nwHouse(st[3]).name)}` : ""}</span>`;
const splashHead = (st, tag = "h3") => st[2] != null
  ? `<${tag} class="sp-hl"><a href="#" data-open="${st[2]}">${esc(st[1])}</a></${tag}>`
  : `<${tag} class="sp-hl"><a href="#" data-goto="news">${esc(st[1])}</a></${tag}>`;
const splashIdx = (nb, hid) => nb.index?.[hid]?.at(-1)?.[1];
// Index tickers: every house on Top and in Blackwater (the house the other two trade through), only
// the house itself in the Horde and Alliance sections.
// Each: house, index level (100 = 24 hours ago), its 24-hour change, and the hourly line.
const IDX_HELP = "Market index: the market value of each house's busiest items (20+ sold a day, half or more of listings bought), weighted by gold traded, with 100 = 24 hours ago. The line is the last 24 hours, hourly.";
const idxTitle = (name, last) => last == null ? `${name} market index: not enough history yet.`
  : `${name} market index ${(100 * last).toFixed(2)}: its busiest items' market value is ${Math.abs(100 * (last - 1)).toFixed(2)}% ${last >= 1 ? "above" : "below"} 24 hours ago (100 = 24 hours ago). Line: the last 24 hours, hourly. Click for ${name} news.`;
function splashTickers(nb, ed, only = null) {
  return `<span class="sp-tick-lbl" title="${esc(IDX_HELP)}">Market index <span class="dim">24h · 100 = a day ago</span></span>` +
    (ed.houses || []).filter(h => nwShown(h.id) && (only == null || h.id === only)).map(h => {
    const last = splashIdx(nb, h.id);
    return `<a href="#" class="sp-tick" data-sp-sec="${h.id}" title="${esc(idxTitle(h.name, last))}"><span class="sp-tick-n">${nwHouseName(h.id)}</span>
      <span class="sp-tick-v">${last != null ? (100 * last).toFixed(2) : "–"}</span> ${nwPct(last != null ? last - 1 : null, 2)}
      <span class="sp-tick-s">${splashChart([{ pts: nb.index?.[h.id] || [], cls: `mkt ${spDir(nb.index?.[h.id])}` }], 70, 18)}</span></a>`;
  }).join("");
}
const splashRail = (list, house = true) => list.map(st => `<div class="sp-story">${splashIcon(st[2])}<div>${splashKicker(st, house)}${splashHead(st)}</div><div class="sp-mini">${splashStoryChart(st, 70, 28)}</div></div>`).join("");
// Phones: the stories beside the lead become a row of swipeable cards (the rail is hidden there).
const splashCards = list => list.length ? `<div class="sp-carousel" role="list">${list.map(st => `<a href="#" role="listitem" class="sp-card" ${st[2] != null ? `data-open="${st[2]}"` : `data-goto="report"`}>
    ${splashKicker(st)}<span class="sp-card-hl">${esc(st[1])}</span>${splashIcon(st[2], "sp-card-icon")}</a>`).join("")}</div>` : "";
// Top stories for the houses shown: the edition's ranked stories, and when the house filter leaves
// fewer than SPLASH_TOP (say, an edition led by another house's moves), the shown houses' own
// stories, strongest first, taking turns between houses, one story per item.
const SPLASH_TOP = 6;
function splashTop(ed) {
  const out = (ed.stories || []).filter(st => st[3] == null || nwShown(st[3]));
  const seen = new Set(out.map(st => st[2]).filter(i => i != null));
  const lists = (ed.houses || []).filter(h => nwShown(h.id)).map(h => [...(ed.house_stories?.[h.id] || [])]);
  while (out.length < SPLASH_TOP && lists.some(l => l.length)) {
    for (const l of lists) {
      const st = l.shift();
      if (!st || out.length >= SPLASH_TOP || (st[2] != null && seen.has(st[2]))) continue;
      seen.add(st[2]);
      out.push(st);
    }
  }
  return out;
}
const splashAgoText = ed => `${timeAgo(ed.at)} · ${ed.id === "rolling" ? "last 6 hours" : `${ed.name} edition`}`;
const splashAgo = ed => ed?.at ? `<span class="sp-ago" data-ed="${esc(ed.id)}">${esc(splashAgoText(ed))}</span>` : "";
function splashLead(st, ed, nb, fallback, house = true) {
  const chart = st?.[4]?.length > 1
    ? `${liveChart({ kind: "item", id: st[2], house: st[3], pts: st[4], range: ed?.id === "rolling" ? "6h" : "24h", bars: st[0] === "supply" || st[0] === "expire" })}<figcaption>${esc(state.items[st[2]]?.[0] || "")}, ${esc(nwHouse(st[3])?.name || "")}: market value (solid) and lowest buyout (dashed)${st[0] === "supply" || st[0] === "expire" ? ", units listed (bars)" : ""}. Hover for prices, drag to zoom, double-click to reset.</figcaption>`
    : fallback;
  return `<div class="sp-lead-txt">${splashAgo(ed)}${st ? splashKicker(st, house) + splashHead(st, "h2") : `<h2 class="sp-hl">${esc(ed.headline)}</h2>`}</div>
    <figure class="sp-fig">${chart}</figure>`;
}
// ---------- live charts on the News front page ----------
// A lead story's chart, drawn at the box's real width (no stretching), redrawn on resize and with
// every data refresh. Item charts: 6H / 24H / 48H from the bulletin (story charts open on 6H for the
// hourly "last 6 hours" page, 24H for the named editions), 7D / 14D from the item's hourly history
// (loaded on first use). Index charts: each house's 24-hour liquid-items index. Hover or touch for a
// crosshair and readout, drag across to zoom in, double-click (or the Reset button) to zoom out.
// The line is green when the range shown went up, red when down, gold when flat (±0.5%).
const LIVE_RANGES = [["6h", 6], ["24h", 24], ["48h", 48], ["7d", 168], ["14d", 336]];
function liveChart(spec) {
  (state.liveCharts ||= []).push({ range: "48h", ...spec });
  return `<div class="live-chart" data-live="${state.liveCharts.length - 1}"></div>`;
}
let liveRO = null;
function drawLiveCharts() {
  liveRO ||= new ResizeObserver(entries => entries.forEach(en => {
    const el = en.target, w = Math.round(en.contentRect.width);
    if (w && +el.dataset.w !== w) drawLive(el);
  }));
  document.querySelectorAll(".live-chart[data-live]").forEach(el => { liveRO.observe(el); drawLive(el); });
}
// Series for a chart spec: [{name, color, pts: [[hour, mkt, low]]}] over its range.
async function liveSeries(spec) {
  if (spec.kind === "index") {
    return spec.houses.map(hid => ({ hid, name: nwHouse(hid)?.name || hid, color: HOUSE_STYLE[nwHouse(hid)?.name]?.color,
      pts: (state.news?.index?.[hid] || []).map(p => [p[0], 100 * p[1], null]) }));
  }
  let pts = (spec.pts || []).map(p => [p[0], p[2], p[1], p[3]]);
  const hours = LIVE_RANGES.find(r => r[0] === spec.range)?.[1];
  if (!spec.daily && hours > 48) {
    const e = (await priceHistory(spec.id))?.[spec.house];
    if (e?.h?.length) pts = e.h.map(p => [p[0], p[2], p[1], p[3]]);
  }
  if (!spec.daily && hours) { const end = Math.max(...pts.map(p => p[0])); pts = pts.filter(p => p[0] > end - hours); }
  return [{ hid: spec.house, name: nwHouse(spec.house)?.name || "", pts }];
}
async function drawLive(el) {
  const spec = state.liveCharts?.[+el.dataset.live];
  if (!spec) return;
  // Supply stories add a bar chart of units listed under the price lines (its own scale).
  const bars = spec.bars && (spec.pts || []).some(p => p[3] != null);
  const BH = bars ? (el.clientWidth < 500 ? 44 : 56) : 0;
  const W = Math.max(240, Math.round(el.clientWidth)), H = (W < 500 ? 190 : 230) + (bars ? BH + 8 : 0);
  el.dataset.w = W;
  const series = await liveSeries(spec);
  if (!el.isConnected) return;
  let all = series.flatMap(s => s.pts);
  if (all.length < 2) { el.innerHTML = `<p class="note">Not enough price history for a chart yet.</p>`; return; }
  let t0 = Math.min(...all.map(p => p[0])), t1 = Math.max(...all.map(p => p[0]));
  if (spec.zoom) { t0 = Math.max(t0, spec.zoom[0]); t1 = Math.min(t1, spec.zoom[1]); }
  const inR = p => p[0] >= t0 && p[0] <= t1;
  const vis = series.map(s => ({ ...s, pts: s.pts.filter(inR) }));
  all = vis.flatMap(s => s.pts);
  const ys = all.flatMap(p => [p[1], ...(spec.kind === "item" && p[2] ? [p[2]] : [])]).filter(v => v != null && v > 0);
  let y0 = Math.min(...ys), y1 = Math.max(...ys);
  if (y1 - y0 < y1 * 0.002) { y0 *= 0.998; y1 *= 1.002; }
  const pad = (y1 - y0) * 0.08; y0 -= pad; y1 += pad;
  const m = { l: 6, r: spec.kind === "index" ? 46 : 52, t: 8, b: 20 };
  const X = t => m.l + (t1 === t0 ? 0 : (t - t0) / (t1 - t0)) * (W - m.l - m.r);
  const PB = H - m.b - (bars ? BH + 8 : 0);   // bottom of the price lines
  const Y = v => PB - (v - y0) / (y1 - y0) * (PB - m.t);
  const fmtV = v => spec.kind === "index" ? v.toFixed(2) : v >= 1e6 ? `${(v / 1e4).toFixed(0)}g` : v >= 1e4 ? `${(v / 1e4).toFixed(v >= 1e5 ? 1 : 2)}g` : v >= 100 ? `${(v / 100).toFixed(1)}s` : `${Math.round(v)}c`;
  const main = vis[0].pts.map(p => [p[0], p[1]]);
  const dir = spDir(main);
  const path = (pts, k) => pts.filter(p => p[k] != null && p[k] > 0).map((p, i) => `${i ? "L" : "M"}${X(p[0]).toFixed(1)},${Y(p[k]).toFixed(1)}`).join("");
  const ticks = [0, 1, 2, 3].map(i => y0 + (y1 - y0) * (i + 0.5) / 4);
  const span = t1 - t0, fmtT = t => new Date(t * 3600000).toLocaleString(undefined, span > 72 ? { month: "short", day: "numeric" } : { weekday: "short", hour: "numeric" });
  let svg = `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" class="lc-svg">`;
  svg += ticks.map(v => `<line class="lc-grid" x1="${m.l}" x2="${W - m.r}" y1="${Y(v).toFixed(1)}" y2="${Y(v).toFixed(1)}"/><text class="lc-ax" x="${W - m.r + 6}" y="${(Y(v) + 3).toFixed(1)}">${esc(fmtV(v))}</text>`).join("");
  svg += [t0, (t0 + t1) / 2, t1].map((t, i) => `<text class="lc-ax" x="${X(t).toFixed(1)}" y="${H - 5}" text-anchor="${["start", "middle", "end"][i]}">${esc(fmtT(t))}</text>`).join("");
  if (spec.mark != null && spec.mark >= t0 && spec.mark <= t1) svg += `<line class="sp-mark" x1="${X(spec.mark)}" x2="${X(spec.mark)}" y1="${m.t}" y2="${H - m.b}"/><text class="lc-ax sp-mark-t" x="${X(spec.mark) + 4}" y="${m.t + 10}">◆ note</text>`;
  if (bars) {
    const up = vis[0].pts.filter(p => p[3] != null), umax = Math.max(1, ...up.map(p => p[3]));
    const bw = Math.max(1, (W - m.l - m.r) / Math.max(up.length, 1) * 0.7), yb = H - m.b;
    svg += `<line class="lc-grid" x1="${m.l}" x2="${W - m.r}" y1="${yb - BH}" y2="${yb - BH}"/>`;
    svg += up.map(p => { const h = p[3] / umax * BH; return `<rect class="lc-bar" x="${(X(p[0]) - bw / 2).toFixed(1)}" y="${(yb - h).toFixed(1)}" width="${bw.toFixed(1)}" height="${h.toFixed(1)}"/>`; }).join("");
    svg += `<text class="lc-ax" x="${W - m.r + 6}" y="${yb - BH + 9}">${esc(umax >= 1e4 ? `${(umax / 1e3).toFixed(0)}k` : umax.toLocaleString())}</text><text class="lc-ax" x="${W - m.r + 6}" y="${yb - BH + 21}">listed</text>`;
  }
  if (spec.kind === "item") {
    const d = path(vis[0].pts, 1), lo = path(vis[0].pts, 2);
    const ok = vis[0].pts.filter(p => p[1] > 0);
    svg += `<path class="lc-area ${dir}" d="${d}L${X(ok.at(-1)[0]).toFixed(1)},${PB}L${X(ok[0][0]).toFixed(1)},${PB}Z"/>`;
    svg += `<path class="lc-low" d="${lo}"/><path class="lc-line ${dir}" d="${d}"/>`;
  } else {
    svg += `<line class="lc-base" x1="${m.l}" x2="${W - m.r}" y1="${Y(100)}" y2="${Y(100)}"/>`;
    svg += vis.map(s => `<path class="lc-line" style="stroke:${s.color}" ${s.name === "Blackwater" ? `stroke-dasharray="6 3"` : ""} d="${path(s.pts, 1)}"/>`).join("");
  }
  svg += `<line class="lc-xh" x1="0" x2="0" y1="${m.t}" y2="${H - m.b}" opacity="0"/><g class="lc-dots"></g><rect class="lc-sel" x="0" y="${m.t}" width="0" height="${H - m.t - m.b}" opacity="0"/>`;
  svg += `<rect class="lc-hit" x="${m.l}" y="${m.t}" width="${W - m.l - m.r}" height="${H - m.t - m.b}" fill="transparent"/></svg>`;
  // Header: ranges, then the last value and its change over what's shown (or each house for indices).
  const last = main.filter(p => p[1] > 0).at(-1), first = main.find(p => p[1] > 0);
  const chg = last && first ? last[1] / first[1] - 1 : null;
  const head = spec.kind === "item"
    ? `<span class="lc-val">${money(last?.[1])}</span> ${nwPct(chg, 1)} <span class="dim">${spec.zoom ? "zoomed" : spec.daily ? "daily" : spec.range}</span>`
    : vis.map(s => { const a = s.pts[0]?.[1], b = s.pts.at(-1)?.[1]; return `<span class="lc-hv"><i style="background:${s.color}"></i>${esc(s.name)} <b>${b?.toFixed(2) ?? "–"}</b> ${a && b ? nwPct(b / a - 1, 2) : ""}</span>`; }).join("");
  const btns = spec.kind === "item" && !spec.daily ? LIVE_RANGES.map(([k]) => `<button type="button" data-lc-range="${k}" aria-pressed="${!spec.zoom && spec.range === k}">${k.toUpperCase()}</button>`).join("") : "";
  el.innerHTML = `<div class="lc-head"><div class="lc-read">${head}</div><div class="lc-btns">${btns}${spec.zoom ? `<button type="button" data-lc-reset>Reset</button>` : ""}</div></div>
    <div class="lc-box">${svg}<div class="tip lc-tip" hidden></div></div>`;
  const svgEl = el.querySelector("svg"), tip = el.querySelector(".lc-tip"), xh = el.querySelector(".lc-xh"),
    dots = el.querySelector(".lc-dots"), sel = el.querySelector(".lc-sel"), hit = el.querySelector(".lc-hit");
  const times = [...new Set(all.map(p => p[0]))].sort((a, b) => a - b);
  const tAtX = px => { const t = t0 + (px - m.l) / (W - m.l - m.r) * (t1 - t0); return times.reduce((a, b) => Math.abs(b - t) < Math.abs(a - t) ? b : a); };
  const pxOf = ev => { const box = svgEl.getBoundingClientRect(), c = ev.touches?.[0] || ev; return (c.clientX - box.left) * W / box.width; };
  let dragFrom = null;
  const show = px => {
    const t = tAtX(px);
    xh.setAttribute("x1", X(t)); xh.setAttribute("x2", X(t)); xh.setAttribute("opacity", 0.6);
    let rows = "", dd = "";
    for (const s of vis) {
      const p = s.pts.find(q => q[0] === t);
      if (!p) continue;
      dd += `<circle cx="${X(t)}" cy="${Y(p[1])}" r="4" class="lc-dot" ${s.color ? `style="fill:${s.color}"` : ""}/>`;
      rows += spec.kind === "item"
        ? `<div class="row"><span>${moneyText(p[1])}</span>${p[2] ? `<span class="dim">low ${moneyText(p[2])}</span>` : ""}</div>${bars && p[3] != null ? `<div class="row"><span class="dim">${p[3].toLocaleString()} listed</span></div>` : ""}`
        : `<div class="row"><i style="background:${s.color}"></i><span>${esc(s.name)} ${p[1].toFixed(2)}</span></div>`;
    }
    dots.innerHTML = dd;
    tip.innerHTML = `<div class="tip-when">${esc(new Date(t * 3600000).toLocaleString(undefined, { weekday: "short", month: "short", day: "numeric", hour: spec.daily ? undefined : "numeric" }))}</div>${rows}`;
    tip.hidden = false;
    const k = svgEl.getBoundingClientRect().width / W, cx = X(t) * k, tw = tip.offsetWidth;
    tip.style.left = `${Math.max(2, Math.min(cx > W * k / 2 ? cx - tw - 10 : cx + 10, W * k - tw - 2))}px`;
    tip.style.top = `${m.t}px`;
    if (dragFrom != null) {
      const a = Math.min(dragFrom, px), b = Math.max(dragFrom, px);
      sel.setAttribute("x", Math.max(m.l, a)); sel.setAttribute("width", Math.max(0, Math.min(W - m.r, b) - Math.max(m.l, a))); sel.setAttribute("opacity", 1);
    }
  };
  const hide = () => { tip.hidden = true; xh.setAttribute("opacity", 0); dots.innerHTML = ""; };
  hit.addEventListener("mousemove", ev => show(pxOf(ev)));
  hit.addEventListener("mouseleave", () => { hide(); dragFrom = null; sel.setAttribute("opacity", 0); });
  hit.addEventListener("touchstart", ev => show(pxOf(ev)), { passive: true });
  hit.addEventListener("touchmove", ev => show(pxOf(ev)), { passive: true });
  hit.addEventListener("touchend", () => setTimeout(hide, 1500));
  hit.addEventListener("mousedown", ev => { ev.preventDefault(); dragFrom = pxOf(ev); });
  hit.addEventListener("mouseup", ev => {
    if (dragFrom == null) return;
    const a = tAtX(Math.min(dragFrom, pxOf(ev))), b = tAtX(Math.max(dragFrom, pxOf(ev)));
    dragFrom = null; sel.setAttribute("opacity", 0);
    if (b - a >= 2) { spec.zoom = [a, b]; drawLive(el); }
  });
  hit.addEventListener("dblclick", () => { if (spec.zoom) { spec.zoom = null; drawLive(el); } });
  el.querySelectorAll("[data-lc-range]").forEach(b => b.onclick = () => { spec.range = b.dataset.lcRange; spec.zoom = null; drawLive(el); });
  el.querySelector("[data-lc-reset]")?.addEventListener("click", () => { spec.zoom = null; drawLive(el); });
}

// News › Patch notes: generated articles for the newest Blizzard notes that name items (bulletin.json
// "patch", collector/bulletin.py patch_articles), with each item's daily price around the note (◆).
const pnArtKick = a => `<span class="sp-kicker">${esc(a.cat || "Hotfix")} · ${esc(pnDate(a.d))}</span>`;
const pnArtChart = (a, w, h, axis) => {
  const mkt = (a.chart || []).map(p => [p[0], p[2]]);
  return splashChart([{ pts: (a.chart || []).map(p => [p[0], p[1]]), cls: "low" }, { pts: mkt, cls: `mkt ${spDir(mkt)}`, area: true }], w, h, { axis, mark: a.mark });
};
function splashPatch(nb) {
  const arts = nb.patch || [];
  if (!arts.length) return `<p class="note">No Blizzard notes naming auction house items yet.</p>`;
  const a = arts[0];
  const itemLine = it => `${nwItem(it[0])} ${it[1] > 0 ? "▲" : it[1] < 0 ? "▼" : "–"}${it[2] != null ? ` <span class="dim">3 days</span> ${nwPct(it[2])}` : ""}`;
  const cards = arts.slice(1, 7).map(x => ["hotfix", x.headline, x.id, x.house]);
  return `${splashCards(cards)}<div class="sp-grid">
      <article class="sp-lead">${pnArtKick(a)}<h2 class="sp-hl"><a href="#" data-open="${a.id}">${esc(a.headline)}</a></h2>
        <blockquote class="sp-quote">“${esc(a.text)}”</blockquote>
        <figure class="sp-fig">${liveChart({ kind: "item", id: a.id, house: a.house, pts: a.chart, mark: a.mark, daily: true })}<figcaption>${esc(state.items[a.id]?.[0] || "")}, ${esc(nwHouse(a.house)?.name || "")}: daily market value (solid) and lowest buyout (dashed); ◆ the note</figcaption></figure>
        <p class="sp-body">${a.body.map(esc).join(" ")}</p>
        <p class="sp-items">${a.items.map(itemLine).join(" · ")}${a.src ? ` · <a href="${esc(a.src)}" target="_blank" rel="noopener">Blizzard source ↗</a>` : ""}</p></article>
      <aside class="sp-rail"><h4 class="sp-rail-h">More from the patch notes</h4>${arts.slice(1, 7).map(x => `<div class="sp-story">${splashIcon(x.id)}<div>${pnArtKick(x)}<h3 class="sp-hl"><a href="#" data-open="${x.id}">${esc(x.headline)}</a></h3><div class="sp-sub dim">${x.since != null ? `Since the note ${nwPct(x.since)}` : esc(x.text.slice(0, 70))}</div></div><div class="sp-mini">${pnArtChart(x, 70, 28, false)}</div></div>`).join("")}</aside>
    </div>`;
}
function renderSplash(ed) {
  const el = document.getElementById("splash");
  if (!el) return;
  state.liveCharts = [];
  const nb = state.news;
  if (!nb || nb.missing || !ed || !state.items) { el.hidden = true; return; }
  const houses = (ed.houses || []).filter(h => nwShown(h.id));
  let sec = state.splashSec || "top";
  if (sec !== "top" && sec !== "patch" && !houses.some(h => String(h.id) === sec)) sec = "top";
  el.hidden = false;
  el.className = "splash";
  const stories = splashTop(ed);
  const tools = `<span class="sp-tools"><a href="#" data-goto="report">Full report ↓</a></span>`;
  const when = `${esc(ed.id === "rolling" ? "Last 6 hours" : `${ed.name} edition`)} · ${new Date(ed.end * 3600000).toLocaleString(undefined, { weekday: "long", month: "long", day: "numeric", hour: "numeric", minute: "2-digit" })}`;
  const nav = `<nav class="sp-nav" aria-label="Briefing sections">${[["top", "Top"], ...houses.map(h => [String(h.id), h.name]), ["patch", "Patch notes"]].map(([k, n]) =>
    `<button type="button" data-sp-sec="${k}" aria-pressed="${k === sec}">${k === "top" || k === "patch" ? "" : swatch(nwHouse(k))}${esc(n)}</button>`).join("")}</nav>`;
  const isPatch = sec === "patch";
  document.getElementById("nw-patch").hidden = !isPatch;
  document.querySelectorAll("#nw-report, #nw-body").forEach(x => x.hidden = isPatch);
  if (isPatch) renderPatch();
  let body;
  if (isPatch) body = splashPatch(nb);
  else if (sec === "top") {
    const lead = stories[0];
    const idxFig = `${liveChart({ kind: "index", houses: houses.map(h => h.id) })}<figcaption>Liquid-items index per house, last 24 hours</figcaption>`;
    const col = h => {
      const hs = ed.house_stories?.[h.id] || [], last = splashIdx(nb, h.id);
      return `<section class="sp-col"><button type="button" class="sp-col-h" data-sp-sec="${h.id}">${nwHouseName(h.id)} <span class="sp-col-v" title="${esc(idxTitle(h.name, last))}">${last != null ? (100 * last).toFixed(2) : "–"} ${nwPct(last != null ? last - 1 : null, 2)}</span> <span class="sp-more">›</span></button>
        ${hs.slice(0, 4).map(st => `<div class="sp-col-st">${splashIcon(st[2], "sp-icon sp-icon-sm")}${splashHead(st)}</div>`).join("") || `<p class="dim">Nothing stood out.</p>`}</section>`;
    };
    body = `${splashCards(stories.slice(1, 6))}<div class="sp-grid">
        <article class="sp-lead">${splashLead(lead, ed, nb, idxFig)}<p class="sp-dek">${esc(ed.dek || "")}</p>
          <ul class="sp-bul">${(ed.summary || []).filter(x => x.includes("[[")).slice(0, 4).map(x => `<li>${nwText(x)}</li>`).join("")}</ul></article>
        <aside class="sp-rail"><h4 class="sp-rail-h">Latest</h4>${splashRail(stories.slice(1, 6))}</aside>
      </div>
      <div class="sp-cols">${houses.map(col).join("")}</div>`;
  } else {
    const h = houses.find(x => String(x.id) === sec), hs = ed.house_stories?.[sec] || [];
    const [l0, l1, ly] = h.listed, [u0, u1] = h.units, [g, n] = h.traded, last = splashIdx(nb, h.id);
    const fig = `${liveChart({ kind: "index", houses: [h.id] })}<figcaption>${esc(h.name)} liquid-items index, last 24 hours</figcaption>`;
    body = `${splashCards(hs.slice(1))}<div class="sp-grid">
        <article class="sp-lead">${splashLead(hs[0], ed, nb, fig, false)}
          <dl class="sp-stats">
            <div title="${esc(idxTitle(h.name, last))}"><dt>Market index 24h</dt><dd>${last != null ? (100 * last).toFixed(2) : "–"} ${nwPct(last != null ? last - 1 : null, 2)}</dd></div>
            <div><dt>Market value</dt><dd>${nwPct(h.mkt)}</dd></div>
            <div><dt>Lowest buyout</dt><dd>${nwPct(h.low)}</dd></div>
            <div><dt>Gold listed</dt><dd>${nwGold(l1)} ${l0 ? nwPct(l1 / l0 - 1) : ""}</dd></div>
            <div><dt>Units listed</dt><dd>${u1.toLocaleString()} ${u0 ? nwPct(u1 / u0 - 1) : ""}</dd></div>
            <div><dt>Gold traded</dt><dd>${n ? nwGold(g) : "–"}</dd></div>
            ${Object.entries(ed.cross?.premium || {}).filter(() => h.name === "Blackwater").map(([fid, p]) => `<div title="Blackwater's market value against ${esc(nwHouse(fid)?.name || "")}'s on liquid items listed in both, weighted by gold traded"><dt>vs ${esc(nwHouse(fid)?.name || "")}</dt><dd>${nwPct(p)} <span class="dim">${p >= 0 ? "dearer" : "cheaper"}</span></dd></div>`).join("")}
          </dl></article>
        <aside class="sp-rail"><h4 class="sp-rail-h">${esc(h.name)} stories</h4>${splashRail(hs.slice(1), false) || `<p class="dim">No other big moves in ${esc(h.name)}.</p>`}</aside>
      </div>`;
  }
  el.innerHTML = `<div class="sp-mast"><span class="sp-brand">WF·AH <b>Markets</b></span><span class="sp-when">${when}</span>${tools}</div>
    <div class="sp-bar">${nav}<div class="sp-tickers">${splashTickers(nb, ed, /^\d+$/.test(sec) && nwHouse(sec)?.name !== "Blackwater" ? +sec : null)}</div></div>${body}`;
  drawLiveCharts();
}
document.getElementById("splash")?.addEventListener("click", e => {
  const sec = e.target.closest("[data-sp-sec]");
  if (sec) { e.preventDefault(); state.splashSec = sec.dataset.spSec; renderNews(); return; }
  const go = e.target.closest("[data-goto]");
  if (go) {
    e.preventDefault();
    if (go.dataset.goto === "report") document.getElementById("nw-report")?.scrollIntoView({ behavior: "smooth" });
    else document.getElementById("view-news")?.scrollIntoView({ behavior: "smooth" });
  }
});

// ---------- random-suffix variants ----------
// variants.json: items {"<item>:<bonus>": per-house stats like latest.json}, trends likewise,
// names {bonus: [suffix, [stat names]]}. Each variant is a row of its own, named after its base item.
const isVariant = id => typeof id === "string" && id.includes(":");
const baseOf = id => isVariant(id) ? +id.split(":")[0] : id;
const bonusOf = id => isVariant(id) ? +id.split(":")[1] : null;
const toId = s => String(s).includes(":") ? String(s) : +s;  // data-* attributes back to row ids
function suffixOf(id) {
  if (bonusOf(id) === 0) return "";  // "<item>:0": listings of suffix gear that rolled no suffix
  const n = state.variants?.names?.[bonusOf(id)];
  return n ? n[0] : `(bonus ${bonusOf(id)})`;
}
function variantRows(tIdx) {
  const v = state.variants;
  if (!v?.items) return [];
  // variants.json may list houses in its own order: map them onto latest.json's.
  const vIdx = state.allHouses.map(h => (v.houses || []).indexOf(h.id));
  const byBase = {};
  // "recent": variants seen in the last few days but not listed now. They stay searchable, unlisted.
  for (const key of [...Object.keys(v.items), ...(v.recent || [])]) (byBase[baseOf(key)] ||= []).push(key);
  const rows = [];
  for (const [base, keys] of Object.entries(byBase)) {
    const info = state.items[base];
    const counts = {};
    keys.forEach(k => { const n = suffixOf(k); if (n) counts[n] = (counts[n] || 0) + 1; });
    for (const key of keys) {
      const per = vIdx.map(i => i >= 0 && v.items[key] ? v.items[key][i] : null);
      const t = v.trends?.[key];
      const tv = n => state.allHouses.map((h, i) => (t?.[n] && tIdx[i] >= 0 && vIdx[i] >= 0 && t[n][vIdx[i]] != null) ? t[n][vIdx[i]] / 10 : null);
      const chg = tv(0), chg7 = tv(3), chg1 = tv(4);
      const sfx = suffixOf(key), dup = counts[sfx] > 1 ? ` · #${bonusOf(key)}` : "";
      rows.push({
        id: key, base: +base, bonus: bonusOf(key), suffix: sfx ? sfx + dup : "No suffix", per, units: per.reduce((s, p) => s + (p ? p[3] : 0), 0),
        name: `${info ? info[0] : `Item ${base}`}${sfx ? ` ${sfx}${dup}` : ""}`, quality: info ? info[1] : "COMMON", icon: info ? info[4] : "",
        cls: info ? info[2] || "" : "", sub: info ? info[3] || "" : "",
        chg, chg7, chg1, spark: t && t[2].length ? t[2] : null, sparkHouse: t ? state.allHouses.find(h => vIdx[h.idx] === t[1]) : null,
      });
    }
  }
  return rows;
}
// Gear that rolls suffixes is listed only as its variants: the combined base-item row stays out of
// Prices, search and the side panels (its window remains, as the "all suffixes" overview).
// Then, where two entries still read the same, the item level tells them apart.
function finishRows(rows) {
  const bases = new Set(rows.filter(r => r.base != null).map(r => r.base));
  for (const r of rows) if (r.base == null && bases.has(r.id)) r.combined = true;
  const byName = {};
  for (const r of rows) if (!r.combined) (byName[r.name] ||= []).push(r);
  for (const same of Object.values(byName)) {
    if (same.length < 2) continue;
    const lvl = r => state.items[r.base ?? r.id]?.[5];
    if (new Set(same.map(lvl)).size < 2) continue;  // same level too: nothing to add
    for (const r of same) if (lvl(r)) { r.ilvl = lvl(r); r.name += ` (ilvl ${r.ilvl})`; }
  }
}
// Base item window: every suffix it is listed with, cheapest market value first, each opening its own window.
function variantsPanel(id) {
  const rows = state.rowsAll.filter(x => x.base === id).map(maskRow).filter(x => x.units);
  if (!rows.length) return "";
  const best = r => Math.min(...state.houses.map(h => r.per[h.idx]?.[1] ?? Infinity));
  rows.sort((a, b) => best(a) - best(b));
  const stats = r => (state.variants?.names?.[r.bonus]?.[1] || []).join(", ");
  return `<section class="panel detail-wide">
    <h3 class="panel-head">Each suffix · ${rows.length} <span>tracked on its own · click to open</span></h3>
    <div class="scroll"><table class="grid variants"><thead><tr><th>Suffix</th><th class="hide-sm">Adds</th>${state.houses.map(h => `<th class="num" title="${esc(houseTitle(h))}">${swatch(h)}${esc(h.name)}</th><th class="num hide-sm">Qty</th>`).join("")}</tr></thead>
    <tbody>${rows.map(r => `<tr data-open="${r.id}" tabindex="0"><td class="q-${esc(r.quality)}">${esc(r.suffix)}</td><td class="dim hide-sm">${esc(stats(r))}</td>${state.houses.map(h => {
      const p = r.per[h.idx];
      return p ? `<td class="num">${money(p[1])}</td><td class="num dim hide-sm">${p[3].toLocaleString()}</td>` : `<td class="num dim">–</td><td class="num dim hide-sm">–</td>`;
    }).join("")}</tr>`).join("")}</tbody></table></div>
    <p class="note">Market value per suffix. The prices and chart above combine every suffix of ${esc(state.items[id]?.[0] || "this item")}.</p></section>`;
}
// Variant window: what the suffix adds, above the base item's own tooltip.
function suffixNote(id) {
  if (bonusOf(id) === 0) return `<div class="tl tl-i">No random suffix: listings of this item without one.</div>`;
  const n = state.variants?.names?.[bonusOf(id)];
  const stats = n?.[1]?.length ? `+ ${n[1].join(", + ")}` : "Stats not in our suffix table yet";
  return `<div class="tl tl-sp">${esc(suffixOf(id))}: ${esc(stats)}</div><div class="tl tl-i">Suffix amounts scale with item level; Wowhead shows the exact roll.</div>`;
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
function chgText(p) {
  if (p == null) return "";
  const up = p >= 0;
  return `<span class="chg ${up ? "up" : "down"}">${up ? "▲" : "▼"}${Math.abs(p).toFixed(1)}%</span>`;
}
// 7-day sparkline from trends.json: 14 points scaled 0..99, gaps for empty 12-hour buckets.
function sparkSvg(r, w = 84, h = 18) {
  if (!r.spark) return `<span class="dim">–</span>`;
  const n = r.spark.length;
  let d = "", pen = false;
  r.spark.forEach((v, i) => {
    if (v == null) { pen = false; return; }
    const x = 1 + i * (w - 2) / (n - 1), y = h - 2 - v / 99 * (h - 4);
    d += `${pen ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`; pen = true;
  });
  const label = `7 day trend${r.sparkHouse ? `, ${r.sparkHouse.name}` : ""}`;
  return `<svg class="spark" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" role="img" aria-label="${esc(label)}"><title>${esc(label)}</title><path d="${d}"/></svg>`;
}
// Where a house's prices come from: Blizzard's Forever auction API for one region and ruleset,
// one house per faction (Blackwater is the neutral, cross-faction house).
const RULESETS = { 1: "PvP", 2: "Normal", 3: "RP", 15: "RP-PvP" };
const FACTION = { Horde: "Horde", Alliance: "Alliance", Blackwater: "Blackwater (neutral)" };
function houseSource(h) {
  const region = String(state.meta?.region || "us").toUpperCase(), rs = RULESETS[state.meta?.ruleset] || `Ruleset ${state.meta?.ruleset ?? "?"}`;
  return `${region} · ${rs} · ${FACTION[h.name] || h.name}`;
}
function houseTitle(h) {
  const region = String(state.meta?.region || "us").toUpperCase(), rs = RULESETS[state.meta?.ruleset] || `ruleset ${state.meta?.ruleset ?? "?"}`;
  const side = h.name === "Blackwater" ? "neutral Blackwater house, open to both factions" : `${h.name} faction house`;
  return `${h.name}: ${region} region, ${rs} ruleset, ${side} (house ${h.id}). ${Math.round(h.cut * 100)}% auction cut. Prices from Blizzard's WoW Forever auction API, scanned hourly.`;
}
const priceHouses = () => state.houses;
// Hide the houses outside the chosen market from an item row: their prices read as not listed.
function maskRow(r) {
  const on = new Set(state.houses.map(h => h.idx));
  const per = r.per.map((p, i) => on.has(i) ? p : null), chg = r.chg.map((c, i) => on.has(i) ? c : null);
  const chg7 = r.chg7 ? r.chg7.map((c, i) => on.has(i) ? c : null) : null;
  const chg1 = r.chg1 ? r.chg1.map((c, i) => on.has(i) ? c : null) : null;
  return { ...r, per, chg, chg7, chg1, units: per.reduce((a, p) => a + (p ? p[3] : 0), 0),
    sparkHouse: r.sparkHouse && on.has(r.sparkHouse.idx) ? r.sparkHouse : null, spark: r.sparkHouse && on.has(r.sparkHouse.idx) ? r.spark : null };
}
const marketName = hs => hs.length === state.allHouses.length ? "All houses" : hs.map(h => h.name).join(" + ");
function marketLabel() {
  const region = String(state.meta?.region || "us").toUpperCase(), rs = RULESETS[state.meta?.ruleset] || `Ruleset ${state.meta?.ruleset ?? "?"}`;
  return `${region} · ${rs} · ${marketName(state.houses)}`;
}
// Top right: region and ruleset. The collector scans one (US · Normal), so it is the only choice for now.
function initRealm() {
  const sel = document.getElementById("realm");
  const region = String(state.meta?.region || "us").toUpperCase(), rs = RULESETS[state.meta?.ruleset] || `Ruleset ${state.meta?.ruleset ?? "?"}`;
  sel.innerHTML = `<option value="${esc(state.meta?.region || "us")}-${state.meta?.ruleset ?? 2}">${esc(region)} · ${esc(rs)}</option>`;
  sel.title = `Prices on every tab come from the ${region} region, ${rs} ruleset: ` + state.allHouses.map(h => `${h.name} (house ${h.id})`).join(", ") +
    ". Only this one is collected right now.";
  const status = document.getElementById("status"), t = state.latest.updatedAt || state.meta.updatedAt;
  status.innerHTML = state.allHouses.map(h => `<span class="h" title="${esc(houseTitle(h))}">${swatch(h)}${esc(houseSource(h))} <span class="dim">#${h.id}</span></span>`).join("") +
    `<span class="fresh">${liveDot()}${freshText(t)}</span>`;
}
// Two clocks: when our update last ran (every run resets it, deploy-only runs too), and when
// Blizzard took the auction snapshot the prices come from (each house's Last-Modified). One time
// when the houses agree within 10 minutes, else one per house; ⚠ when a snapshot is over 2 hours old.
const STALE_SNAPSHOT = 2 * 3600;
function freshText(t) {
  const now = Date.now() / 1000;
  const snaps = (state.meta.houses || []).map(h => ({ h, t: Date.parse(h.lastModified || "") / 1000 })).filter(x => x.t > 0);
  const hhmm = sec => new Date(sec * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  const run = `<span class="dim" title="When our hourly update last ran. Every run resets this, even one that found no new Blizzard data.">UPDATED ${t ? timeAgo(t).toUpperCase() : "UNKNOWN"}</span>`;
  if (!snaps.length) return run;
  const old = snaps.filter(x => now - x.t > STALE_SNAPSHOT);
  const tip = `Blizzard's auction snapshot each house's prices come from:\n` +
    snaps.map(x => `${x.h.name}: ${new Date(x.t * 1000).toLocaleString()} (${timeAgo(x.t)})`).join("\n") +
    (old.length ? `\n\nOver 2 hours old: Blizzard hasn't published a newer snapshot for ${old.map(x => x.h.name).join(", ")}.` : "");
  const ts = snaps.map(x => x.t), same = Math.max(...ts) - Math.min(...ts) <= 600;
  const body = same ? `PRICES FROM ${hhmm(Math.max(...ts))} SNAPSHOT`.toUpperCase()
    : "PRICES " + snaps.map(x => `${x.h.name[0]} ${hhmm(x.t)}`).join(" · ").toUpperCase();
  return `${run}<span class="${old.length ? "warn-stale" : "dim"}" title="${esc(tip)}">${old.length ? "⚠ " : ""}${body}</span>`;
}
// ---------- live updates ----------
// The open page picks up each hourly update on its own. Every LIVE_POLL it asks for meta.json (about
// 1 KB); when the update time or a house's snapshot time differs from what is shown, it fetches the data
// files again and redraws in place, keeping the tab, filters, sort, rows shown, scroll, house pickers and an
// open item window (its scroll and chart zoom). Paused while the tab is hidden; checks at once on return.
// A banner then says which snapshot arrived and how many prices rose and fell. The header dot: green = live, grey = paused, amber = offline.
const LIVE_POLL = 2 * 60 * 1000;
const live = {
  timer: null, clock: null, busy: false, state: "live", lastCheck: 0,
  key: m => m ? JSON.stringify([m.updatedAt, (m.houses || []).map(h => h.lastModified)]) : "",
  start() {
    if (this.clock) return;
    this.clock = setInterval(() => this.tickClock(), 30 * 1000);
    document.addEventListener("visibilitychange", () => this.schedule());
    window.addEventListener("online", () => this.schedule());
    this.schedule();
  },
  schedule() {
    clearTimeout(this.timer);
    // A hidden tab stops checking, unless a price alert is on: then it keeps going so alerts can fire.
    if (document.hidden && !alActive()) { this.setDot("paused"); return; }
    if (document.hidden) this.setDot("watching");
    if (!document.hidden && (this.state === "paused" || this.state === "watching")) this.setDot("live");
    const wait = Math.max(0, LIVE_POLL - (Date.now() - this.lastCheck));
    this.timer = setTimeout(() => this.check(), wait);
  },
  async check() {
    this.lastCheck = Date.now();
    try {
      const m = await getJSON("data/meta.json");
      this.setDot(document.hidden ? "watching" : "live");
      if (this.key(m) !== this.key(state.meta)) await this.refresh();
    } catch (e) {
      this.setDot("offline");
    }
    this.schedule();
  },
  setDot(s) {
    this.state = s;
    const dot = document.getElementById("live-dot");
    if (!dot) return;
    dot.dataset.state = s;
    dot.title = s === "live" ? `Live: checks for new prices every ${LIVE_POLL / 60000} min and updates this page on its own.`
      : s === "watching" ? "Checking for new prices in the background, for your price alerts."
      : s === "paused" ? "Paused while this tab is hidden. Checks again when you come back."
      : "Offline: couldn't reach the data. Retrying.";
  },
  // Header clocks ("UPDATED 5 MIN AGO") are rebuilt so they don't freeze at the time the page opened.
  tickClock() {
    const el = document.querySelector("#status .fresh");
    if (el && state.meta) el.innerHTML = liveDot() + freshText(state.latest?.updatedAt || state.meta.updatedAt);
    // News "2 h ago" lines keep counting too.
    const eds = state.news?.rolling ? [state.news.rolling, ...(state.news.editions || [])] : [];
    document.querySelectorAll(".sp-ago[data-ed]").forEach(a => { const ed = eds.find(e => e.id === a.dataset.ed); if (ed?.at) a.textContent = splashAgoText(ed); });
  },
  async refresh() {
    if (this.busy) return;
    this.busy = true;
    try {
      if (!state.loaded) { await load(); return; }
      const prevSnap = this.key(state.meta), old = new Map(state.rowsAll.map(r => [String(r.id), r.per]));
      const oldHouses = state.allHouses.map(h => h.id).join();
      applyCore(await fetchCore());
      getJSON("data/engine.json").then(en => {  // the engine reruns with each hourly update
        if (en.hour === state.engine?.hour) return;
        state.engine = en;
        renderGaps();
        onEngine();
      }).catch(() => {});
      // Which prices moved, per item and house: +1 up, -1 down (in the Price setting shown).
      const changes = new Map();
      let up = 0, down = 0;
      for (const r of state.rowsAll) {
        const was = old.get(String(r.id));
        if (!was) continue;
        r.per.forEach((p, i) => {
          const q = was[i];
          if (!p || !q || (p[0] === q[0] && p[1] === q[1] && p[2] === q[2])) return;
          const dir = Math.sign(p[state.metric] - q[state.metric]) || Math.sign(p[1] - q[1]) || Math.sign(p[0] - q[0]);
          if (!dir) return;
          changes.set(`${r.id}|${i}`, dir);
          if (!r.combined && state.houses.some(h => h.idx === i)) dir > 0 ? up++ : down++;
        });
      }
      this.redraw(oldHouses !== state.allHouses.map(h => h.id).join());
      liveAnnounce({ changes, up, down, newSnapshot: this.key(state.meta) !== prevSnap });
      alCheck();  // price alerts (alerts.js)
    } catch (e) {
      this.setDot("offline");
    } finally {
      this.busy = false;
    }
  },
  // Redraw every tab with the new data, keeping what the person set up.
  redraw(housesChanged) {
    const scrolls = [document.scrollingElement, ...document.querySelectorAll(".scroll, .book-scroll, .col-watch .scroll")]
      .map(el => [el, el.scrollTop, el.scrollLeft]);
    initRealm();
    if (housesChanged) { applyMarket(); rerenderAll(); return; }
    state.rows = state.rowsAll.filter(r => !r.combined).map(maskRow).filter(r => r.per.some(Boolean));
    state.shards = {};  // item history shards gained an hour too
    renderPrices(); renderTicker(); renderGaps(); renderWatch(); renderMovers(); renderInvest(); renderMarket(); renderTrades();
    if (state.view === "flips") renderSpreads();
    if (state.view === "sectors") renderSectors();
    if (state.craft && !state.craft.missing) { state.craft = null; renderCraft(); }
    loadLate();
    for (const [el, top, left] of scrolls) if (el.isConnected) { el.scrollTop = top; el.scrollLeft = left; }
    const d = document.getElementById("detail");
    if (d.open && state.detailId != null) openDetail(state.detailId, { keep: true });
  },
};
function liveDot() { return `<span class="live-dot" id="live-dot" data-state="${live.state}" aria-hidden="true"></span>`; }

// A strip slides in under the header for 8 s: the new snapshot time and how many prices rose and fell
// in the houses shown. Screen readers hear the same line.
function liveAnnounce({ changes, up, down, newSnapshot }) {
  const dot = document.getElementById("live-dot");
  if (dot) { dot.classList.remove("lv-ping"); void dot.offsetWidth; dot.classList.add("lv-ping"); }
  if (!newSnapshot && !changes.size) return;
  const sr = document.getElementById("live-sr");
  const ts = (state.meta.houses || []).map(h => Date.parse(h.lastModified || "") / 1000).filter(Boolean);
  const when = ts.length ? new Date(Math.max(...ts) * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) : "";
  const msg = `New prices${when ? ` from the ${when} snapshot` : ""}: ${up.toLocaleString()} up, ${down.toLocaleString()} down.`;
  if (sr) sr.textContent = msg;
  const bar = document.getElementById("live-banner");
  bar.innerHTML = `<span class="live-dot" data-state="live" aria-hidden="true"></span><b>NEW SNAPSHOT${when ? ` ${esc(when.toUpperCase())}` : ""}</b>
    <span>${(up + down).toLocaleString()} prices moved</span><span class="chg up">▲${up.toLocaleString()}</span><span class="chg down">▼${down.toLocaleString()}</span>
    <button type="button" class="lb-x" aria-label="Dismiss">×</button>`;
  bar.hidden = false;
  bar.classList.remove("lv-in"); void bar.offsetWidth; bar.classList.add("lv-in");
  bar.querySelector(".lb-x").onclick = () => { bar.hidden = true; };
  clearTimeout(live.bannerT);
  live.bannerT = setTimeout(() => { bar.hidden = true; }, 8000);
}

// The chosen houses become state.houses on every tab and panel, and rows hide prices from the others.
// The item window keeps its own per-line toggles on top of this.
function applyMarket() {
  const want = new Set((state.houseSel || []).map(Number));
  let hs = state.allHouses.filter(h => want.has(h.id));
  if (!hs.length) hs = state.allHouses;
  state.houses = hs;
  state.rows = state.rowsAll.filter(r => !r.combined).map(maskRow).filter(r => r.per.some(Boolean));
  renderHouseFilters();
}
// Houses menu at the top right: any combination of Horde, Alliance and Blackwater, at least one on.
function renderHouseFilters() {
  const on = new Set(state.houses.map(h => h.id));
  document.getElementById("house-sum").textContent = state.houses.length === state.allHouses.length ? "All" : state.houses.map(h => h.name).join(" + ");
  document.getElementById("house-menu").innerHTML = state.allHouses.map(h =>
    `<label title="${esc(houseTitle(h))}"><input type="checkbox" data-house-pick="${h.id}"${on.has(h.id) ? " checked" : ""}${on.has(h.id) && on.size === 1 ? " disabled" : ""}> ${swatch(h)}${esc(FACTION[h.name] || h.name)} <span class="dim">#${h.id}</span></label>`).join("") +
    `<button type="button" class="fk" data-house-all${on.size === state.allHouses.length ? " disabled" : ""}>All houses</button>
    <p class="dim">Every tab and side panel follows this. Item windows keep their own line toggles.</p>`;
}
function setHouses(ids) {
  state.houseSel = ids.length === state.allHouses.length ? null : ids;
  if (state.houseSel) localStorage.setItem("houses", JSON.stringify(state.houseSel)); else localStorage.removeItem("houses");
  localStorage.removeItem("tabHouses");
  applyMarket(); rerenderAll();
  if (state.view === "flips") renderSpreads();
}
// After a market change: rebuild every house picker (they list only the chosen houses) and redraw.
function rerenderAll() {
  for (const id of ["mover-house", "heat-market-house", "market-house", "invest-house", "craft-house"]) {
    const el = document.getElementById(id); if (el) el.innerHTML = "";
  }
  fillHouseFilter(); renderPriceHouses(); onFiltersChanged();
  renderTicker(); renderGaps(); renderWatch(); renderMovers(); renderInvest(); renderMarket(); renderMarketHeat(); renderTrades();
  if (state.view === "sectors") renderSectors();
  if (state.view === "craft" || (state.craft && !state.craft.missing)) renderCraft();
  const d = document.getElementById("detail");
  if (d.open && state.detailId != null) openDetail(state.detailId);
}
function swatch(h) { return `<span class="sw" style="background:${HOUSE_STYLE[h.name]?.color || "var(--accent)"}"></span>`; }
function starBtn(id, big) {
  const on = state.watch.has(id);
  if (big) return `<button class="star star-big ${on ? "on" : ""}" data-star="${id}" data-big="1" aria-pressed="${on}" title="${on ? "Remove from" : "Add to"} watchlist (W)">${on ? "★ On watchlist" : "☆ Add to watchlist"}</button>`;
  return `<button class="star ${on ? "on" : ""}" data-star="${id}" aria-label="${on ? "Remove from" : "Add to"} watchlist">${on ? "★" : "☆"}</button>`;
}

// Largest market-value gap between two houses that can trade: Horde or Alliance with Blackwater,
// never Horde with Alliance. A fraction (0.2 = 20%), or null with no tradeable pair listed.
// Same-house flips by house id (spreads.json): the set of item ids, plus each suffix's base item.
function sameHouseFlips() {
  if (state.flipSets?.src === state.spreads) return state.flipSets.map;
  const map = new Map();
  for (const [hid, d] of Object.entries(state.spreads?.items || {})) {
    const set = new Set();
    for (const row of [...(d?.under || []), ...(d?.bids || []), ...(d?.dips || []), ...(d?.snipes || [])]) { const id = toId(row[0]); set.add(id); set.add(baseOf(id)); }
    map.set(+hid, set);
  }
  state.flipSets = { src: state.spreads, map };
  return map;
}
function tradeSpread(r) {
  let best = null;
  for (const a of state.houses) for (const b of state.houses) {
    if (!canTrade(a, b)) continue;
    const pa = r.per[a.idx]?.[1], pb = r.per[b.idx]?.[1];
    if (pa > 0 && pb > 0) best = Math.max(best ?? 0, pb / pa - 1);
  }
  return best;
}
// ---------- sector map ----------
// A stock-style heat map: item classes are sectors, subclasses sub-sectors, items constituents.
// Tile size = market value listed (market value × units) or gold traded a day (sold a day × market value);
// colour = 24h change weighted by market value. Uses the Sectors tab's houses.
const SEC = { path: [], sort: "cap", dir: -1, hl: null, open: new Set(), more: new Set(), MAX_KIDS: 40, period: localStorage.getItem("secPeriod") || "7d" };
// Sectors count each item once: suffix gear as its combined row (every suffix together, with its
// sales data), which Prices leaves out since it lists each suffix on its own.
function sectorItems() {
  return state.rowsAll.filter(r => !r.base).map(r => ({ ...maskRow(r), raw: r })).filter(r => r.per.some(Boolean));
}
// Price used to size sectors: market value, held to 3x the item's 7-day sale average and 3x its
// cheapest market value in another house. One troll listing (an Exotic Cookbook at 9,999,999g)
// would otherwise fill a whole house's map.
const SANE_X = 3;
function secPrice(r, h) {
  const p = r.per[h.idx];
  let x = p[1];
  if (p[6] > 0) x = Math.min(x, SANE_X * p[6]);
  const others = (r.raw || r).per.filter((q, i) => q && i !== h.idx && q[1] > 0).map(q => q[1]);
  if (others.length) x = Math.min(x, SANE_X * Math.min(...others));
  return x;
}
// Change windows: 1 hour (scan before the latest), 24 hours and 7 days, each weighted by market value.
const SEC_CHG = [["1h", "chg1"], ["24h", "chg"], ["7d", "chg7"]];
function sectorRows() {
  const hs = state.houses;
  const out = [];
  for (const r of sectorItems()) {
    let units = 0, cap = 0, sold = 0, vol = 0, wthru = 0, tsum = 0;
    const trends = SEC_CHG.map(([, f]) => [r[f] || [], 0, 0]);   // per window: [changes, weighted sum, weight]
    for (const h of hs) {
      const p = r.per[h.idx];
      if (!p) continue;
      const px = secPrice(r, h);
      units += p[3]; cap += px * p[3];
      const c = liqOf(r, h);
      if (c) { sold += c[0]; vol += c[0] * px; if (c[1] != null) { wthru += c[1] * c[0]; tsum += c[0]; } }
      for (const t of trends) { const ch = t[0][h.idx]; if (ch != null) { t[1] += ch * px * p[3]; t[2] += px * p[3]; } }
    }
    if (!units) continue;
    out.push({ r, name: r.name, cls: r.cls || "Unclassified", sub: r.sub || r.cls || "Unclassified", units, cap, sold, vol, hour: sold / 24,
      price: cap / units, thru: tsum ? wthru / tsum : null, ...Object.fromEntries(SEC_CHG.map(([k], i) => [k, trends[i][2] ? trends[i][1] / trends[i][2] : null])) });
  }
  // chg: the window the map is coloured by.
  for (const x of out) x.chg = x[SEC.period];
  return out;
}
function secTree(rs) {
  const d = SEC.path.length;
  const inPath = rs.filter(x => (d < 1 || x.cls === SEC.path[0]) && (d < 2 || x.sub === SEC.path[1]));
  const groups = new Map();
  for (const x of inPath) {
    const g = d === 0 ? x.cls : x.sub, k = d === 0 ? x.sub : x.name;
    if (!groups.has(g)) groups.set(g, new Map());
    const kids = groups.get(g);
    if (!kids.has(k)) kids.set(k, []);
    kids.get(k).push(x);
  }
  return { inPath, groups };
}
function squarify(vals, x, y, w, h) {
  const total = vals.reduce((a, v) => a + v.v, 0), out = [];
  if (total <= 0 || w <= 0 || h <= 0) return out;
  const items = vals.filter(v => v.v > 0).map(v => ({ ...v, a: v.v / total * w * h })).sort((a, b) => b.a - a.a);
  let i = 0;
  while (i < items.length) {
    const short = Math.min(w, h), row = [items[i]];
    let j = i + 1;
    const worst = r => { const s = r.reduce((a, v) => a + v.a, 0); return Math.max(short * short * r[0].a / (s * s), s * s / (short * short * r[r.length - 1].a)); };
    while (j < items.length && worst([...row, items[j]]) <= worst(row)) row.push(items[j++]);
    const thick = row.reduce((a, v) => a + v.a, 0) / short;
    let off = 0;
    for (const v of row) {
      const len = v.a / thick;
      out.push(w >= h ? { ...v, x, y: y + off, w: thick, h: len } : { ...v, x: x + off, y, w: len, h: thick });
      off += len;
    }
    if (w >= h) { x += thick; w -= thick; } else { y += thick; h -= thick; }
    i = j;
  }
  return out;
}
function secColor(c) {
  const t = Math.max(-1, Math.min(1, (c ?? 0) / 6));
  const mix = (a, b, k) => a.map((v, i) => Math.round(v + (b[i] - v) * k));
  return `rgb(${t >= 0 ? mix([42, 42, 42], [31, 157, 91], t) : mix([42, 42, 42], [179, 38, 45], -t)})`;
}
const secFit = (t, w, cw) => t.length * cw <= w ? t : w < cw * 4 ? "" : t.slice(0, Math.max(1, Math.floor(w / cw) - 1)) + "…";
const secGold = c => { const g = c / 10000; return g >= 1e6 ? `${(g / 1e6).toFixed(2)}M g` : g >= 1e4 ? `${(g / 1e3).toFixed(1)}k g` : moneyShort(c); };
function drawSectors(rs) {
  const svg = document.getElementById("sec-svg"), W = svg.clientWidth, H = svg.clientHeight;
  if (!W || !H) return;
  const m = document.getElementById("sec-size").value, { groups } = secTree(rs), depth = SEC.path.length;
  const sum = xs => xs.reduce((a, x) => a + x[m], 0);
  const chgOf = (xs, f = "chg") => { const c = xs.reduce((a, x) => a + (x[f] != null ? x.cap : 0), 0); return c ? xs.reduce((a, x) => a + (x[f] ?? 0) * x.cap, 0) / c : null; };
  let html = "";
  for (const g of squarify([...groups].map(([name, kids]) => ({ name, kids, v: sum([...kids.values()].flat()) })), 0, 0, W, H)) {
    const head = g.h > 40 && g.w > 60 ? 18 : 0;
    html += `<rect class="grp" x="${g.x}" y="${g.y}" width="${g.w}" height="${g.h}"/>`;
    if (head) html += `<g class="tile" data-g="${esc(g.name)}" tabindex="0"><rect class="grp-h" x="${g.x + 1}" y="${g.y + 1}" width="${Math.max(0, g.w - 2)}" height="${head}"/><text x="${g.x + 6}" y="${g.y + 13}" class="grp-t">${esc(secFit(g.name.toUpperCase(), g.w - 12, 6.6))}</text></g>`;
    let kids = [...g.kids].map(([name, xs]) => ({ name, xs, v: sum(xs), chg: chgOf(xs) })).sort((a, b) => b.v - a.v);
    if (kids.length > SEC.MAX_KIDS) {
      const rest = kids.slice(SEC.MAX_KIDS - 1).flatMap(k => k.xs);
      kids = [...kids.slice(0, SEC.MAX_KIDS - 1), { name: `Other (${rest.length})`, xs: rest, v: sum(rest), chg: chgOf(rest), other: true }];
    }
    for (const k of squarify(kids, g.x + 1, g.y + 1 + head, g.w - 2, g.h - 2 - head)) {
      const big = Math.min(k.w, k.h) > 30 && k.w > 46, fs = Math.max(10, Math.min(18, Math.sqrt(k.w * k.h) / 9));
      const label = big ? `<text x="${k.x + k.w / 2}" y="${k.y + k.h / 2 - 2}" text-anchor="middle" class="t1" font-size="${fs}">${esc(secFit(k.name, k.w - 8, fs * .62))}</text><text x="${k.x + k.w / 2}" y="${k.y + k.h / 2 + fs * .95}" text-anchor="middle" class="t2" font-size="${Math.max(10, fs * .72)}">${k.chg == null ? "–" : `${k.chg >= 0 ? "+" : ""}${k.chg.toFixed(2)}%`}</text>` : "";
      const item = depth >= 1 && !k.other ? k.xs[0].r.id : null;
      const hl = SEC.hl != null && k.xs.some(x => secHit(x, SEC.hl)) ? ` class="hl"` : "";
      html += `<g class="tile" data-g="${esc(g.name)}"${depth === 0 ? ` data-k="${esc(k.name)}"` : ""}${item != null ? ` data-open="${item}"` : ""} data-tip="${esc(JSON.stringify([k.name, k.v, SEC_CHG.map(([f]) => chgOf(k.xs, f)), k.xs.length]))}" tabindex="0"><rect${hl} x="${k.x}" y="${k.y}" width="${Math.max(0, k.w)}" height="${Math.max(0, k.h)}" fill="${secColor(k.chg)}"/>${label}</g>`;
    }
  }
  svg.innerHTML = html;
}
const SEC_COLS = [["name", "Category / item"], ["price", "Price"], ["cap", "Mkt value"], ["vol", "Traded/day"], ["sold", "Sold/day"], ["hour", "Sold/h"], ...SEC_CHG.map(([f]) => [f, `${f} <span class="delta">Δ</span>`]), ["thru", "Sell-thru"]];
// The list is a tree under the map's current path: categories (item class), then subcategories
// (subclass), then items. Each group row adds up its items: market value, gold traded and units
// sold are sums, the change is weighted by market value and sell-through by units sold.
const SEC_ITEMS = 50;   // items shown under an open subcategory before "Show all"
const secKey = (cls, sub) => sub == null ? `c:${cls}` : `s:${cls}\t${sub}`;
function secHit(x, key) {
  if (key == null) return false;
  if (key.startsWith("i:")) return String(x.r.id) === key.slice(2);
  const [cls, sub] = key.slice(2).split("\t");
  return x.cls === cls && (key[0] === "c" || x.sub === sub);
}
function secAgg(xs) {
  let units = 0, cap = 0, sold = 0, vol = 0, wt = 0, ts = 0;
  const w = SEC_CHG.map(() => [0, 0]);
  for (const x of xs) {
    units += x.units; cap += x.cap; sold += x.sold; vol += x.vol;
    SEC_CHG.forEach(([f], i) => { if (x[f] != null) { w[i][0] += x[f] * x.cap; w[i][1] += x.cap; } });
    if (x.thru != null) { wt += x.thru * x.sold; ts += x.sold; }
  }
  return { units, cap, sold, vol, hour: sold / 24, price: null, thru: ts ? wt / ts : null, ...Object.fromEntries(SEC_CHG.map(([f], i) => [f, w[i][1] ? w[i][0] / w[i][1] : null])) };
}
function secSort(list) {
  const k = SEC.sort, dir = SEC.dir, v = x => x[k] ?? -Infinity;
  return list.sort((a, b) => k === "name" ? dir * a.name.localeCompare(b.name) : v(a) === v(b) ? b.cap - a.cap : dir * (v(a) - v(b)));
}
function secCells(x, dash) {
  return `<td class="num">${x.price == null ? dash : money(Math.round(x.price))}</td><td class="num">${secGold(x.cap)}</td><td class="num">${x.sold ? secGold(x.vol) : dash}</td>
    <td class="num">${x.sold ? velText(x.sold) : dash}</td><td class="num">${x.sold ? velText(x.hour) : dash}</td>${SEC_CHG.map(([f]) => `<td class="num${f === SEC.period ? " sec-on" : ""}">${x[f] == null ? dash : chgText(x[f])}</td>`).join("")}
    <td class="num">${x.thru == null ? dash : Math.round(x.thru * 100) + "%"}</td>`;
}
function secListRows(xs, levels, cls, lv, dash) {
  if (!levels.length) {
    const items = secSort(xs.slice()), key = secKey(cls, xs[0]?.sub), all = SEC.more.has(key);
    const shown = all ? items : items.slice(0, SEC_ITEMS);
    return shown.map(x => `<tr class="sec-i lv${lv}" data-id="${x.r.id}" data-sec-hl="i:${x.r.id}"><td>${itemCell(x.r)}</td>${secCells(x, dash)}</tr>`).join("") +
      (items.length > shown.length ? `<tr class="sec-more lv${lv}" data-sec-more="${esc(key)}" tabindex="0"><td colspan="10">Show all ${items.length.toLocaleString()} items</td></tr>` : "");
  }
  const field = levels[0], groups = new Map();
  for (const x of xs) { const g = x[field]; if (!groups.has(g)) groups.set(g, []); groups.get(g).push(x); }
  const nodes = secSort([...groups].map(([name, gx]) => ({ name, xs: gx, ...secAgg(gx) })));
  return nodes.map(n => {
    const c = field === "cls" ? n.name : cls, key = field === "cls" ? secKey(n.name) : secKey(c, n.name), open = SEC.open.has(key);
    return `<tr class="sec-g lv${lv}${open ? " open" : ""}" data-sec-key="${esc(key)}" data-sec-hl="${esc(key)}"tabindex="0" aria-expanded="${open}"><td><span class="tw" aria-hidden="true">${open ? "▾" : "▸"}</span>${esc(n.name)} <span class="dim">${n.xs.length.toLocaleString()}</span></td>${secCells(n, dash)}</tr>` +
      (open ? secListRows(n.xs, levels.slice(1), c, lv + 1, dash) : "");
  }).join("");
}
function renderSectors() {
  if (state.view !== "sectors") return;
  const rs = sectorRows(), { inPath } = secTree(rs), k = SEC.sort, dir = SEC.dir, d = SEC.path.length;
  const t = document.getElementById("sec-table");
  t.tHead.innerHTML = `<tr>${SEC_COLS.map(([key, label]) => `<th class="${key === "name" ? "" : "num"}${key === SEC.period ? " sec-on" : ""}" data-sec-sort="${key}"${key === k ? ` aria-sort="${dir > 0 ? "ascending" : "descending"}"` : ""}>${label}${key === k ? (dir > 0 ? " ▲" : " ▼") : ""}</th>`).join("")}</tr>`;
  const dash = `<span class="dim">–</span>`;
  t.tBodies[0].innerHTML = inPath.length ? secListRows(inPath, ["cls", "sub"].slice(d), SEC.path[0], 0, dash) : `<tr><td colspan="10" class="dim">No items listed in these houses.</td></tr>`;
  const ngroups = new Set(inPath.map(x => d === 0 ? x.cls : x.sub)).size;
  document.getElementById("sec-count").textContent = `${d < 2 ? `${ngroups.toLocaleString()} ${d === 0 ? "categories" : "subcategories"} · ` : ""}${inPath.length.toLocaleString()} items · ${secGold(inPath.reduce((a, x) => a + x.cap, 0))}`;
  document.getElementById("sec-crumbs").innerHTML = [`<button type="button" class="fk" data-sec-path="0">All sectors</button>`, ...SEC.path.map((p, i) => `<span class="dim">›</span><button type="button" class="fk" data-sec-path="${i + 1}">${esc(p)}</button>`)].join("");
  drawSectors(rs);
}
{
  const svg = document.getElementById("sec-svg"), tip = document.getElementById("sec-tip");
  const drill = t => {
    if (t.dataset.open) return;   // item tiles open the item window (document click handler)
    const g = t.dataset.g, k = t.dataset.k;
    if (SEC.path.length === 0) SEC.path = k != null ? [g, k] : [g];
    else if (SEC.path.length === 1) SEC.path = [SEC.path[0], g];
    SEC.hl = null; renderSectors();
  };
  svg.addEventListener("click", e => { const t = e.target.closest(".tile"); if (t) drill(t); });
  svg.addEventListener("keydown", e => { if (e.key === "Enter") { const t = e.target.closest(".tile"); if (t?.dataset.open) openDetail(toId(t.dataset.open)); else if (t) drill(t); } });
  svg.addEventListener("mousemove", e => {
    const t = e.target.closest("[data-tip]");
    if (!t) { tip.style.display = "none"; return; }
    const [name, v, chgs, n] = JSON.parse(t.dataset.tip), m = document.getElementById("sec-size").value;
    tip.innerHTML = `<b>${esc(name)}</b><div><span>${m === "cap" ? "Market value" : "Traded a day"}</span><span>${secGold(v)}</span></div>${SEC_CHG.map(([f], i) => `<div${f === SEC.period ? ` class="on"` : ""}><span>${f} change</span>${chgs[i] == null ? "–" : chgText(chgs[i])}</div>`).join("")}${n > 1 ? `<div><span>Items</span><span>${n.toLocaleString()}</span></div>` : ""}`;
    tip.style.display = "block";
    tip.style.left = Math.min(e.clientX + 14, innerWidth - 290) + "px"; tip.style.top = (e.clientY + 14) + "px";
  });
  svg.addEventListener("mouseleave", () => tip.style.display = "none");
  document.getElementById("sec-crumbs").addEventListener("click", e => { const b = e.target.closest("[data-sec-path]"); if (b) { SEC.path = SEC.path.slice(0, +b.dataset.secPath); SEC.hl = null; renderSectors(); } });
  document.getElementById("sec-table").addEventListener("click", e => {
    const th = e.target.closest("th[data-sec-sort]");
    if (th) { const key = th.dataset.secSort; SEC.dir = SEC.sort === key ? -SEC.dir : (key === "name" ? 1 : -1); SEC.sort = key; renderSectors(); return; }
    secToggle(e.target.closest("tr[data-sec-key], tr[data-sec-more]"));
  });
  // Category rows open and close; "Show all" lists every item in a subcategory. Item rows open
  // the item window (document click handler).
  function secToggle(tr) {
    if (!tr) return;
    if (tr.dataset.secMore) SEC.more.add(tr.dataset.secMore);
    else { const key = tr.dataset.secKey; SEC.open.has(key) ? SEC.open.delete(key) : SEC.open.add(key); }
    renderSectors();
    document.querySelector(`#sec-table tr[data-sec-key="${CSS.escape(tr.dataset.secKey || tr.dataset.secMore)}"]`)?.focus({ preventScroll: true });
  }
  document.getElementById("sec-table").addEventListener("keydown", e => {
    if (e.key === "Enter" || e.key === " ") { const tr = e.target.closest("tr[data-sec-key], tr[data-sec-more]"); if (tr) { e.preventDefault(); secToggle(tr); } }
  });
  // Hovering a row outlines its tiles on the map: a category's or subcategory's tiles, or an item's.
  document.getElementById("sec-table").addEventListener("mouseover", e => {
    const tr = e.target.closest("tr[data-sec-hl]"), key = tr ? tr.dataset.secHl : null;
    if (key !== SEC.hl) { SEC.hl = key; drawSectors(sectorRows()); }
  });
  document.getElementById("sec-table").addEventListener("mouseleave", () => { if (SEC.hl != null) { SEC.hl = null; drawSectors(sectorRows()); } });
  document.getElementById("sec-size").onchange = () => drawSectors(sectorRows());
  const per = document.getElementById("sec-period");
  per.value = SEC.period;
  per.onchange = () => { SEC.period = per.value; localStorage.setItem("secPeriod", per.value); renderSectors(); };
  const secRO = new ResizeObserver(() => { if (state.view === "sectors" && state.rows) drawSectors(sectorRows()); });
  secRO.observe(svg);
}

// ---------- ticker ----------
// Sector tape, like stock sectors: item categories (subclass, else class) ranked by "market cap",
// the gold traded a day in the shown houses (units sold a day × market value, liquidity.json),
// or the gold listed (market value × units) while there's no sales data. The top 5 sectors each get
// a header with their cap-weighted 24h change, then their 5 biggest 24h movers. Scrolls; hover pauses.
const SECTORS = 5, MOVERS = 5;
function sectorTape() {
  const hs = state.houses, haveLiq = !!state.liq;
  const sectors = new Map();
  for (const r of sectorItems()) {
    let cap = 0, wchg = 0, wsum = 0;
    for (const h of hs) {
      const p = r.per[h.idx];
      if (!p) continue;
      const sold = haveLiq ? (liqOf(r, h)?.[0] ?? 0) : 0;
      const c = (haveLiq ? sold : p[3]) * secPrice(r, h);
      cap += c;
      const ch = r.chg[h.idx];
      if (ch != null && c > 0) { wchg += ch * c; wsum += c; }
    }
    if (cap <= 0) continue;
    const name = r.sub || r.cls || "Unclassified";
    const sec = sectors.get(name) || { name, cap: 0, wchg: 0, wsum: 0, items: [] };
    sec.cap += cap; sec.wchg += wchg; sec.wsum += wsum;
    const listed = hs.reduce((n, h) => n + (r.per[h.idx]?.[3] || 0), 0);
    if (wsum > 0 && listed >= 5) sec.items.push({ r, cap, chg: wchg / wsum });
    sectors.set(name, sec);
  }
  return [...sectors.values()].sort((x, y) => y.cap - x.cap).slice(0, SECTORS).map(sec => ({
    ...sec, chg: sec.wsum ? sec.wchg / sec.wsum : null,
    movers: sec.items.sort((x, y) => Math.abs(y.chg) - Math.abs(x.chg)).slice(0, MOVERS),
  }));
}
function renderTicker() {
  const el = document.getElementById("ticker");
  const secs = sectorTape(), basis = state.liq ? "traded a day" : "listed";
  const capText = c => { const g = c / 10000; return g >= 1e6 ? `${(g / 1e6).toFixed(1)}M g` : g >= 1e3 ? `${(g / 1e3).toFixed(1)}k g` : moneyShort(c); };
  const run = secs.map(sec =>
    `<span class="t-sector" title="${esc(`${sec.name}: ${capText(sec.cap)} ${basis} in ${state.houses.map(h => h.name).join(", ")}. 24h change weighted by each item's share.`)}">${esc(sec.name)} <span class="dim">${capText(sec.cap)}</span> ${chgText(sec.chg)}</span>` +
    sec.movers.map(m => `<a href="#" class="t-item" data-open="${m.r.id}"><span class="t-name">${esc(m.r.name)}</span> ${money(m.r.per[state.houses.find(h => m.r.per[h.idx])?.idx]?.[1])} ${chgText(m.chg)}</a>`).join("") +
    `<span class="sep" aria-hidden="true">│</span>`).join("");
  if (!run) { el.innerHTML = ""; return; }
  // Two copies side by side: the tape moves left by one copy's width, then loops seamlessly.
  el.innerHTML = `<div class="tape" style="--dur:${Math.max(30, secs.length * 14)}s"><div class="tape-run">${run}</div><div class="tape-run" aria-hidden="true">${run}</div></div>`;
}

// ---------- movers ----------
// Biggest 24h changes in market value in one house, ignoring thin markets (under 5 listed).
function renderMovers() {
  const sel = document.getElementById("mover-house");
  if (!sel.options.length) sel.innerHTML = state.houses.map(h => `<option value="${h.idx}">${esc(h.name)}</option>`).join("");
  const i = +sel.value;
  const list = state.rows.filter(r => r.chg[i] != null && r.per[i] && r.per[i][3] >= 5);
  const row = r => `<div class="mini" data-open="${r.id}"><span class="name q-${esc(r.quality)}">${esc(r.name)}</span><span class="val">${money(r.per[i][1])} ${chgText(r.chg[i])}</span></div>`;
  const up = list.filter(r => r.chg[i] > 0).sort((a, b) => b.chg[i] - a.chg[i]).slice(0, 5);
  const down = list.filter(r => r.chg[i] < 0).sort((a, b) => a.chg[i] - b.chg[i]).slice(0, 5);
  document.getElementById("side-movers").innerHTML = list.length
    ? `<div class="movers"><div><div class="sub">Gainers</div>${up.map(row).join("") || `<div class="empty">None</div>`}</div>
       <div><div class="sub">Decliners</div>${down.map(row).join("") || `<div class="empty">None</div>`}</div></div>`
    : `<div class="empty">Needs a day of hourly history. Check back after the next updates.</div>`;
}

// ---------- prices table ----------
// Each house is a column group: price, 24h change, quantity, then units sold an hour and a day
// (liquidity.json, last 7 days). A coloured rule and tint mark where each house starts.
const PRICE_COLS = 5;
// What "market value" means, for every hover note that explains it. It is not the cheapest listing.
const MV_NOTE = "Market value is not the cheapest listing. It blends what buyers paid with what is listed now. Listing part: the average price of the cheapest 15% of units listed in this house in the latest hourly scan. Sales part: the average price per unit sold. For items with 20+ sales in 7 days, recent days count more (a day's sales count half as much 24 hours later), so it follows price moves within the day. Slower items average every day of sales we keep, so one odd sale doesn't set the price. Weight on sales = units sold ÷ (units sold + 20): under 3 sales means listings only, 20 sold in a week means half and half, 180 sold means 90% sales. For items with 20+ sales whose sell-through is under 50% (most listings expire or get pulled), sales count for more, down to units sold ÷ (units sold + 5) at 12.5% sell-through. It never goes above the listing part: buyers take the cheapest listings first, so once the price falls, last week's higher sales no longer count. The sale price is this house's own (our snapshots, or WoWAuctions for tracked items early on); an outside price more than 3x from the listings is ignored. The 7-day sale average shown is the plain average. Lowest buyout: the cheapest single unit listed now.";
const METRIC_NAMES = { 0: "Lowest buyout", 1: "Market value", 2: "Median", 10: "Fair price" };
const hg = (h, first, cls = "num") => `class="${cls} hg${first ? " hg0" : ""}" style="--hc:${HOUSE_STYLE[h.name]?.color || "var(--accent)"}"`;
const velText = v => v >= 100 ? Math.round(v).toLocaleString() : v >= 1 ? v.toFixed(1) : v > 0 ? v.toFixed(2) : "0";
function soldPerDay(r, h) { return (r.base ? null : liqOf(r, h)?.[0]) ?? null; }
let HSORT = null;  // the sort priceHeader marks: state.sort for Prices, or another sort passed in
const sortMark = key => (HSORT || state.sort).key === key ? ((HSORT || state.sort).dir > 0 ? " ▲" : " ▼") : "";
const ariaSort = key => (HSORT || state.sort).key === key ? ` aria-sort="${(HSORT || state.sort).dir > 0 ? "ascending" : "descending"}"` : "";
function priceHeader(sort = state.sort) {
  HSORT = sort;
  const vt = h => ` title="Units sold in ${esc(h.name)}, average over the last 7 days"`;
  const cols = priceHouses().map(h =>
    `<th ${hg(h, 1)} data-sort="p${h.idx}"${ariaSort(`p${h.idx}`)} title="${esc(houseTitle(h) + "\n\n" + (state.metric === 1 ? MV_NOTE : state.metric === FAIR ? ENGINE_TIP : METRIC_NAMES[state.metric] + " per unit."))}">${swatch(h)}${esc(h.name)}${sortMark(`p${h.idx}`)}<span class="th-sub">${esc(METRIC_NAMES[state.metric])}${state.metric !== 0 ? " · low under it" : ""}</span></th><th ${hg(h)} data-sort="c${h.idx}"${ariaSort(`c${h.idx}`)} title="Change in the last 24 hours">24h <span class="delta">Δ</span>${sortMark(`c${h.idx}`)}</th><th ${hg(h)} data-sort="q${h.idx}"${ariaSort(`q${h.idx}`)}>Qty${sortMark(`q${h.idx}`)}</th><th ${hg(h)} data-sort="v${h.idx}"${ariaSort(`v${h.idx}`)}${vt(h)}>Sold/h${sortMark(`v${h.idx}`)}</th><th ${hg(h)} data-sort="d${h.idx}"${ariaSort(`d${h.idx}`)}${vt(h)}>Sold/day${sortMark(`d${h.idx}`)}</th>`).join("");
  return `<tr><th></th><th data-sort="name"${ariaSort("name")}>Item${sortMark("name")}</th>${cols}<th class="hide-sm">7d</th></tr>`;
}
const priceTitle = p => `Market value ${moneyText(p[1])} · lowest buyout ${moneyText(p[0])} · median ${moneyText(p[2])}`;
function priceRow(r) {
  const cells = priceHouses().map(h => {
    const p = r.per[h.idx], d = soldPerDay(r, h), c = r.base ? null : liqOf(r, h);
    const few = c?.[2] === "few" ? `<td ${hg(h, 0, "num dim")} title="${esc(FEW_TIP(c[3]))}">few</td>` : null;
    const vel = d == null ? (few ? few + few : `<td ${hg(h, 0, "num dim")}>–</td><td ${hg(h, 0, "num dim")}>–</td>`)
      : `<td ${hg(h)}>${velText(d / 24)}</td><td ${hg(h)}>${velText(d)}</td>`;
    return (p ? `<td ${hg(h, 1)} title="${esc(priceTitle(p))}">${money(p[state.metric])}${state.metric !== 0 ? `<span class="low-sub">low ${money(p[0])}</span>` : ""}</td><td ${hg(h)}>${chgText(r.chg[h.idx])}</td><td ${hg(h, 0, "num dim")}>${p[3].toLocaleString()}</td>`
             : `<td ${hg(h, 1, "num dim")}>–</td><td ${hg(h)}></td><td ${hg(h, 0, "num dim")}>–</td>`) + vel;
  }).join("");
  return `<tr data-id="${r.id}"><td>${starBtn(r.id)}</td><td>${itemCell(r)}</td>${cells}<td class="hide-sm">${sparkSvg(r)}</td></tr>`;
}
function sortRows(rows, sort) {
  const { key, dir } = sort;
  const val = r => {
    if (key === "name") return r.name.toLowerCase();
    if (key === "units") return r.units;
    const idx = +key.slice(1);
    const p = r.per[idx];
    if (!p) return null;
    if (key[0] === "c") return r.chg[idx];
    if (key[0] === "v" || key[0] === "d") return soldPerDay(r, state.allHouses[idx]);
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
  const tests = filterTests(), words = q.split(/[\s'()-]+/).filter(Boolean);
  return state.rows.filter(r => (!q || acRank(r, q, words) >= 0 || catMatch(r, q, words)) && tests.every(t => t(r)));
}
// The search box also finds a whole category or type by name: "bags", "container", "herb bag",
// "potions". Every word must start a word of the item's category or type (a plural matches too).
function catMatch(r, q, words) {
  if (q.length < 3 || !r.cls) return false;
  const cw = `${r.cls} ${r.sub}`.toLowerCase().split(/[\s&'()-]+/).filter(Boolean);
  return words.every(w => cw.some(x => wordMatch(x, w)));
}
// A typed word matches a word that starts with it, or with it minus a plural "s"/"es" ("bags" → "bag").
function wordMatch(x, w) {
  if (x.startsWith(w)) return true;
  if (w.length < 4 || !w.endsWith("s")) return false;
  return x === w.slice(0, -1) || (w.endsWith("es") && x === w.slice(0, -2));
}

// ---------- research filters ----------
const QUALITY_RANK = { POOR: 0, COMMON: 1, UNCOMMON: 2, RARE: 3, EPIC: 4, LEGENDARY: 5, ARTIFACT: 6, HEIRLOOM: 6 };
const FILTER_IDS = ["f-house", "f-class", "f-sub", "f-quality", "f-all", "f-pmin", "f-pmax", "f-qmin", "f-qmax", "f-lmin", "f-cmin", "f-cmax", "f-spread", "f-flip"];
const PRESETS = {
  flip: { "f-flip": true },
  rising: { "f-cmin": 5, "f-qmin": 3 },
  falling: { "f-cmax": -5, "f-qmin": 3 },
  thin: { "f-qmax": 3 },
  big: { "f-pmin": "50g" },
};
const fEl = id => document.getElementById(id);
function fVal(id) { const el = fEl(id); return el.type === "checkbox" ? el.checked : el.value.trim(); }
function fNum(id) { const v = fVal(id); return v === "" || isNaN(+v) ? null : +v; }

// "1g 50s 20c", "1.5g", "150s", "75c"; a bare number means gold.
function parseMoney(text) {
  const t = String(text).toLowerCase().replace(/,/g, "").trim();
  if (!t) return null;
  if (/^\d+(\.\d+)?$/.test(t)) return Math.round(+t * 10000);
  let total = 0, found = false;
  for (const [, n, u] of t.matchAll(/(\d+(?:\.\d+)?)\s*([gsc])/g)) {
    total += +n * { g: 10000, s: 100, c: 1 }[u]; found = true;
  }
  return found ? Math.round(total) : null;
}

// Each active filter becomes one test on a row. Add new filters (velocity, say) here and in FILTER_IDS.
function filterTests() {
  const tests = [];
  const house = fVal("f-house"), hi = house === "any" ? null : +house;
  // Only the houses shown in the table count: an item listed only in a hidden house drops out.
  const vis = priceHouses().map(h => h.idx);
  const listed = r => vis.filter(i => r.per[i]);
  tests.push(r => listed(r).length > 0);
  const price = r => hi != null ? r.per[hi]?.[state.metric] : Math.min(...listed(r).map(i => r.per[i][state.metric]));
  const qty = r => hi != null ? r.per[hi]?.[3] : listed(r).reduce((s, i) => s + r.per[i][3], 0);
  const lists = r => hi != null ? r.per[hi]?.[4] : listed(r).reduce((s, i) => s + r.per[i][4], 0);
  if (hi != null) tests.push(r => !!r.per[hi]);
  if (fVal("f-all")) tests.push(r => vis.every(i => r.per[i]));
  const cls = fVal("f-class"), sub = fVal("f-sub"), qual = fNum("f-quality");
  if (cls) tests.push(r => r.cls === cls);
  if (sub) tests.push(r => r.sub === sub);
  if (qual != null) tests.push(r => (QUALITY_RANK[r.quality] ?? 1) >= qual);
  const pmin = parseMoney(fVal("f-pmin")), pmax = parseMoney(fVal("f-pmax"));
  if (pmin != null) tests.push(r => price(r) >= pmin);
  if (pmax != null) tests.push(r => price(r) <= pmax);
  const qmin = fNum("f-qmin"), qmax = fNum("f-qmax"), lmin = fNum("f-lmin");
  if (qmin != null) tests.push(r => (qty(r) ?? -1) >= qmin);
  if (qmax != null) tests.push(r => qty(r) != null && qty(r) <= qmax);
  if (lmin != null) tests.push(r => (lists(r) ?? -1) >= lmin);
  const cmin = fNum("f-cmin"), cmax = fNum("f-cmax");
  if (cmin != null || cmax != null) {
    const ok = c => c != null && (cmin == null || c >= cmin) && (cmax == null || c <= cmax);
    tests.push(r => hi != null ? ok(r.chg[hi]) : vis.some(i => ok(r.chg[i])));
  }
  const spread = fNum("f-spread");
  if (spread != null) tests.push(r => (tradeSpread(r) ?? -1) * 100 >= spread);
  // Flippable: a 15%+ gap between houses that can trade with 5+ listed, or a same-house flip
  // (a gear bid well under market value, or a cheap layer of listings) in a house shown.
  if (fVal("f-flip")) {
    const fl = sameHouseFlips(), ids = priceHouses().filter(h => hi == null || h.idx === hi).map(h => h.id);
    tests.push(r => ((tradeSpread(r) ?? -1) >= 0.15 && (qty(r) ?? 0) >= 5) || ids.some(id => fl.get(id)?.has(r.id)));
  }
  return tests;
}
function fillSubtypes() {
  const cls = fVal("f-class"), sel = fEl("f-sub"), keep = sel.value;
  const subs = [...new Set(state.rows.filter(r => !cls || r.cls === cls).map(r => r.sub).filter(Boolean))].sort();
  sel.innerHTML = `<option value="">All</option>` + subs.map(s => `<option>${esc(s)}</option>`).join("");
  sel.value = subs.includes(keep) ? keep : "";
}
function onFiltersChanged() {
  const saved = {};
  for (const id of FILTER_IDS) { const v = fVal(id); if (v !== "" && v !== false && !(id === "f-house" && v === "any")) saved[id] = v; }
  localStorage.setItem("filters", JSON.stringify(saved));
  const n = Object.keys(saved).length;
  fEl("f-active").textContent = n ? `· ${n} active` : "";
  state.shown = 100;
  renderPrices();
}
function setFilters(values) {
  for (const id of FILTER_IDS) {
    const el = fEl(id), v = values[id];
    if (el.type === "checkbox") el.checked = !!v;
    else el.value = v ?? (id === "f-house" ? "any" : "");
    if (id === "f-class") fillSubtypes();
  }
  onFiltersChanged();
}
function initFilters() {
  fillHouseFilter();
  renderPriceHouses();
  const classes = [...new Set(state.rows.map(r => r.cls).filter(Boolean))].sort();
  fEl("f-class").innerHTML = `<option value="">All</option>` + classes.map(c => `<option>${esc(c)}</option>`).join("");
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem("filters") || "{}"); } catch { saved = {}; }
  setFilters(saved);
  for (const id of FILTER_IDS) fEl(id).addEventListener(fEl(id).tagName === "SELECT" || fEl(id).type === "checkbox" ? "change" : "input", () => {
    if (id === "f-class") fillSubtypes();
    onFiltersChanged();
  });
  fEl("f-reset").onclick = () => setFilters({});
  document.querySelectorAll("[data-preset]").forEach(b => b.onclick = () => setFilters(PRESETS[b.dataset.preset]));
}
function fillHouseFilter() {
  const sel = fEl("f-house"), keep = sel.value;
  sel.innerHTML = `<option value="any">Any shown (cheapest)</option>` +
    priceHouses().map(h => `<option value="${h.idx}">${esc(h.name)}</option>`).join("");
  sel.value = [...sel.options].some(o => o.value === keep) ? keep : "any";
}
function renderPriceHouses() {
  const el = document.getElementById("price-scope");
  if (el) el.textContent = state.houses.length === state.allHouses.length ? "all houses" : marketName(state.houses);
}
function renderPrices() {
  const table = document.getElementById("price-table");
  table.tHead.innerHTML = priceHeader();
  const rows = sortRows(filteredRows(), state.sort);
  table.tBodies[0].innerHTML = rows.slice(0, state.shown).map(priceRow).join("") ||
    `<tr><td colspan="${3 + priceHouses().length * PRICE_COLS}" class="dim">${noMatchText()}</td></tr>`;
  document.getElementById("price-count").textContent =
    `${Math.min(rows.length, state.shown).toLocaleString()} of ${rows.length.toLocaleString()}`;
  const more = document.getElementById("more");
  more.hidden = rows.length <= state.shown;
  more.textContent = `Show more (${(rows.length - state.shown).toLocaleString()} left)`;
}
const FILTER_NAMES = { "f-house": "House", "f-class": "Category", "f-sub": "Type", "f-quality": "Quality", "f-all": "Listed in every house",
  "f-pmin": "Price", "f-pmax": "Price", "f-qmin": "Qty", "f-qmax": "Qty", "f-lmin": "Listings", "f-cmin": "24h %", "f-cmax": "24h %",
  "f-spread": "Spread", "f-flip": "Flippable" };
// An empty table says what is hiding the items: the search text, or filters left on from before.
function noMatchText() {
  const q = document.getElementById("search").value.trim();
  const on = FILTER_IDS.filter(id => { const v = fVal(id); return v !== "" && v !== false && !(id === "f-house" && v === "any"); })
    .map(id => FILTER_NAMES[id]).filter((n, i, a) => a.indexOf(n) === i);
  const why = [q && `the search “${esc(q)}”`, on.length && `${on.length === 1 ? "a filter" : `${on.length} filters`} (${esc(on.join(", "))})`].filter(Boolean);
  return why.length ? `No items match ${why.join(" and ")}. <button type="button" class="fk" id="f-clear-all">Clear ${why.length > 1 ? "both" : q ? "search" : "filters"}</button>` : "No items match.";
}
document.getElementById("price-table").addEventListener("click", e => {
  if (!e.target.closest("#f-clear-all")) return;
  document.getElementById("search").value = "";
  setFilters({});
});
// Watchlist: a sidebar on the left that folds to a strip (W toggles it; the choice is saved).
// One price per item: the cheapest of the houses shown, in the Price setting, with that house's 24h change.
function renderWatch() {
  const table = document.getElementById("watch-table");
  const rows = state.rows.filter(r => state.watch.has(r.id)).sort((a, b) => a.name.localeCompare(b.name));
  document.getElementById("watch-count").textContent = rows.length ? String(rows.length) : "";
  table.tHead.innerHTML = `<tr><th></th><th>Item</th><th class="num" title="${esc(state.metric === 1 ? MV_NOTE : state.metric === FAIR ? ENGINE_TIP : METRIC_NAMES[state.metric] + " per unit")}">${esc(METRIC_NAMES[state.metric])}</th><th class="num" title="Change in the last 24 hours, in that house">24h <span class="delta">Δ</span></th></tr>`;
  table.tBodies[0].innerHTML = rows.map(r => {
    const hs = priceHouses().filter(h => r.per[h.idx]);
    const h = hs.sort((a, b) => r.per[a.idx][state.metric] - r.per[b.idx][state.metric])[0];
    const p = h && r.per[h.idx], c = h ? r.chg[h.idx] : null;
    return `<tr data-id="${r.id}" class="${alRingCls(r.id).trim()}"><td class="wl-btns">${starBtn(r.id)}${alBell(r.id, r.name)}</td><td>${itemCell(r)}</td>
      <td class="num" data-v="${p ? p[state.metric] : ""}"${h ? `` : ""} title="${p ? esc(`${h.name}: ${priceTitle(p)}`) : ""}">${p ? `${money(p[state.metric])}<span class="low-sub">${state.metric !== 0 ? `low ${money(p[0])} · ` : ""}${esc(h.name[0])}</span>` : `<span class="dim">–</span>`}</td>
      <td class="num" data-v="${c ?? ""}">${chgText(c)}</td></tr>`;
  }).join("");
  table.hidden = !rows.length;
  alMarks();
}
// The left column holds the Watchlist and the Portfolio; each folds on its own (W and P), and the column
// narrows to a strip of vertical tabs when every panel in it is folded.
function foldLeft() {
  const panels = [...document.querySelectorAll("#left-side > .col-watch")].filter(p => !p.hidden);
  document.getElementById("left-side").classList.toggle("folded", panels.every(p => p.classList.contains("closed")));
}
function setSideOpen(side, toggle, key, open) {
  document.getElementById(side).classList.toggle("closed", !open);
  document.getElementById(toggle).setAttribute("aria-expanded", open);
  localStorage.setItem(key, open ? "1" : "0");
  foldLeft();
}
const setWatchOpen = open => setSideOpen("watch-side", "watch-toggle", "watchOpen", open);
const setPortOpen = open => setSideOpen("port-side", "port-toggle", "portOpen", open);
document.getElementById("watch-toggle").onclick = () => setWatchOpen(document.getElementById("watch-side").classList.contains("closed"));
document.getElementById("port-toggle").onclick = () => setPortOpen(document.getElementById("port-side").classList.contains("closed"));
// Phones start folded (they sit above the table there) unless opened before.
{
  const phone = !!window.matchMedia?.("(max-width: 700px)").matches;
  const saved = k => localStorage.getItem(k) ? localStorage.getItem(k) === "1" : !phone;
  setWatchOpen(saved("watchOpen")); setPortOpen(saved("portOpen"));
}

// ---------- investment considerations ----------
const CALLS = {
  accumulate: { text: "Accumulate", cls: "good", tip: "Well under its post-launch peak and leveling off, with supply falling or a price under Classic's" },
  hold: { text: "Hold", cls: "amber", tip: "Trending up over 14 days" },
  "take-profit": { text: "Take profit", cls: "warn", tip: "Up 40%+ in a week and at least 1.5x Classic's price at the same point" },
  avoid: { text: "Avoid", cls: "bad", tip: "Leveling material still falling" },
  watch: { text: "Watch", cls: "dim", tip: "No clear signal yet, or under 7 days of history" },
};
const GROUP_NAMES = { cooldown: "Cooldown craft", raid: "Raid consumable", endgame: "Endgame mat", avoid: "Leveling mat" };
function pct(v, digits = 0) {
  if (v == null) return `<span class="dim">–</span>`;
  const p = v * 100;
  return `<span class="chg ${p >= 0 ? "up" : "down"}">${p >= 0 ? "+" : ""}${p.toFixed(digits)}%</span>`;
}
function investIdx() {
  const sel = document.getElementById("invest-house");
  const houses = state.invest.houses || [];
  if (!sel.options.length) {
    sel.innerHTML = houses.map((id, i) => {
      const h = state.houses.find(x => x.id === id);
      return h ? `<option value="${i}">${esc(h.name)}</option>` : "";
    }).join("");
    const gsel = document.getElementById("invest-group");
    if (gsel.options.length <= 1) gsel.innerHTML += Object.keys(state.invest.groups || {}).map(g => `<option value="${g}">${esc(GROUP_NAMES[g] || g)}</option>`).join("");
  }
  return sel.value === "" ? 0 : +sel.value;
}
function investItem(id, fallbackName) {
  const r = state.rows.find(x => x.id === +id);
  const info = state.items[id];
  return r || { id: +id, name: info ? info[0] : (fallbackName || `Item ${id}`), quality: info ? info[1] : "COMMON", icon: info ? info[4] : "" };
}
function renderInvest() {
  const tbody = document.querySelector("#invest-table tbody");
  const inv = state.invest;
  if (!inv) {
    tbody.innerHTML = `<tr><td colspan="10" class="dim">Investment signals appear after the next hourly update.</td></tr>`;
    return;
  }
  const i = investIdx();
  const group = document.getElementById("invest-group").value;
  const order = { accumulate: 0, hold: 1, "take-profit": 2, watch: 3, avoid: 4 };
  const rows = Object.entries(inv.items).filter(([, it]) => !group || it.group === group).map(([id, it]) => ({ id, it, s: it.s[i] }))
    .sort((a, b) => (order[a.s?.label] ?? 5) - (order[b.s?.label] ?? 5) || (b.s?.slope ?? -1) - (a.s?.slope ?? -1));
  tbody.innerHTML = rows.map(({ id, it, s }) => {
    const r = investItem(id, it.name);
    const call = s ? CALLS[s.label] : null;
    const cp = it.cnow || (it.cp || [])[0];
    const vsc = s?.vsc == null ? `<span class="dim">–</span>`
      : `<span title="Classic on day ${cp ? cp[0] : "?"} after launch: ${cp ? moneyText(cp[1]) : "?"}${cp && cp[2] === "write-up" ? " (from write-ups)" : ""}">${s.vsc.toFixed(2)}×${cp && cp[2] === "write-up" ? "<sup>*</sup>" : ""}</span>`;
    const cells = s ? `<td class="num">${money(s.now)}</td><td class="num">${pct(s.c7)}</td><td class="num hide-sm">${pct(s.c30)}</td>
      <td class="num hide-sm">${pct(s.peak)}</td><td class="num hide-sm">${pct(s.slope, 1)}</td><td class="num hide-sm">${pct(s.supply)}</td><td class="num hide-sm">${vsc}</td>
      <td><span class="call ${call.cls}" title="${esc(call.tip)}">${call.text}</span> <span class="dim conf" title="Confidence">${esc(s.conf[0].toUpperCase())}</span></td>`
      : `<td class="num dim" colspan="10">Not listed in this house recently</td>`;
    return `<tr data-id="${id}" title="${esc(it.note)}"><td>${itemCell(r)}</td><td class="dim hide-sm">${esc(GROUP_NAMES[it.group] || it.group)}</td>${cells}</tr>`;
  }).join("") || `<tr><td colspan="10" class="dim">No items in this group.</td></tr>`;

  // Market value is the cheapest 15% of units, so it also "rises" when cheap listings expire
  // unsold. Sales from the velocity data separate real demand from thin, expiring markets.
  const allRisers = Object.entries(inv.risers || {}).map(([id, x]) => ({ id, s: x.s[i] })).filter(x => x.s && x.s.days >= 14 && x.s.slope >= 0.01);
  const thin = allRisers.filter(x => x.s.dem?.kind === "thin");
  const risers = allRisers.slice().sort((a, b) => (a.s.dem?.kind === "thin") - (b.s.dem?.kind === "thin") || b.s.slope - a.s.slope);
  const unchecked = allRisers.filter(x => !x.s.dem).length;
  document.getElementById("riser-note").textContent =
    (thin.length ? `${thin.length} labelled Thin: few sales, or more listings expiring than selling, so the rise may not be real demand. ` : "") +
    (unchecked ? `${unchecked} not checked yet: sales data needs a day of hourly snapshots.` : "");
  const demCell = d => !d ? `<span class="dim" title="Needs a day of hourly snapshots">–</span>`
    : (d.kind === "real" ? `<span class="call good" title="Sells steadily: at least 2 a day, and most listings that leave are bought">Real</span>`
    : `<span class="call bad" title="${d.expired != null && d.expired > (d.through ?? 0) ? "More listings expired than sold: the rise is likely cheap listings running out" : "Few sales: the price can move without real demand"}">Thin</span>`) + seedTag(d.src);
  document.querySelector("#riser-table tbody").innerHTML = risers.map(({ id, s }) => `
    <tr data-id="${id}"><td>${itemCell(investItem(id))}</td><td class="num">${money(s.now)}</td><td class="num">${pct(s.c7)}</td>
      <td class="num hide-sm">${pct(s.c30)}</td><td class="num">${pct(s.slope, 1)}</td><td class="num hide-sm">${Math.round(s.up * 100)}%</td>
      <td class="num hide-sm">${s.qty.toLocaleString()}</td>
      <td class="num">${s.dem ? s.dem.sold.toLocaleString() : `<span class="dim">–</span>`}</td>
      <td class="num hide-sm">${s.dem?.through != null ? Math.round(s.dem.through * 100) + "%" : `<span class="dim">–</span>`}</td>
      <td>${demCell(s.dem)}</td></tr>`).join("") ||
    `<tr><td colspan="10" class="dim">None in this house yet. Needs 14 days of history with prices rising most days.</td></tr>`;

  const counts = {};
  for (const { s } of rows) if (s) counts[s.label] = (counts[s.label] || 0) + 1;
  const today = new Date().toISOString().slice(0, 10);
  const evs = inv.events || [];
  const next = evs.find(e => e.date >= today), last = [...evs].reverse().find(e => e.date < today);
  document.getElementById("invest-strip").innerHTML =
    Object.keys(CALLS).map(k => `<span><span class="call ${CALLS[k].cls}">${CALLS[k].text}</span> ${counts[k] || 0}</span>`).join("") +
    `<span class="dim">${next ? `NEXT: ${esc(next.name)} ${esc(next.date)}` : "NEXT CONTENT DATE: NOT ANNOUNCED"}${last ? ` · LAST: ${esc(last.name)} ${esc(last.date)}` : ""}</span>`;
  document.getElementById("invest-asof").textContent = inv.updated ? `research ${inv.updated}` : "";
  document.getElementById("invest-about").innerHTML = `
    <ul class="note">${Object.entries(CALLS).map(([, c]) => `<li><b>${c.text}:</b> ${esc(c.tip)}.</li>`).join("")}
      <li><b>Demand:</b> from hourly snapshots, listings that left the house are split into sold, expired and cancelled. <b>Real</b> = at least 2 sold a day and 30%+ of leaving listings bought, with more sold than expired. <b>Thin</b> = anything less. A rise on a thin market is often cheap listings expiring, not buyers, so it never gets a Hold call.</li>
      <li><b>Confidence</b> (H, M, L) rises with 21+ days of history, 50+ units listed, a Classic reference price, a call that matches the research, and real demand.</li>
      <li><b>vs Classic:</b> this price divided by Classic's price at the same point after launch (EU, published estimates). Under 1 means cheaper than Classic was. * = from write-ups, not a scraped price series.</li>
      <li><b>Same point after launch</b> (item detail): Classic's price on the same day after its launch (one point a day from Warcraft Maps' price outlook, kept as Forever moves on), and this same item's retail price after the Dragonflight, The War Within and Midnight launches. The "Same point after launch" chart draws all of them by days since each launch, against their first week, with a toggle per line.</li>
      <li><b>Groups:</b> ${Object.entries(inv.groups || {}).map(([g, t]) => `${esc(GROUP_NAMES[g] || g)}: ${esc(t)}`).join(" ")}</li></ul>
    <p class="note">Sources: ${(inv.sources || []).map(x => `<a href="${esc(x.url)}" rel="noopener" target="_blank">${esc(x.name)}</a>`).join(" · ")}</p>`;
}

// ---------- faction gaps ----------
// Horde and Alliance can't trade with each other: every route runs through neutral Blackwater.
const canTrade = (a, b) => a !== b && (a.name === "Blackwater" || b.name === "Blackwater");
// Route: "horde" = Horde ↔ Blackwater, "alliance" = Alliance ↔ Blackwater, "all" = either.
const routeHouses = route => state.houses.filter(h => route === "all" || h.name === "Blackwater" || h.name.toLowerCase() === route);
// Sell-side liquidity (collector/liquidity.py), same formula as the Invest strategy:
//   units per day         = min(share × sell-house sold per day, units listed at the buy house)
//   expected profit / day = profit per unit after cut × units per day × sell-house sell-through
//   illiquid              = sell-through under min_through, or the sell house sells under min_sold_day a day
// Fewer than 3 sales seen in a house: no per-day figure ("too few sales yet"), treated as illiquid
// and kept out of rankings. liquidity.json marks these [null, null, "few", sales seen].
const MIN_SALES = 3;
const FEW_TIP = n => `Only ${n} sale${n === 1 ? "" : "s"} seen here so far. We give a per-day figure from ${MIN_SALES} sales on, since one sale in a few hours of tracking would read as several a day.`;
const fewCell = (n, cls = "num dim") => `<td class="${cls}" title="${esc(FEW_TIP(n))}">too few</td>`;
function liqOf(r, h) {
  const L = state.liq;
  if (!L) return null;
  const i = L.houses.indexOf(h.id);
  return i < 0 ? null : (L.items[r.id] || [])[i] || null;   // [sold per day, sell-through, source]
}
function scoreRoute(g) {
  const L = state.liq, c = liqOf(g.r, g.s), have = g.r.per[g.b.idx]?.[3] || 0;
  g.soldDay = c ? c[0] : null;
  g.through = c ? c[1] : null;
  g.liqSrc = c ? c[2] : null; g.fewN = c?.[2] === "few" ? c[3] : null;
  g.unitsDay = c && c[0] != null ? Math.min((L.share ?? 0.1) * c[0], have) : 0;
  g.perDay = g.profit * g.unitsDay * (g.through ?? 0);
  g.illiquid = !c || g.through == null || g.through < (L?.min_through ?? 0.5) || c[0] < (L?.min_sold_day ?? 100);
  return g;
}
const ownHoursText = h => { const L = state.liq, n = L?.own_hours?.[L.houses.indexOf(h.id)]; return n ? `${n} scanned hours` : "our scans"; };
function liqCells(g) {
  const tt = ` title="${g.liqSrc && g.liqSrc !== "own" ? "From WoWAuctions (this house, last 7 days) until our own tracking has 72 h" : `7-day average from ${ownHoursText(g.s)} in ${esc(g.s.name)}`}"`;
  if (g.liqSrc === "few") return fewCell(g.fewN) + `<td class="num dim">–</td>`;
  return `<td class="num"${tt}>${g.soldDay == null ? `<span class="dim">–</span>` : num1(g.soldDay)}</td>
    <td class="num">${g.through == null ? `<span class="dim">–</span>` : Math.round(g.through * 100) + "%"}</td>`;
}
// F3: units actually recorded sold in the sell house in its last scanned hour and the 24 hours up to
// it (liquidity.json "recent"), not averages. Sell-through stays the 7-day figure.
function recentCells(g) {
  const L = state.liq, i = L ? L.houses.indexOf(g.s.id) : -1, R = L?.recent, last = R?.hours?.[i];
  const thru = `<td class="num"${g.liqSrc === "own" ? ` title="7-day figure from ${ownHoursText(g.s)}"` : ""}>${g.through == null ? `<span class="dim">–</span>` : Math.round(g.through * 100) + "%"}</td>`;
  if (last == null) return `<td class="num dim" title="No recent scan of ${esc(g.s.name)}">–</td><td class="num dim">–</td>${thru}`;
  const [h1, d1] = R.items?.[g.r.id]?.[i] || [0, 0];
  const at = new Date(last * 3600000).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  const avg = g.soldDay != null ? ` 7-day average: ${num1(g.soldDay).replace(/<[^>]+>/g, "")} a day.` : "";
  return `<td class="num${h1 ? "" : " dim"}" title="${esc(`Units recorded sold in ${g.s.name} in the hour up to the ${at} scan`)}">${h1.toLocaleString()}</td>
    <td class="num${d1 ? "" : " dim"}" title="${esc(`Units recorded sold in ${g.s.name} in the 24 hours up to the ${at} scan (${R.scanned[i]} of 24 hours scanned).${avg}`)}">${d1.toLocaleString()}</td>${thru}`;
}
const illiquidTag = g => g.illiquid ? ` <span class="call bad" title="${esc(illiquidWhy(g))}">Illiquid</span>` : "";
function illiquidWhy(g) {
  const L = state.liq;
  if (g.liqSrc === "few") return `Too few sales yet in ${g.s.name}. ${FEW_TIP(g.fewN)}`;
  if (g.soldDay == null) return `No sales data for ${g.s.name} yet, so there's no telling how fast it sells.`;
  return `Sells ${num1(g.soldDay).replace(/<[^>]+>/g, "")} a day in ${g.s.name} with ${g.through == null ? "unknown" : Math.round(g.through * 100) + "%"} sell-through. Illiquid below ${L?.min_sold_day ?? 100} a day or ${Math.round((L?.min_through ?? 0.5) * 100)}% sell-through.`;
}
// How many to buy in the source house: its listings from the cheapest up while each still makes a
// profit at the sell price (lowest buyout or market value, per Sell at) after its cut. Capped by what the sell house can take:
// no more than it has listed right now (more would double its supply), and no more than 3 days
// of its sales when we know them. g.qty units for g.cost, making g.total; g.profitable before the cap.
const ABSORB_DAYS = 3;
function buyPlan(g) {
  const lad = state.gapLad?.items?.[g.r.id]?.[g.b.id];
  if (!lad) return g;
  const listedThere = g.r.per[g.s.idx]?.[3] || 0;
  let cap = listedThere, capWhy = `${g.s.name} has ${listedThere.toLocaleString()} listed`;
  if (g.soldDay != null && Math.ceil(g.soldDay * ABSORB_DAYS) < cap) {
    cap = Math.max(1, Math.ceil(g.soldDay * ABSORB_DAYS));
    capWhy = `${g.s.name} sells about ${Math.round(g.soldDay).toLocaleString()} a day: ${ABSORB_DAYS} days' worth`;
  }
  let profitable = 0, qty = 0, cost = 0, total = 0;
  for (const [p, u] of lad) {
    if (p >= g.sell) break;
    profitable += u;
    const take = Math.min(u, cap - qty);
    if (take > 0) { qty += take; cost += take * p; total += take * (g.sell - p); }
  }
  return Object.assign(g, { qty, cost, total, profitable, capWhy });
}
// Sell price on Faction gaps: "low" = the sell house's lowest buyout (what you'd undercut; the default,
// since market value leans on last week's sale average), or "mkt" = its market value.
const gapSellAt = () => document.getElementById("gap-sellat")?.value || "low";
// F4 filters: the Prices filters, on the house you buy from (g.b). Off for the side panel.
const GAP_FILTER_IDS = ["g-class", "g-sub", "g-quality", "g-pmin", "g-pmax", "g-qmin", "g-qmax", "g-lmin", "g-cmin", "g-cmax", "g-margin",
  "g-mmax", "g-smin", "g-smax", "g-tmin", "g-tmax", "g-emin", "g-emax", "g-dmin", "g-dmax", "g-omin", "g-omax", "g-lasts", "g-days"];
function gapFilterTests() {
  const v = id => fEl(id).value.trim(), n = id => v(id) === "" || isNaN(+v(id)) ? null : +v(id);
  const item = [], route = [];
  const cls = v("g-class"), sub = v("g-sub"), qual = n("g-quality");
  if (cls) item.push(r => r.cls === cls);
  if (sub) item.push(r => r.sub === sub);
  if (qual != null) item.push(r => (QUALITY_RANK[r.quality] ?? 1) >= qual);
  const pmin = parseMoney(v("g-pmin")), pmax = parseMoney(v("g-pmax"));
  if (pmin != null) route.push(g => g.buy >= pmin);
  if (pmax != null) route.push(g => g.buy <= pmax);
  const at = g => g.r.per[g.b.idx];
  const qmin = n("g-qmin"), qmax = n("g-qmax"), lmin = n("g-lmin"), cmin = n("g-cmin"), cmax = n("g-cmax"), mmin = n("g-margin");
  if (qmin != null) route.push(g => at(g)[3] >= qmin);
  if (qmax != null) route.push(g => at(g)[3] <= qmax);
  if (lmin != null) route.push(g => at(g)[4] >= lmin);
  if (cmin != null) route.push(g => g.r.chg[g.b.idx] != null && g.r.chg[g.b.idx] >= cmin);
  if (cmax != null) route.push(g => g.r.chg[g.b.idx] != null && g.r.chg[g.b.idx] <= cmax);
  if (mmin != null) route.push(g => g.margin * 100 >= mmin);
  // Sales in the house you sell to; margin and profits are the route's own.
  const range = (lo, hi, val) => {
    if (lo != null) route.push(g => val(g) != null && val(g) >= lo);
    if (hi != null) route.push(g => val(g) != null && val(g) <= hi);
  };
  range(null, n("g-mmax"), g => g.margin * 100);
  range(n("g-smin"), n("g-smax"), g => g.soldDay);
  range(n("g-tmin"), n("g-tmax"), g => g.through == null ? null : g.through * 100);
  range(parseMoney(v("g-emin")), parseMoney(v("g-emax")), g => g.profit);
  range(parseMoney(v("g-dmin")), parseMoney(v("g-dmax")), g => g.total);
  // How long gaps last (gap_history.json): hours open now, typical length, share of days with a gap.
  range(n("g-omin"), n("g-omax"), g => g.openFor);
  range(n("g-lasts"), null, g => g.typical);
  range(n("g-days"), null, g => g.dayShare == null ? null : g.dayShare * 100);
  return { item: r => item.every(t => t(r)), route: g => route.every(t => t(g)), n: item.length + route.length };
}
function fillGapSubtypes() {
  const cls = fEl("g-class").value, sel = fEl("g-sub"), keep = sel.value;
  const subs = [...new Set(state.rows.filter(r => !cls || r.cls === cls).map(r => r.sub).filter(Boolean))].sort();
  sel.innerHTML = `<option value="">All</option>` + subs.map(x => `<option>${esc(x)}</option>`).join("");
  sel.value = subs.includes(keep) ? keep : "";
}
let gapFiltersReady = false;
function initGapFilters() {
  if (gapFiltersReady || !state.rows?.length) return;
  gapFiltersReady = true;
  const classes = [...new Set(state.rows.map(r => r.cls).filter(Boolean))].sort();
  fEl("g-class").innerHTML = `<option value="">All</option>` + classes.map(c => `<option>${esc(c)}</option>`).join("");
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem("gapFilters") || "{}"); } catch { saved = {}; }
  const set = vals => {
    for (const id of GAP_FILTER_IDS) { fEl(id).value = vals[id] ?? ""; if (id === "g-class") fillGapSubtypes(); }
  };
  set(saved);
  if (Object.keys(saved).length) fEl("gap-filters").open = true;
  for (const id of GAP_FILTER_IDS) fEl(id).addEventListener(fEl(id).tagName === "SELECT" ? "change" : "input", () => {
    if (id === "g-class") fillGapSubtypes();
    renderGaps();
  });
  fEl("g-reset").onclick = () => { set({}); renderGaps(); };
}
function computeGaps(route, minQty, buyId = "any", sellId = "any", filt = null) {
  const at = gapSellAt() === "mkt" ? 1 : 0;
  const houses = routeHouses(route);
  const out = [];
  for (const r of state.rows) {
    if (filt && !filt.item(r)) continue;
    let best = null;
    for (const b of houses) for (const s of houses) {
      if (!canTrade(b, s)) continue;
      if ((buyId !== "any" && String(b.id) !== buyId) || (sellId !== "any" && String(s.id) !== sellId)) continue;
      const pb = r.per[b.idx], ps = r.per[s.idx];
      if (!pb || !ps || ps[3] < minQty) continue;
      const buy = pb[0], sell = ps[at] * (1 - s.cut), profit = sell - buy;
      if (profit <= 0) continue;
      const g = gapHistStats(buyPlan(scoreRoute({ r, b, s, buy, sell, profit, margin: profit / buy })));
      if (filt && !filt.route(g)) continue;
      // Best route for the item: most total profit for its buy qty, then most profit per unit.
      const tot = x => x.total ?? 0;
      if (!best || tot(g) > tot(best) || (tot(g) === tot(best) && g.profit > best.profit)) best = g;
    }
    if (best) out.push(best);
  }
  return out.sort((x, y) => (y.total ?? 0) - (x.total ?? 0) || y.profit - x.profit);
}
// Route direction: "Buy from" and "Sell to" pickers, limited to the tab's houses (and the route).
function fillGapDir() {
  const route = document.getElementById("gap-route").value;
  const hs = routeHouses(route);
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem("gapDir") || "{}"); } catch { saved = {}; }
  // Sell to only offers houses the chosen Buy from house can trade with (Blackwater for Horde or Alliance).
  for (const [id, key] of [["gap-buy", "buy"], ["gap-sell", "sell"]]) {
    const sel = document.getElementById(id), keep = sel.options.length ? sel.value : (saved[key] || "any");
    const buyH = key === "sell" ? hs.find(h => String(h.id) === document.getElementById("gap-buy").value) : null;
    const opts = buyH ? hs.filter(h => canTrade(buyH, h)) : hs;
    sel.innerHTML = `<option value="any">Any house</option>` + opts.map(h => `<option value="${h.id}" title="${esc(houseTitle(h))}">${esc(h.name)}</option>`).join("");
    sel.value = [...sel.options].some(o => o.value === keep) ? keep : "any";
  }
}
// Click a Faction gaps header to sort by it; again to reverse. Picking from Sort clears it.
const GAP_COLS = {
  name: g => g.r.name.toLowerCase(), b: g => g.b.name, buy: g => g.buy, s: g => g.s.name, sell: g => g.sell,
  qty: g => g.qty, cost: g => g.cost, total: g => g.total, each: g => g.profit,
  margin: g => g.margin, why: g => g.why ? GAP_BT[`${g.b.name}>${g.s.name}`]?.[g.why]?.[0] ?? null : null, bdev: g => g.bDev, sdev: g => g.sDev,
  sold: g => g.soldDay, thru: g => g.through,
  open: g => g.openFor, lasts: g => g.typical, days: g => g.dayShare,
};
const GAP_KEYS = ["name", "b", "buy", "s", "sell", "why", "bdev", "sdev", "qty", "cost", "total", "each", "margin", "sold", "thru", "open", "lasts", "days"];
function gapHeads() {
  document.querySelectorAll("#gap-table thead th").forEach((th, i) => {
    const key = GAP_KEYS[i];
    if (!key) return;
    th.dataset.gsort = key;
    th.querySelector(".sort-mark")?.remove();
    th.removeAttribute("aria-sort");
    if (state.gapSort?.key === key) {
      th.setAttribute("aria-sort", state.gapSort.dir > 0 ? "ascending" : "descending");
      th.insertAdjacentHTML("beforeend", `<span class="sort-mark">${state.gapSort.dir > 0 ? " ▲" : " ▼"}</span>`);
    }
  });
}
function buyCells(g) {
  if (g.qty == null) return `<td class="num dim">–</td><td class="num dim hide-sm">–</td><td class="num dim">–${illiquidTag(g)}</td>`;
  const why = `${g.profitable.toLocaleString()} listed in ${g.b.name} under the ${money(g.sell).replace(/<[^>]+>/g, "")} you'd get each in ${g.s.name}. ` +
    (g.qty < g.profitable ? `Capped at ${g.qty.toLocaleString()}: ${g.capWhy}.` : `All of them: ${g.capWhy}.`);
  return `<td class="num" title="${esc(why)}">${g.qty.toLocaleString()}${g.qty < g.profitable ? ` <span class="dim">of ${g.profitable.toLocaleString()}</span>` : ""}</td>
    <td class="num hide-sm">${money(g.cost)}</td><td class="num good" title="${esc(`${moneyText(Math.round(g.total / Math.max(g.qty, 1)))} each on average × ${g.qty.toLocaleString()} units, if they all sell`)}">${money(Math.round(g.total))}${illiquidTag(g)}</td>`;
}
// ---------- how long gaps last (collector/gap_history.py) ----------
// Per item and route, for the Sell at setting: [open_since, at_least, closed, typical, longest,
// hours_open, hours_seen, days_open, days_seen, episodes [[start hour, hours, flags 1 open 2 at least]]].
const NEW_GAP_HOURS = 2;
function gapHistFor(id, b, s) {
  const pair = state.gapHist?.items?.[id]?.[`${b.id}-${s.id}`];
  return pair ? pair[gapSellAt() === "mkt" ? 1 : 0] : null;
}
// The open run is the last episode, flagged 1, its length counted to the latest scan.
const openHours = x => { const e = x?.[9]?.at(-1); return x && x[0] != null && e && e[2] & 1 ? e[1] : null; };
const fmtHours = h => h == null ? "–" : h < 48 ? `${Math.round(h)}h` : `${(h / 24).toFixed(h < 240 ? 1 : 0)}d`;
const hourText = h => new Date(h * 3600 * 1000).toLocaleString([], { weekday: "short", hour: "numeric" });
function gapHistStats(g) {
  const x = gapHistFor(g.r.id, g.b, g.s);
  g.hist = x;
  g.openFor = openHours(x);
  g.atLeast = !!(x && x[1]);
  g.typical = x ? x[3] : null;
  g.dayShare = x && x[8] ? x[7] / x[8] : null;
  return g;
}
function gapHistCells(g) {
  const gh = state.gapHist;
  if (!gh) return `<td class="num dim">…</td><td class="num dim">…</td><td class="num dim hide-sm">…</td>`;
  if (gh.missing) return `<td class="num dim">–</td><td class="num dim">–</td><td class="num dim hide-sm">–</td>`;
  const x = g.hist;
  if (!x) return `<td class="num dim" title="No profitable hour for this route in the stored history yet">new</td><td class="num dim">–</td><td class="num dim hide-sm">–</td>`;
  const open = g.openFor == null
    ? `<td class="num dim" title="Not open at the last hourly scan in the history">–</td>`
    : `<td class="num" title="${esc(g.atLeast ? `Open at every scan since our hourly tracking began (${hourText(x[0])}), so it may have opened earlier` : `Open at every hourly scan since ${hourText(x[0])}`)}">${fmtHours(g.openFor)}${g.atLeast ? "+" : ""}${!g.atLeast && g.openFor <= NEW_GAP_HOURS ? ` <span class="call good">new</span>` : ""}</td>`;
  const willOutlast = g.typical != null && g.openFor != null && g.openFor > g.typical;
  const lasts = x[3] == null
    ? `<td class="num dim" title="${esc(x[9].length ? "None seen to close yet. Longest so far: " + fmtHours(x[4]) + (x[9].some(e => e[2] & 2) ? "+" : "") : "No hourly gaps on this route yet; see Days with gap")}">–</td>`
    : `<td class="num${willOutlast ? " amber" : ""}" title="${esc(`Median of ${x[2]} gap${x[2] === 1 ? "" : "s"} seen open and then close on this route. Longest ${fmtHours(x[4])}. Open ${x[5]} of ${x[6]} scanned hours.${willOutlast ? " This one is already older than usual." : ""}`)}">~${fmtHours(x[3])}</td>`;
  const days = x[8]
    ? `<td class="num hide-sm" title="${esc(`Days with a profitable gap at some point, last ${x[8]} days with prices in both houses (hourly scans, plus daily prices before them)`)}">${x[7]}<span class="dim">/${x[8]}</span></td>`
    : `<td class="num dim hide-sm">–</td>`;
  return open + lasts + days;
}
function gapHistNote() {
  const gh = state.gapHist;
  if (!gh) return "Loading how long gaps last…";
  if (gh.missing) return "How long gaps last isn't published yet; it appears after the next hourly update.";
  const hrs = Math.max(0, ...Object.values(gh.hours || {}));
  const from = Math.min(...Object.values(gh.from || {}).filter(v => v != null));
  return `Open for, Usually lasts and Days with gap use ${hrs} hourly scans since ${isFinite(from) ? hourText(from) : "–"} and daily prices over the last ${gh.days} days.` +
    (hrs < 72 ? ` That's little hourly history, so Usually lasts rests on few gaps and Open for shows + where a gap was already open when tracking began. It firms up by itself as hourly scans build (14 days are kept).` : "");
}
// Item window: each route's open and closed runs, for the Sell at setting.
function renderGapHist(id) {
  const el = document.getElementById("gap-hist");
  if (!el || state.detailId !== id) return;
  const gh = state.gapHist;
  if (!gh || gh.missing) { el.innerHTML = `<p class="note">${esc(gapHistNote())}</p>`; return; }
  const last = gh.hour, hs = state.houses;
  const blocks = [];
  for (const b of hs) for (const s of hs) {
    if (!canTrade(b, s)) continue;
    const x = gapHistFor(id, b, s);
    if (!x) continue;
    const start = Math.max(gh.from?.[b.id] ?? last, last - 14 * 24 + 1), n = last - start + 1;
    const cells = new Array(Math.max(0, n)).fill(0);
    for (const [st, len, f] of x[9]) for (let h = Math.max(st, start); h < st + len && h <= last; h++) cells[h - start] = 1;
    const w = 280, cw = w / Math.max(n, 1);
    const strip = n > 0 ? `<svg class="gap-strip" viewBox="0 0 ${w} 12" preserveAspectRatio="none" role="img" aria-label="Hourly scans, oldest left: filled = gap open">
      <rect class="bg" x="0" y="0" width="${w}" height="12"/>${cells.map((v, i) => v ? `<rect x="${(i * cw).toFixed(2)}" y="0" width="${Math.max(cw - (n < 60 ? 1 : 0), 0.6).toFixed(2)}" height="12"><title>${esc(hourText(start + i))}</title></rect>` : "").join("")}</svg>` : "";
    const openNow = openHours(x) != null ? `open now for <b>${fmtHours(openHours(x))}${x[1] ? "+" : ""}</b>` : "closed now";
    const eps = x[9].slice(-5).reverse().map(([st, len, f]) => `${hourText(st)} · ${fmtHours(len)}${f & 2 ? "+" : ""}${f & 1 ? " (open)" : ""}`).join("<br>");
    blocks.push(`<div class="gh-route"><div class="line"><span>${swatch(b)}${esc(b.name)} → ${swatch(s)}${esc(s.name)}</span><span>${openNow}</span></div>
      ${strip}<div class="gh-axis dim"><span>${esc(hourText(start))}</span><span>now</span></div>
      <div class="line"><span>Usually lasts</span><span>${x[3] == null ? `<span class="dim">none closed yet</span>` : `~${fmtHours(x[3])} <span class="dim">(${x[2]} closed)</span>`}</span></div>
      <div class="line"><span>Longest</span><span>${fmtHours(x[4])}</span></div>
      <div class="line"><span>Hours open</span><span>${x[5]} of ${x[6]} scans</span></div>
      <div class="line"><span>Days with gap</span><span>${x[8] ? `${x[7]} of ${x[8]}` : "–"}</span></div>
      ${eps ? `<details><summary class="dim">Latest gaps</summary><div class="note">${eps}</div></details>` : ""}</div>`);
  }
  el.innerHTML = `<div class="gh-routes">${blocks.join("") || `<p class="note">No profitable hour or day on any route in the stored history.</p>`}</div>` +
    `<p class="note">At the F4 Sell at price (${gapSellAt() === "mkt" ? "market value" : "lowest buyout"}), after the cut. Strip: hourly scans, oldest left, green = open. ${state.gapHist.hours && Math.max(...Object.values(state.gapHist.hours)) < 72 ? "Few hourly scans so far, so lengths firm up over the coming days. " : ""}Days with gap also uses daily prices from before our hourly tracking.</p>`;
}
// ---------- why a faction gap is open (refs.json from collector/signals.py) ----------
// Each side against its own 24h median low, the measure the backtests used. Cross-house backtest on the
// hourly pull, Nov 13 – Dec 12 (project files: cross-house-backtest.md), new gaps 10%+ after the cut, non-gear,
// sold at the sell house's lowest buyout: [share that made money %, median return %].
const GAP_WHY = {
  lone: ["Buy-side snipe", "One cheap listing in the house you buy from: its lowest buyout is 15%+ under its own 24h median low while the rest of its cheap end is near normal."],
  book: ["Buy side fell", "The bottom of the house you buy from fell: its lowest buyout is 15%+ under its own 24h median low, and so are the listings behind it."],
  spike: ["Sell side spiked", "The house you sell to is 15%+ over its own 24h median low, so the gap may close from that side before you sell."],
  steady: ["Steady gap", "Both houses are near their own 24h median low: a standing price difference between them."],
};
const GAP_BT = {
  "Horde>Blackwater":    { lone: [94, 28], book: [92, 35], spike: [71, 25], steady: [92, 26], all: [87, 27] },
  "Alliance>Blackwater": { lone: [94, 34], book: [93, 42], spike: [72, 29], steady: [93, 31], all: [88, 32] },
  "Blackwater>Horde":    { lone: [92, 28], book: [78, 21], spike: [45, -7], steady: [92, 17], all: [70, 16] },
  "Blackwater>Alliance": { lone: [93, 29], book: [78, 20], spike: [46, -6], steady: [89, 16], all: [70, 16] },
};
// Engine check on a faction gap: the engine's fair price in the sell house, after its cut and one deposit, against
// the buy price. Backtest Dec 1 - 12 (new gaps, non-gear, strict sold test): engine agreed 82-88% won, +0.12 to +0.19g
// a unit on every route; disagreed 40-70% won and lost money on every route (BW -> faction 40%, -0.20g).
function gapEngine(g) {
  const base = baseOf(g.r.id), rec = engineRec(base, g.s.id);
  if (!rec || GEAR_CLS.has(g.r.cls)) return g;
  const dep = depositRate(g.s) * (state.vendor?.[String(base)] || 0);
  g.engFair = rec[0];
  g.engNet = (rec[0] * (1 - g.s.cut) - dep - g.buy) / g.buy;
  g.engShock = enginePaused(base, g.s.id);
  g.engAgree = g.engNet >= ENGINE_MIN && !g.engShock;
  return g;
}
function gapWhy(g) {
  const ref = state.refs?.items?.[String(g.r.id)], hs = state.refs?.houses || [];
  const rb = ref?.[hs.indexOf(g.b.id)], rs = ref?.[hs.indexOf(g.s.id)];
  const sellLow = g.r.per[g.s.idx]?.[0];
  g.bDev = rb ? g.buy / rb[0] - 1 : null;
  g.sDev = rs && sellLow ? sellLow / rs[0] - 1 : null;
  g.why = g.bDev != null && g.bDev <= -0.15 ? (rb[1] >= rb[0] * 0.92 ? "lone" : "book")
    : g.sDev != null && g.sDev >= 0.15 ? "spike" : g.bDev != null && g.sDev != null ? "steady" : null;
  g.gearRoute = GEAR_CLS.has(g.r.cls) ? (g.b.name === "Blackwater" ? "bad" : "warn") : null;
  // Sell-side spikes into Horde or Alliance lost money in the backtest (45–46% won).
  g.badSpike = g.why === "spike" && g.s.name !== "Blackwater";
  return g;
}
function gapWhyCells(g) {
  if (!state.refs) return `<td class="dim">…</td><td class="num dim">…</td><td class="num dim">…</td>`;
  const bt = GAP_BT[`${g.b.name}>${g.s.name}`], odds = g.why && bt?.[g.why];
  const cls = !odds ? "dim" : odds[0] >= 85 ? "good" : odds[0] >= 70 ? "amber" : "bad";
  const tip = g.why ? `${GAP_WHY[g.why][1]}${odds ? `\n\nBacktest, ${g.b.name} → ${g.s.name}, Nov 13 – Dec 12: gaps like this made money ${odds[0]}% of the time, median ${odds[1] > 0 ? "+" : ""}${odds[1]}% (every gap on the route: ${bt.all[0]}%, ${bt.all[1] > 0 ? "+" : ""}${bt.all[1]}%). Sold rates there are upper bounds.` : ""}` : "Needs a day of hourly prices in both houses";
  const gear = g.gearRoute ? ` <span class="call ${g.gearRoute}" title="${esc(g.gearRoute === "bad" ? "Gear bought in Blackwater to sell in a faction house lost money in the backtest: 53–58% won, about −0.25g a unit." : "Gear sold into Blackwater won 83–84% in the backtest but made about nothing in gold.")}">Gear</span>` : "";
  const dev = (x, t) => `<td class="num${x == null ? " dim" : ""}" title="${esc(t)}">${x == null ? "–" : `${x > 0 ? "+" : x < 0 ? "−" : ""}${Math.abs(Math.round(x * 100))}%`}</td>`;
  return `<td class="why-open">${g.why ? `<span class="call ${cls}" title="${esc(tip)}">${GAP_WHY[g.why][0]}</span>${odds ? ` <span class="${cls}" title="${esc(tip)}">${odds[0]}%</span>` : ""}` : `<span class="dim" title="${esc(tip)}">–</span>`}${gear}</td>` +
    dev(g.bDev, `Lowest buyout in ${g.b.name} against its 24h median low`) + dev(g.sDev, `Lowest buyout in ${g.s.name} against its 24h median low`);
}
function renderGaps() {
  const route = document.getElementById("gap-route").value;
  const minQty = +document.getElementById("gap-qty").value || 1;
  fillGapDir();
  const buy = document.getElementById("gap-buy").value, sell = document.getElementById("gap-sell").value;
  localStorage.setItem("gapDir", JSON.stringify({ buy, sell }));
  localStorage.setItem("gapSellAt", gapSellAt());
  document.getElementById("gap-sell-head").textContent = gapSellAt() === "mkt" ? "Sell at (market)" : "Sell at (lowest)";
  const sortBy = document.getElementById("gap-sort").value, hideThin = document.getElementById("gap-liquid").checked;
  localStorage.setItem("gapSort", sortBy);
  const col = GAP_COLS[state.gapSort?.key];
  // Total profit: liquid, unspiked routes first, so a big total on a route that barely sells doesn't lead.
  const SORTS = { total: (x, y) => (x.illiquid || !!x.badSpike) - (y.illiquid || !!y.badSpike) || (y.total ?? 0) - (x.total ?? 0) || y.profit - x.profit, each: (x, y) => y.profit - x.profit, margin: (x, y) => y.margin - x.margin };
  const byCol = col && ((x, y) => {
    const a = col(x), b = col(y);
    if (a == null || Number.isNaN(a)) return 1;
    if (b == null || Number.isNaN(b)) return -1;
    return (a < b ? -1 : a > b ? 1 : 0) * state.gapSort.dir;
  });
  initGapFilters();
  const filt = gapFilterTests(), saved = {};
  for (const id of GAP_FILTER_IDS) if (fEl(id).value.trim()) saved[id] = fEl(id).value.trim();
  localStorage.setItem("gapFilters", JSON.stringify(saved));
  fEl("g-active").textContent = filt.n ? `· ${filt.n} active` : "";
  const hideSpikes = document.getElementById("gap-spikes").checked;
  localStorage.setItem("gapHideSpikes", hideSpikes ? "1" : "0");
  const onlyEngine = document.getElementById("gap-engine").checked;
  localStorage.setItem("gapEngine", onlyEngine ? "1" : "0");
  buyWindow(document.getElementById("gap-window"), "gap");
  const out = computeGaps(route, minQty, buy, sell, filt).map(gapWhy).map(gapEngine)
    .filter(g => (!hideThin || !g.illiquid) && (!hideSpikes || !g.badSpike) && (!onlyEngine || g.engAgree !== false)).sort(byCol || SORTS[sortBy] || SORTS.total);
  gapHeads();
  fEl("gap-hist-note").textContent = gapHistNote();
  document.querySelector("#gap-table tbody").innerHTML = out.slice(0, 200).map(g => `
    <tr data-id="${g.r.id}"${g.illiquid || g.badSpike ? ` class="illiquid"` : ""}><td>${itemCell(g.r)}</td>
      <td>${swatch(g.b)}${esc(g.b.name)}</td><td class="num">${money(g.buy)}</td>
      <td>${swatch(g.s)}${esc(g.s.name)}</td><td class="num">${money(g.sell)}${engineTag(g)}</td>${gapWhyCells(g)}${buyCells(g)}
      <td class="num">${money(g.profit)}</td><td class="num">${Math.round(g.margin * 100)}%</td>${liqCells(g)}${gapHistCells(g)}
      <td class="tr-act">${logBtn({ type: "buy", item: g.r.id, house: g.b.id, qty: g.qty || 1, price: g.qty ? Math.round(g.cost / g.qty) : g.buy, strat: "gap",
        note: `Sell in ${g.s.name} at ${moneyText(Math.round(g.sell / (1 - g.s.cut)))}` })}</td></tr>`).join("") ||
    `<tr><td colspan="19" class="dim">${routeHouses(route).length < 2 || !routeHouses(route).some(h => h.name === "Blackwater") ? "Every route goes through Blackwater: turn Blackwater on in Houses above, with Horde or Alliance." : "No profitable gaps right now with these filters."}</td></tr>`;
  // Side panel: most total profit on the Horde route, liquid routes first.
  const side = computeGaps("horde", 5).map(gapWhy).map(gapEngine).filter(g => !g.badSpike && g.engAgree !== false).sort((x, y) => x.illiquid - y.illiquid || (y.total ?? 0) - (x.total ?? 0)).slice(0, 8);
  document.getElementById("side-gaps").innerHTML = side.map(g =>
    `<div class="mini" data-open="${g.r.id}"><span class="name q-${esc(g.r.quality)}">${esc(g.r.name)}</span>
      <span class="val"><span class="dim">${esc(g.b.name[0])}→${esc(g.s.name[0])}</span> ${g.total > 0 ? `+${money(Math.round(g.total))}<span class="dim"> for ${g.qty.toLocaleString()}</span>` : `+${money(g.profit)} <span class="dim">each</span>`} <span class="${g.illiquid ? "dim" : "good"}" title="${esc(g.illiquid ? illiquidWhy(g) : "Sell-through at the sell house")}">${g.through == null ? "?" : Math.round(g.through * 100) + "%"}${g.illiquid ? " ⚠" : ""}</span></span></div>`).join("") ||
    `<div class="empty">No profitable Horde-route gaps right now.</div>`;
  renderSpreads();
}

// ---------- same-house flips (collector/spreads.py) ----------
// under: buy the layer of listings priced 15%+ under market value, relist just under the next listing (never above market).
// bid:   bid on gear with under 2 h left when the next bid is 20%+ under market value, then relist at market.
// dip:   the lowest buyout is 25%+ under its usual (median daily low of the last 7 days): buy that layer, relist at 0.90× usual.
// snipe: the lowest buyout is 15%+ under its 24h median low (collector/signals.py); relist at 0.95× (0.90× at 25%+ off).
// Each row gets a certainty grade, A+ to F, from the hourly backtest (FLIP_CT below) for its signal, house and velocity.
// Every kind pays for the deposits lost relisting: with sell-through t, (1 − t) ÷ t listings fail before one sells,
// each losing a 24-hour deposit (a share of the vendor price). Total profit = profit each after that × units to flip
// (the signal's units, capped by 3 days of sales).
const SPIKE_WEEK = 300;   // 7-day change in tenths of a percent: +30% in a week mostly fell back in the backtest
function depositRate(h) { const d = state.spreads?.deposit || {}; return h.cut >= 0.1 ? (d.neutral ?? 3) : (d.faction ?? 0.6); }
function relistCost(g) {
  // Expected failed listings before a sale, and the deposits they lose, per unit sold.
  const v = state.vendor?.[String(baseOf(g.r.id))];
  if (g.through == null || v == null) return { relists: g.through == null ? null : (1 - Math.max(g.through, 0.01)) / Math.max(g.through, 0.01), dep: null, vendor: v ?? null };
  const t = Math.min(Math.max(g.through, 0.01), 1), relists = (1 - t) / t;
  return { relists, dep: Math.round(depositRate(g.s) * v * relists), vendor: v };
}
const TIME_LEFT = ["under 30 min", "30 min – 2 h", "2 – 12 h", "12 – 48 h"];
const TIME_SHORT = ["<30m", "30m–2h", "2–12h", "12–48h"];
// Older backtest on the hourly pull (flip-backtest-hourly-v2.md), for the signals the listing-length re-run left out:
// [share that made money %, median return %, typical time to sell, note]. null = not measured.
const FLIP_BT = {
  book:  { Horde: [74, 10.2, "9h", "big losers cancelled the gains"], Alliance: [68, 8.8, "10h", "big losers cancelled the gains"] },
  gear:  { Horde: [47, -4.0, "≤3d"], Alliance: [50, -0.6, "≤3d"], Blackwater: [30, null, "≤3d"] },
};
// Listing-length re-run, Nov 13 – Dec 12 2026 (project files: flip-backtest/certainty-table.csv), gear excluded.
// Key "house|strategy|velocity band"; each entry is the most certain way to list it:
// [signals, made money %, sold %, median return %, mean profit a unit (copper), median hours to sell, listing hours, mode].
// Mode "h" holds the relist price on every repost; "f" cuts to 0.99× the lowest listing on each repost but never under
// break-even + 6%, and is only suggested where it was 3+ points more certain than holding.
// Velocity band: units leaving the book a day, slow under 100, mid 100 – 1,000, fast 1,000+; "all" when unknown.
const FLIP_CT = {"Alliance|dip_crates_day1|all":[48,83.3,83.3,6.0,-31,7.0,2,"f"],"Alliance|dip_crates_day2plus|all":[85,85.9,85.9,6.0,7,12.0,8,"f"],"Alliance|dip_day1|all":[2596,66.5,68.0,18.3,79,16.0,24,"h"],"Alliance|dip_day1|fast":[378,70.6,71.2,18.1,-90,13.0,24,"h"],"Alliance|dip_day1|mid":[890,68.9,71.2,18.6,-362,14.0,24,"h"],"Alliance|dip_day1|slow":[1328,63.7,64.8,18.0,422,18.0,24,"h"],"Alliance|dip_day1_rule|all":[1827,68.4,69.3,19.6,194,16.0,24,"h"],"Alliance|dip_day1_rule|fast":[213,81.2,88.7,16.5,67,16.0,24,"f"],"Alliance|dip_day1_rule|mid":[622,72.0,74.4,20.0,73,13.0,24,"h"],"Alliance|dip_day1_rule|slow":[993,64.1,64.8,18.8,296,18.0,24,"h"],"Alliance|dip_day2plus|all":[2286,55.4,48.9,16.1,92,17.0,24,"h"],"Alliance|dip_day2plus|fast":[351,68.1,82.3,5.5,-50,8.0,2,"f"],"Alliance|dip_day2plus|mid":[720,54.0,46.4,13.7,-539,15.5,24,"h"],"Alliance|dip_day2plus|slow":[1223,57.1,51.1,20.2,534,18.0,24,"h"],"Alliance|lone15|all":[12188,83.5,85.7,12.8,29,3.0,24,"h"],"Alliance|lone15|fast":[5150,95.0,96.1,14.1,67,3.0,24,"h"],"Alliance|lone15|mid":[3685,83.0,86.5,12.8,83,3.0,24,"h"],"Alliance|lone15|slow":[3353,66.5,68.9,9.8,-90,3.0,24,"h"],"Alliance|lone15_crates|all":[1780,96.6,96.3,20.6,254,3.0,24,"h"],"Alliance|lone25|all":[5057,87.7,88.2,24.4,188,2.0,24,"h"],"Alliance|lone25|fast":[2107,97.2,97.2,26.5,91,2.0,24,"h"],"Alliance|lone25|mid":[1496,89.0,90.3,24.3,288,2.0,24,"h"],"Alliance|lone25|slow":[1454,72.7,73.0,20.1,224,2.0,24,"h"],"Alliance|lone25_crates|all":[1366,97.1,96.9,30.1,262,3.0,24,"h"],"Blackwater|dip_crates_day1|all":[108,79.6,77.8,6.0,72,11.0,2,"f"],"Blackwater|dip_crates_day2plus|all":[109,66.1,65.1,6.0,-45,9.0,2,"f"],"Blackwater|dip_day1|all":[1899,49.9,60.1,-0.0,-852,16.0,24,"h"],"Blackwater|dip_day1|fast":[234,58.5,68.8,3.7,-129,15.0,24,"h"],"Blackwater|dip_day1|mid":[1178,49.8,61.0,-0.7,-700,16.0,24,"h"],"Blackwater|dip_day1|slow":[487,46.0,53.8,-12.1,-1565,15.0,24,"h"],"Blackwater|dip_day1_rule|all":[1100,51.5,58.9,2.3,-380,15.0,24,"h"],"Blackwater|dip_day1_rule|fast":[90,58.9,63.3,4.8,-76,16.0,24,"h"],"Blackwater|dip_day1_rule|mid":[675,51.4,59.6,2.4,-407,15.5,24,"h"],"Blackwater|dip_day1_rule|slow":[335,49.6,56.4,-0.8,-409,15.0,24,"h"],"Blackwater|dip_day2plus|all":[2068,42.1,46.2,-35.8,-1743,17.0,24,"h"],"Blackwater|dip_day2plus|fast":[202,53.5,57.9,5.2,-258,17.0,24,"h"],"Blackwater|dip_day2plus|mid":[1251,42.0,46.8,-36.5,-836,17.0,24,"h"],"Blackwater|dip_day2plus|slow":[615,38.5,41.1,-51.5,-4074,18.0,24,"h"],"Blackwater|lone15|all":[4888,55.2,79.6,1.0,-654,3.0,24,"h"],"Blackwater|lone15|fast":[1398,65.2,90.0,5.9,-27,2.0,24,"h"],"Blackwater|lone15|mid":[2699,51.4,77.0,0.5,-535,3.0,24,"h"],"Blackwater|lone15|slow":[791,50.6,70.0,0.2,-2168,4.0,24,"h"],"Blackwater|lone15_crates|all":[1058,81.5,83.0,6.0,-9,6.0,2,"f"],"Blackwater|lone25|all":[2537,82.3,84.4,14.8,-85,3.0,24,"h"],"Blackwater|lone25|fast":[802,90.9,92.1,22.6,40,2.0,24,"h"],"Blackwater|lone25|mid":[1343,79.2,81.9,12.4,-124,3.0,24,"h"],"Blackwater|lone25|slow":[392,75.5,77.3,12.3,-208,3.0,24,"h"],"Blackwater|lone25_crates|all":[941,84.8,82.4,14.7,221,7.0,24,"h"],"Horde|dip_crates_day1|all":[56,98.2,96.4,6.0,17,12.0,2,"f"],"Horde|dip_crates_day2plus|all":[80,88.7,87.5,6.0,4,10.0,2,"f"],"Horde|dip_day1|all":[2799,65.8,67.0,18.6,242,17.0,24,"h"],"Horde|dip_day1|fast":[425,72.9,74.1,19.5,-96,13.0,24,"h"],"Horde|dip_day1|mid":[1096,64.5,64.9,18.4,-201,17.0,24,"h"],"Horde|dip_day1|slow":[1278,64.6,66.4,18.6,735,18.0,24,"h"],"Horde|dip_day1_rule|all":[1949,67.9,69.1,20.1,159,18.0,24,"h"],"Horde|dip_day1_rule|fast":[249,78.3,79.1,22.3,83,14.0,24,"h"],"Horde|dip_day1_rule|mid":[820,68.2,67.7,20.3,177,18.0,24,"h"],"Horde|dip_day1_rule|slow":[880,64.8,67.5,18.9,163,20.0,24,"h"],"Horde|dip_day2plus|all":[2371,59.3,53.6,22.1,450,17.0,24,"h"],"Horde|dip_day2plus|fast":[351,60.4,54.7,19.7,-173,18.0,24,"h"],"Horde|dip_day2plus|mid":[979,60.4,53.8,23.3,340,16.0,24,"h"],"Horde|dip_day2plus|slow":[1041,57.8,53.1,21.6,764,17.0,24,"h"],"Horde|lone15|all":[11735,83.0,84.6,12.7,10,3.0,24,"h"],"Horde|lone15|fast":[4804,94.3,95.8,12.8,88,2.0,24,"h"],"Horde|lone15|mid":[3749,81.5,82.7,13.0,167,3.0,24,"h"],"Horde|lone15|slow":[3182,67.8,70.1,10.4,-291,3.0,24,"h"],"Horde|lone15_crates|all":[1499,96.7,96.2,20.3,301,3.0,24,"h"],"Horde|lone25|all":[4757,87.0,87.3,24.0,359,2.0,24,"h"],"Horde|lone25|fast":[1690,96.7,97.2,24.7,144,2.0,24,"h"],"Horde|lone25|mid":[1691,85.7,85.5,25.1,383,2.0,24,"h"],"Horde|lone25|slow":[1376,76.7,77.5,21.8,593,2.0,24,"h"],"Horde|lone25_crates|all":[1124,96.2,95.6,29.5,282,4.0,24,"h"]};
const CT_STRAT = { lone: "lone15", deep: "lone25", dip1: "dip_day1_rule", dip1x: "dip_day1", dip2: "dip_day2plus" };
const CT_CRATE = { lone: "lone15_crates", deep: "lone25_crates", dip1: "dip_crates_day1", dip1x: "dip_crates_day1", dip2: "dip_crates_day2plus" };
const BAND_NAME = { slow: "slow movers (under 100 a day)", mid: "mid movers (100 – 1,000 a day)", fast: "fast movers (1,000+ a day)", all: "all speeds" };
function velBand(d) { return d == null ? "all" : d < 100 ? "slow" : d < 1000 ? "mid" : "fast"; }
// Lower end of the 95% Wilson interval: a win rate from few signals counts for less than the same rate from many.
function wilsonLow(p, n) {
  if (!n) return 0;
  const z = 1.96, d = 1 + z * z / n, c = p + z * z / (2 * n), a = z * Math.sqrt(p * (1 - p) / n + z * z / (4 * n * n));
  return (c - a) / d;
}
// Certainty 0–100: the Wilson low of the backtest win rate, 5 less when the average trade lost gold (big losers),
// and capped under D when the median trade lost. Book dips and gear use the older test, 15 less for its warnings.
function flipCertainty(g) {
  if (g.sig === "bid" || g.sig === "under") return { score: null };
  if (CT_STRAT[g.sig]) {
    const crate = /^Waylaid Crate/.test(g.r.name || "");
    const strat = crate ? CT_CRATE[g.sig] : CT_STRAT[g.sig], band = crate ? "all" : velBand(g.soldDay);
    const ct = FLIP_CT[`${g.s.name}|${strat}|${band}`] || FLIP_CT[`${g.s.name}|${strat}|all`];
    if (!ct) return { score: null };
    const fx = fillAdjust(g.s.name, strat, band);
    const c = fx ? [ct[0], Math.min(100, ct[1] * fx.win), Math.min(100, ct[2] * fx.sold), ct[3] + fx.ret, ...ct.slice(4)] : ct;
    let score = wilsonLow(c[1] / 100, c[0]) * 100;
    if (c[4] < 0) score -= 5;
    if (c[3] <= 0) score = Math.min(score, 44);
    return { score, ct: c, ctRaw: ct, fx, band: FLIP_CT[`${g.s.name}|${strat}|${band}`] ? band : "all", crate };
  }
  const bt = FLIP_BT[g.sig]?.[g.s.name];
  return bt ? { score: Math.max(0, bt[0] - 15), bt } : { score: null };
}
// Expiries in the backtest (collector/flip_fills.py, data/flip_fills.json). The Nov 13 – Dec 12 backtest had no sales, so
// it counted a fill whenever the lowest other listing was at or above your price and units listed fell, and units also
// fall when listings expire. The hourly job re-runs the same signals on our own scans, which record sales and expiries
// apart, and scores each both ways; the grade scales the old made-money and sold rates by new ÷ old for the same house,
// signal and speed band (every band together when that one is thin), and shifts the median return by the difference.
const FX_STRAT = { lone15: "snipe15", lone15_crates: "snipe15", lone25: "snipe25", lone25_crates: "snipe25",
  dip_day1: "dip_day1", dip_day1_rule: "dip_day1", dip_crates_day1: "dip_day1", dip_day2plus: "dip_day2plus", dip_crates_day2plus: "dip_day2plus" };
const FX_MIN = 100;   // signals a re-scored row needs before it changes a grade
function fillAdjust(house, strat, band) {
  const rows = (state.flipFills?.rows || []).filter(r => r.house === house && r.strategy === FX_STRAT[strat]);
  let r = rows.find(x => x.band === band && x.old.n >= FX_MIN);
  if (!r) {
    const n = rows.reduce((a, x) => a + x.old.n, 0);
    if (n < FX_MIN) return null;
    const avg = (side, k) => rows.reduce((a, x) => a + x[side][k] * x[side].n, 0) / n;
    r = { band: "all", old: { n, made_money: avg("old", "made_money"), sold: avg("old", "sold"), median_return: avg("old", "median_return") },
      new: { n, made_money: avg("new", "made_money"), sold: avg("new", "sold"), median_return: avg("new", "median_return") },
      old_fills_without_a_sale: rows.reduce((a, x) => a + x.old_fills_without_a_sale * x.old.n, 0) / n };
  }
  if (!r.old.made_money || !r.old.sold) return null;
  return { win: r.new.made_money / r.old.made_money, sold: r.new.sold / r.old.sold, ret: r.new.median_return - r.old.median_return, row: r };
}
function fillAdjustText(g) {
  const fx = g.fx;
  if (!fx) return "Not yet re-checked against recorded sales, so expiries may count as fills here.";
  const r = fx.row, since = state.flipFills?.since != null ? new Date(state.flipFills.since * 3600000).toLocaleDateString([], { month: "short", day: "numeric" }) : "";
  return `Corrected for expiries: re-run on our own scans since ${since} (${r.old.n.toLocaleString()} signals${r.band === "all" ? ", every speed" : ""}), ${Math.round(r.old_fills_without_a_sale)}% of the old test's fills were hours when nothing sold and listings just ran out or were pulled. Counting only hours with recorded sales took made money from ${Math.round(r.old.made_money)}% to ${Math.round(r.new.made_money)}% and sold from ${Math.round(r.old.sold)}% to ${Math.round(r.new.sold)}%, so the figures above are scaled the same way (unscaled: ${g.ctRaw[1]}% made money, ${g.ctRaw[2]}% sold).`;
}
const GEAR_CLS = new Set(["Weapon", "Armor"]);
const DIP_RULE_CLS = new Set(["Consumable", "Recipe", "Quest"]);
const SIG_NAME = { lone: "Lone snipe", deep: "Lone snipe", book: "Book dip", dip1: "First-day dip", dip1x: "First-day dip", dip2: "Day 2+ dip", gear: "Gear", bid: "Bid", under: "Undercut" };
const SIG_TIP = {
  lone: "Lowest buyout 15%+ under its 24h median low while the rest of the cheapest listings stay near normal. Relist at 0.95× the 24h median.",
  deep: "Lowest buyout 25%+ under its 24h median low while the rest of the cheapest listings stay near normal. Relist at 0.90× the 24h median.",
  book: "Lowest buyout 15%+ under its 24h median low, but the whole bottom of the book fell, not one listing. Won often in the backtest, but big losers cancelled the gains. Relist at 0.95× the 24h median.",
  dip1: "First day 25%+ under its usual (median daily low of the last 7 days): a consumable, recipe or quest item under 1g. Relist at 0.90× usual.",
  dip1x: "First day 25%+ under its usual (median daily low of the last 7 days), outside the consumable, recipe or quest item under 1g rule. Relist at 0.90× usual.",
  dip2: "25%+ under its usual (median daily low of the last 7 days) for a day or more already. Weaker than a dip's first day. Relist at 0.90× usual.",
  gear: "Gear dips and snipes broke even or lost in every house in the backtest.",
  under: "Listings 15%+ under market value, relisted just under the next listing. Not backtested: the backtest measured against the 24h median low.",
};
// Grade from the certainty score, most certain first. U: untested.
const GRADE_STEPS = [["A+", 93], ["A", 88], ["A−", 83], ["B+", 78], ["B", 73], ["B−", 68], ["C+", 63], ["C", 58], ["C−", 53], ["D", 45], ["F", -1]];
const GRADE_RANK = Object.fromEntries([...GRADE_STEPS.map(([k], i) => [k, i]), ["U", GRADE_STEPS.length]]);
const GRADE_TIP = {
  A: "Very likely to make money: 83%+ of backtested trades like it did, even counting how many signals back it",
  B: "Likely: about 68–83% made money in the backtest",
  C: "Better than a coin flip: about 53–68% made money, or wins often but big losers cancel the gains",
  D: "About a coin flip in the backtest",
  F: "Lost more often than not in the backtest",
  U: "Not backtested: undercuts against market value and gear bids",
};
function flipSignal(g) {
  if (g.kind === "bid") return "bid";
  if (g.kind === "under") return "under";
  if (GEAR_CLS.has(g.r.cls)) return "gear";
  if (g.kind === "snipe") return !g.lone ? "book" : g.deep ? "deep" : "lone";
  return !g.first ? "dip2" : DIP_RULE_CLS.has(g.r.cls) && g.usual < 10000 ? "dip1" : "dip1x";
}
// Engine check on a flip (collector/engine.py): does selling at the engine's fair price clear 5%+ after the cut
// and one deposit, at this flip's buy price? Backtest, Dec 1 - 12 (days the engine never saw, strict sold test):
// Horde/Alliance lone snipes the engine agreed with won 94-96%, ones it didn't 65% with a losing average; book dips
// 89-90% vs 46-51%; daily dips 85-90% vs 50-53%. Blackwater: agreed 83-92%, didn't 37-73% (losing on average).
// So agreement lifts the certainty score to at least ENGINE_AGREE and disagreement caps it at ENGINE_DISAGREE.
const ENGINE_AGREE = { lone: 90, deep: 90, book: 85, dip1: 82, dip1x: 82, dip2: 82 };
const ENGINE_DISAGREE = { lone: 50, deep: 50, book: 40, dip1: 40, dip1x: 40, dip2: 40 };
const ENGINE_BW = { agree: 75, disagree: 40 };
const ENGINE_MIN = 0.05;
function engineCheck(g) {
  if (g.kind === "bid" || g.gear) return;
  const base = baseOf(g.r.id), rec = engineRec(base, g.s.id);
  if (!rec) return;
  const dep = depositRate(g.s) * (state.vendor?.[String(base)] || 0);
  g.engFair = rec[0];
  g.engNet = (rec[0] * (1 - g.s.cut) - dep - g.buy) / g.buy;
  g.engShock = enginePaused(base, g.s.id);
  g.engAgree = g.engNet >= ENGINE_MIN && !g.engShock;
  if (g.score == null || !(g.sig in ENGINE_AGREE)) return;
  g.scoreOld = g.score;
  const bw = g.s.cut >= 0.1;
  g.score = g.engAgree ? Math.max(g.score, bw ? ENGINE_BW.agree : ENGINE_AGREE[g.sig])
    : Math.min(g.score, bw ? ENGINE_BW.disagree : ENGINE_DISAGREE[g.sig]);
}
function engineTag(g) {
  if (g.engNet == null) return "";
  const tip = `Engine fair price ${moneyText(g.engFair)}: selling there makes ${Math.round(g.engNet * 100)}% on this buy after the cut and one deposit. ${g.engShock ? `No engine call: ${g.engShock}` : g.engAgree ? "The engine agrees (5%+ needed)." : "The engine disagrees (5%+ needed)."}${g.scoreOld != null ? ` Certainty ${Math.round(g.scoreOld)} before the engine check, ${Math.round(g.score)} after.` : ""}`;
  return ` <span class="call ${g.engAgree ? "good" : "bad"}" title="${esc(tip)}">${g.engAgree ? "✓" : "✗"} engine</span>`;
}
function flipGrade(g) {
  if (g.score == null) return "U";
  return GRADE_STEPS.find(([, min]) => g.score >= min)[0];
}
// Best hours to buy, US Central: F3 lowest buyouts run 1.3–1.8% under their daily average 10 PM – 2 AM;
// F4 gaps opened 2 – 9 AM won most often. Shown as a strip with the current hour marked.
function centralHour() { return +new Date().toLocaleString("en-US", { timeZone: "America/Chicago", hour: "numeric", hourCycle: "h23" }) % 24; }
function buyWindow(el, kind) {
  if (!el) return;
  const h = centralHour(), now = new Date().toLocaleTimeString("en-US", { timeZone: "America/Chicago", hour: "numeric", minute: "2-digit" });
  const [from, to, label] = kind === "gap" ? [2, 9, "2 – 9 AM"] : [22, 2, "10 PM – 2 AM"];
  const inWin = x => from < to ? x >= from && x < to : x >= from || x < to;
  const on = inWin(h), slow = kind === "gap" ? x => x >= 9 && x < 17 : x => x >= 9 && x < 17;
  const text = kind === "gap"
    ? (on ? "Gaps that open now won most often in the backtest (91–93% selling into Blackwater)." : `Gaps that opened 2 – 9 AM won most often in the backtest; 9 AM – 5 PM the least. Now ${now} Central.`)
    : (on ? "Lowest buyouts run 1.3–1.8% under their daily average right now, in all three houses." : `Lowest buyouts run 1.3–1.8% under their daily average then, in all three houses, and are flat 9 AM – 5 PM. Now ${now} Central.`);
  el.className = `buy-window${on ? " on" : ""}`;
  el.innerHTML = `<b>${on ? "Best hours now" : `Best hours: ${label} Central`}</b><span>${text}</span>
    <span class="bw-bar" aria-hidden="true">${Array.from({ length: 24 }, (_, i) => `<i class="${inWin(i) ? "w" : slow(i) ? "f" : ""}${i === h ? " now" : ""}" title="${i}:00 Central"></i>`).join("")}</span>`;
}
function computeSpreads(houses) {
  const S = state.spreads, L = state.liq;
  if (!S?.items) return [];
  if (state.rowByIdOf !== state.rowsAll) { state.rowById = new Map(state.rowsAll.map(r => [r.id, r])); state.rowByIdOf = state.rowsAll; }
  const rowById = state.rowById;
  const share = L?.share ?? 0.1, minThrough = L?.min_through ?? 0.5, minDay = L?.min_sold_day ?? 100;
  const out = [];
  for (const h of houses) {
    const d = S.items[String(h.id)];
    if (!d) continue;
    const add = (key, f) => {
      const id = toId(key), base = baseOf(id);
      const r = rowById.get(id) || rowById.get(base) || investItem(base);
      const c = liqOf({ id: base }, h);
      const g = { r: rowById.get(id) ? r : { ...r, id }, s: h, ...f };
      g.soldDay = c ? c[0] : null; g.through = c ? c[1] : null; g.liqSrc = c ? c[2] : null; g.fewN = c?.[2] === "few" ? c[3] : null;
      g.unitsDay = c && c[0] != null ? Math.min(share * c[0], g.units) : 0;
      Object.assign(g, relistCost(g));
      g.gross = g.profit;
      if (g.dep != null) g.profit = g.gross - g.dep;
      g.perDay = g.dep != null ? g.profit * g.unitsDay : g.profit * g.unitsDay * (g.through ?? 0);
      // Units to flip: the whole layer the signal names, capped by 3 days of this house's sales (as in F4).
      g.qty = g.units; g.capWhy = null;
      if (g.soldDay != null && Math.ceil(g.soldDay * ABSORB_DAYS) < g.qty) {
        g.qty = Math.max(1, Math.ceil(g.soldDay * ABSORB_DAYS));
        g.capWhy = `${h.name} sells about ${Math.round(g.soldDay).toLocaleString()} a day: ${ABSORB_DAYS} days' worth`;
      }
      g.total = g.profit * g.qty;
      g.margin = g.profit / g.buy;
      // Gear sells one piece at a time, so it only needs a sale a day; stacks need min_sold_day.
      g.minDay = g.gear ? 1 : minDay;
      const wk = state.trends?.items?.[String(baseOf(id))]?.[3]?.[(state.trends?.houses || []).indexOf(h.id)];
      g.spiking = g.kind === "under" && wk != null && wk >= SPIKE_WEEK;
      g.weekChg = wk;
      g.loses = g.profit <= 0;
      g.illiquid = !c || g.through == null || g.through < minThrough || c[0] < g.minDay || g.loses || g.spiking;
      g.sig = flipSignal(g); Object.assign(g, flipCertainty(g)); engineCheck(g); g.grade = flipGrade(g);
      out.push(g);
    };
    for (const [key, units, cost, relist, profit, listings, comm] of d.under || [])
      add(key, { kind: "under", units, buy: cost, sell: relist, net: Math.round(relist * (1 - h.cut)), profit, listings, gear: !comm });
    for (const [key, next, buyout, market, profit, bucket, qty] of d.bids || [])
      add(key, { kind: "bid", units: qty, buy: next, sell: market, net: Math.round(market * (1 - h.cut)), profit, buyout, bucket, gear: true });
    // Snipes (collector/signals.py): relist price set by the collector, 0.95× the 24h median (0.90× at 25%+ off).
    for (const [key, units, cost, med, relist, lone, listings] of d.snipes || []) {
      const net = Math.round(relist * (1 - h.cut));
      if (net > cost) add(key, { kind: "snipe", units, buy: cost, sell: relist, net, profit: net - cost, listings, med, lone: !!lone, deep: relist < med * 0.93, gear: false });
    }
    // Dips relist at 0.90× usual, as backtested. Older files carry no first-day flag: treated as day 2+.
    for (const [key, units, cost, usual, off, listings, first] of d.dips || []) {
      const sell = Math.round(usual * 0.9), net = Math.round(sell * (1 - h.cut));
      if (net > cost) add(key, { kind: "dip", units, buy: cost, sell, usual, net, profit: net - cost, listings, off, first: !!first, gear: false });
    }
  }
  return out;
}
function spreadKind(g, short) {
  if (g.kind === "bid") return `<span class="call dim" title="${esc(`Bid ${moneyText(g.buy)} (about 5% over the current bid). ${TIME_LEFT[g.bucket]} left at the last scan.${g.buyout ? ` Buyout ${moneyText(g.buyout)}.` : " No buyout."} Not backtested: no bid history in the hourly pull.`)}">Bid · ${short ? TIME_SHORT[g.bucket] : TIME_LEFT[g.bucket]}</span>`;
  const cls = GRADE_CLS[g.grade[0]];
  const extra = g.kind === "dip" ? ` Now ${Math.round(-g.off * 100)}% under its usual ${moneyText(g.usual)}.` : g.kind === "snipe" ? ` 24h median low ${moneyText(g.med)}.` : "";
  return `<span class="call ${cls}" title="${esc(`${SIG_TIP[g.sig]}${extra} ${g.units.toLocaleString()} units in ${g.listings} listing${g.listings === 1 ? "" : "s"}.`)}">${SIG_NAME[g.sig]} × ${g.units.toLocaleString()}</span>`;
}
const GRADE_CLS = { A: "good", B: "amber", C: "warn", D: "bad", F: "bad", U: "dim" };
function gradeBadge(g) {
  const tip = g.score == null ? GRADE_TIP.U : `Grade ${g.grade}, certainty ${Math.round(g.score)} of 100. ${GRADE_TIP[g.grade[0]]}`;
  return `<span class="grade g-${g.grade[0]}" title="${esc(tip)}">${g.grade}</span>`;
}
function btWhat(g) {
  return `${g.crate ? "Waylaid Crate " : ""}${SIG_NAME[g.sig].toLowerCase()}${g.sig === "deep" ? " (25%+ off)" : ""}s in ${g.s.name}`;
}
function btCell(g) {
  if (g.grade === "U") return `<td class="num dim" title="${esc(GRADE_TIP.U)}">untested</td>`;
  const cls = GRADE_CLS[g.grade[0]];
  if (g.ct) {
    const c = g.ct, med = `${c[3] > 0 ? "+" : ""}${Math.round(c[3] * 10) / 10}%`;
    const tip = `${btWhat(g)}, ${g.crate ? "" : BAND_NAME[g.band] + ", "}backtest Nov 13 – Dec 12: ${c[0].toLocaleString()} signals. Listed as suggested, ${Math.round(c[1] * 10) / 10}% made money and ${Math.round(c[2] * 10) / 10}% sold within 48 hours; median ${med}, sold in about ${c[5]}h. ${c[4] < 0 ? "The average trade lost gold: a few big losers. " : ""}${fillAdjustText(g)}`;
    return `<td class="num ${cls}" title="${esc(tip)}">${Math.round(c[1])}% <span class="dim">${c[3] > 0 ? "+" : ""}${Math.round(c[3])}%</span></td>`;
  }
  const s = g.bt;
  if (!s) return `<td class="num dim" title="Not measured for ${esc(g.s.name)}">–</td>`;
  return `<td class="num ${cls}" title="${esc(`${btWhat(g)}, backtest Nov 13 – Dec 12: ${s[0]}% made money, median ${s[1] == null ? "?" : (s[1] > 0 ? "+" : "") + s[1] + "%"}, sold in about ${s[2]}${s[3] ? `; ${s[3]}` : ""}. Sold rates there are upper bounds.`)}">${s[0]}%${s[1] == null ? "" : ` <span class="dim">${s[1] > 0 ? "+" : ""}${Math.round(s[1])}%</span>`}</td>`;
}
// Suggested listing length (and whether to cut the price on reposts), from the same backtest row.
function listText(g) { return g.ct ? `${g.ct[6]}h${g.ct[7] === "f" ? ", cut on repost" : ""}` : ""; }
function listCell(g) {
  if (!g.ct) return `<td class="dim" title="${esc(g.score == null ? "Not backtested" : "Not in the listing-length backtest")}">–</td>`;
  const c = g.ct, how = c[7] === "f"
    ? `List for ${c[6]} hours. When it expires, repost at 1% under the lowest listing, but never under break-even plus 6% after the cut.`
    : `List for ${c[6]} hours and repost at the same price when it expires.`;
  return `<td class="list-len" title="${esc(`${how} That was the most certain of 2, 8 and 24 hours (holding or cutting the price) for ${btWhat(g)}${g.crate ? "" : ", " + BAND_NAME[g.band]}, after each posting's deposit.`)}">${c[6]}h${c[7] === "f" ? ` <span class="dim">cut</span>` : ""}</td>`;
}
function spreadWhy(g) {
  if (g.loses) return `Loses money once deposits count: ${g.relists == null ? "?" : g.relists.toFixed(1)} listings expected to expire or be pulled per sale, ${moneyText(g.dep)} in deposits against ${moneyText(g.gross)} profit before them.`;
  if (g.spiking) return `Market value is up ${Math.round(g.weekChg / 10)}% in a week. Items that jumped 30%+ in a week mostly gave it back within days, so the relist price may not hold.`;
  if (g.liqSrc === "few") return `Too few sales yet in ${g.s.name}. ${FEW_TIP(g.fewN)}`;
  if (g.soldDay == null) return `No sales data for this item in ${g.s.name} yet, so there's no telling how fast it sells.`;
  return `Sells ${num1(g.soldDay).replace(/<[^>]+>/g, "")} a day in ${g.s.name} with ${g.through == null ? "unknown" : Math.round(g.through * 100) + "%"} sell-through. Illiquid below ${g.minDay} a day or ${Math.round((state.liq?.min_through ?? 0.5) * 100)}% sell-through.`;
}
function fillSpreadHouse() {
  const sel = document.getElementById("spread-house"), keep = sel.value || localStorage.getItem("spreadHouse") || "any";
  sel.innerHTML = `<option value="any">Every house</option>` + state.houses.map(h => `<option value="${h.id}" title="${esc(houseTitle(h))}">${esc(h.name)}</option>`).join("");
  sel.value = [...sel.options].some(o => o.value === keep) ? keep : "any";
}
const SPREAD_SIGNALS = { all: () => true, snipe: g => g.kind === "snipe", dip1: g => g.kind === "dip" && g.first, dip: g => g.kind === "dip" && !g.first, under: g => g.kind === "under", bid: g => g.kind === "bid" };
function renderSpreads() {
  renderEngineBuys();
  const side = document.getElementById("side-flips");
  buyWindow(document.getElementById("flip-window"), "flip");
  if (!state.spreads?.items) {
    side.innerHTML = `<div class="empty">Same-house flips appear after the next hourly update.</div>`;
    document.querySelector("#spread-table tbody").innerHTML = `<tr><td colspan="17" class="dim">Same-house flips appear after the next hourly update.</td></tr>`;
    return;
  }
  const byGrade = (x, y) => GRADE_RANK[x.grade] - GRADE_RANK[y.grade];
  const byScore = (x, y) => (y.score ?? -1) - (x.score ?? -1);
  const rank = (x, y) => x.illiquid - y.illiquid || byGrade(x, y) || y.total - x.total || y.profit - x.profit;
  const top = computeSpreads(state.houses).filter(g => g.grade !== "U" && g.grade[0] <= "B").sort(rank).slice(0, 8);
  side.innerHTML = top.map(g =>
    `<div class="mini" data-open="${g.r.id}"><span class="name q-${esc(g.r.quality)}">${gradeBadge(g)} ${esc(g.r.name)}</span>
      <span class="val"><span class="dim" title="${esc(g.s.name)}">${esc(g.s.name[0])}</span> ${spreadKind(g, true)} ${g.total > 0 ? `+${money(Math.round(g.total))}<span class="dim"> for ${g.qty.toLocaleString()}</span>` : `+${money(g.profit)} <span class="dim">each</span>`} <span class="${g.illiquid ? "dim" : "good"}" title="${esc(g.illiquid ? spreadWhy(g) : "Sell-through in this house")}">${g.through == null ? "?" : Math.round(g.through * 100) + "%"}${g.illiquid ? " ⚠" : ""}</span></span></div>`).join("") ||
    `<div class="empty">No grade A or B flips in these houses right now.</div>`;

  fillSpreadHouse();
  const hid = document.getElementById("spread-house").value, kind = document.getElementById("spread-kind").value;
  const sortBy = document.getElementById("spread-sort").value, hideThin = document.getElementById("spread-liquid").checked;
  const grade = document.getElementById("spread-grade").value;
  localStorage.setItem("spreadHouse", hid);
  localStorage.setItem("spreadOpts", JSON.stringify({ kind, sortBy, hideThin, grade }));
  const SORTS = { total: (x, y) => y.total - x.total || y.profit - x.profit, each: (x, y) => y.profit - x.profit, margin: (x, y) => y.margin - x.margin };
  const okGrade = g => grade === "all" || (g.grade !== "U" && g.grade[0] <= grade);
  const sorter = SORTS[sortBy] || SORTS.total;
  // "Most certain": liquid first, then by certainty score, then total profit; otherwise by grade, then liquid first, then Sort.
  const order = sortBy === "certain" ? (x, y) => x.illiquid - y.illiquid || byScore(x, y) || SORTS.total(x, y) : (x, y) => byGrade(x, y) || x.illiquid - y.illiquid || sorter(x, y);
  const rows = computeSpreads(state.houses.filter(h => hid === "any" || String(h.id) === hid))
    .filter(g => (SPREAD_SIGNALS[kind] || SPREAD_SIGNALS.all)(g) && okGrade(g) && (!hideThin || !g.illiquid)).sort(order);
  document.querySelector("#spread-table tbody").innerHTML = rows.slice(0, 200).map(g => `
    <tr data-id="${g.r.id}"${g.illiquid ? ` class="illiquid"` : ""}><td><span class="item-graded">${gradeBadge(g)}${itemCell(g.r)}</span></td>
      <td>${swatch(g.s)}${esc(g.s.name)}</td><td class="sig">${spreadKind(g)}${engineTag(g)}</td>${btCell(g)}
      <td class="num">${money(g.buy)}</td><td class="num" title="${esc(`${g.units.toLocaleString()} listed at or under the buy price${g.capWhy ? `; capped at ${g.qty.toLocaleString()}: ${g.capWhy}` : ""}`)}">${g.qty.toLocaleString()}${g.capWhy ? ` <span class="dim">of ${g.units.toLocaleString()}</span>` : ""}</td><td class="num" title="${esc(`${moneyText(g.net)} after the ${Math.round(g.s.cut * 100)}% cut`)}">${money(g.sell)}</td>${listCell(g)}
      <td class="num ${g.total > 0 ? "good" : "dim"}" title="${esc(`${moneyText(g.profit)} each × ${g.qty.toLocaleString()} units, if they all sell${g.capWhy ? `. ${g.units.toLocaleString()} listed; capped at ${g.qty.toLocaleString()}: ${g.capWhy}` : ""}${g.dep == null ? " (no vendor price yet, so no deposits)" : ""}`)}">${g.total > 0 ? money(Math.round(g.total)) : "–"}${g.illiquid ? ` <span class="call bad" title="${esc(spreadWhy(g))}">${g.loses ? "Deposits" : g.spiking ? "Spiking" : "Illiquid"}</span>` : ""}</td>
      <td class="num" title="${esc(`${moneyText(g.gross)} before deposits`)}">${money(g.profit)}</td><td class="num">${Math.round(g.margin * 100)}%</td>${recentCells(g)}
      <td class="num" title="${esc(g.relists == null ? "Needs sell-through" : `Sold by the 3rd listing ${Math.round((1 - Math.pow(1 - Math.min(Math.max(g.through, 0.01), 1), 3)) * 100)}% of the time`)}">${g.relists == null ? `<span class="dim">–</span>` : g.relists.toFixed(1)}</td>
      <td class="num" title="${esc(g.vendor == null ? "No vendor price yet" : `Vendor price ${moneyText(g.vendor)}; ${Math.round(depositRate(g.s) * 100)}% of it per 24-hour listing in ${g.s.name}`)}">${g.dep == null ? `<span class="dim">–</span>` : g.dep ? money(g.dep) : "0"}</td>
      <td class="tr-act">${logBtn({ type: "buy", item: g.r.id, house: g.s.id, qty: g.qty || 1, price: g.buy, strat: "flip", note: `${SIG_NAME[g.sig]} (grade ${g.grade}): relist at ${moneyText(g.sell)}${g.ct ? `, list ${listText(g)}` : ""}` })}</td></tr>`).join("") ||
    `<tr><td colspan="17" class="dim">No flips with these filters right now.${grade !== "all" ? " Lone snipes turn up most often 10 PM – 2 AM Central." : ""}</td></tr>`;
}
// ---------- pricing engine (collector/engine.py) ----------
// engine.json: per item and house [fair, lo24, hi24, f72, lo72, hi72, r72, why72 ([[input index, effect]])] and per house
// buys [item, low, fair, lo24, net, grade, leavePerDay]. Prices are where the item settles: the median of the
// 10th-percentile buyout over the day ending 1 or 3 days from now. The range holds about 6 outcomes in 10.
const ENGINE_TIP = "The pricing engine weighs every signal the dashboard tracks (how far the price sits from its 24-hour and 7-day typical level, momentum, RSI, Bollinger bands, supply against its norm, units leaving per day, volatility, the price in the other houses, the item type's own move, vendor price, quality, item level, hour of day and time since weekly reset) with weights learned from 29 days of hourly prices. Fair price: where the price settles over the next day. In a test on Dec 1 – 12, days it never saw, its forecasts tracked what happened far better than any single indicator (rank correlation 0.62 against 0.46), and when it called a 10%+ rise over 3 days it was right 78% of the time. The range holds about 6 outcomes in 10.";
const ENGINE_BUY_TIP = "Engine buys: the lowest buyout is low enough that selling at the engine's fair price clears 10%+ profit after the AH cut and one 24-hour deposit. Non-gear, 20+ units listed, 20+ units leaving the book a day, 1s or more. Backtest on Dec 1 – 12 (days the engine never saw, strict sold test, 1 unit each): Horde 6,116 trades, 89% won, median +18%, 664g in total; Alliance 90% won, 661g; Blackwater 89% won, 104g. The best old rule (lone snipe 25%) made 72g in Horde. Grade A: even the low end of the engine's range clears a profit (91–93% won). Real fills will be worse: the test can't see other buyers. Items a hotfix just changed (and what's crafted from them) are left out until their listings and price settle. Crates & writs are bought only at grade A (live week Dec 17 – 23: 72% won at any grade, which pulled the rule from 89% in the backtest to 82%). Live week overall, hotfix items aside: 1,472 buys, 82% won, +117g.";
// Price setting "Fair price": the engine's fair price at index FAIR of each house's price array (market value where
// the engine has no forecast: suffix variants, items new this hour).
const FAIR = 10;
function injectFair() {
  for (const r of state.rowsAll || []) {
    const id = baseOf(r.id), fair = !isVariant(r.id) && state.engine?.items?.[String(id)];
    r.per.forEach((p, i) => { if (p) p[FAIR] = (fair && fair[String(state.allHouses[i]?.id)]?.[0]) || p[1]; });
  }
}
// Everything else that reads the engine redraws here when engine.json arrives or changes.
function onEngine() {
  injectFair();
  if (state.view === "craft") renderCraft();
  if (state.detailId != null) renderEnginePanel(state.detailId);
  if (state.view === "prices") renderPrices();
  state.buyCheck && refreshBuyCheck();
}
function engineRec(id, hid) { return state.engine?.items?.[String(id)]?.[String(hid)] || null; }
// Supply shocks (engine.py shocks): a recent hotfix changed this item's supply, or a reagent's. The engine reads
// it from the change on, and makes no buy calls in a house until units listed and price settle there.
// shocks[id] = [since hour, dir, why, source, paused house ids].
function engineShock(id) { return state.engine?.shocks?.[String(id)] || null; }
function shockText(sh) {
  const when = new Date(sh[0] * 3600e3).toLocaleString([], { month: "short", day: "numeric", hour: "numeric" });
  return `${sh[3] === "product" ? "a hotfix changed what it's made from" : "a hotfix changed its supply"} (${sh[2]}), from ${when}`;
}
function enginePaused(id, hid) {
  const sh = engineShock(id);
  return sh && (sh[4] || []).includes(+hid) ? `${shockText(sh)}. Buy calls are paused until listings and price settle.` : null;
}
function engineWhy(list) {
  const L = state.engine?.labels || [];
  return (list || []).map(([f, c]) => `<span class="${c > 0 ? "good" : "bad"}" title="${esc(`Moves the 3-day forecast ${pctTxt(c)}`)}">${c > 0 ? "▲" : "▼"} ${esc(L[f] ?? f)}</span>`).join(" · ");
}
function pctTxt(r) { const p = Math.expm1(r) * 100; return `${p >= 0 ? "+" : ""}${p.toFixed(Math.abs(p) < 10 ? 1 : 0)}%`; }
// Bias self-correction (engine.bias): what was taken off this run's forecasts, per house, in log units.
function engineBiasText() {
  const b = state.engine?.bias;
  if (!b?.on || !b.snaps) return "";
  const parts = [["24", "next day"], ["72", "3 days"]].map(([k, lbl]) => {
    const v = Object.entries(b[k] || {}).filter(([, x]) => x).map(([h, x]) => `${state.allHouses.find(y => String(y.id) === h)?.name || h} ${x > 0 ? "−" : "+"}${(Math.abs(x) * 100).toFixed(1)}%`);
    return v.length ? `${lbl}: ${v.join(", ")}` : "";
  }).filter(Boolean);
  return parts.length ? ` Adjusted for the engine's own misses over the last ${b.snaps} day${b.snaps === 1 ? "" : "s"} (${parts.join("; ")}).` : "";
}
function renderEnginePanel(id) {
  const el = document.getElementById("engine-detail");
  if (!el || state.detailId !== id) return;
  const hs = state.houses.map(h => [h, engineRec(id, h.id)]).filter(([, rec]) => rec);
  if (!hs.length) { el.hidden = true; return; }
  const vend = state.vendor?.[String(baseOf(id))] || 0;
  el.hidden = false;
  el.innerHTML = `<h3 class="panel-head" title="${esc(ENGINE_TIP)}">Pricing engine <span>fair price and forecast · ⓘ</span></h3>
    <div class="scroll"><table class="grid engine-grid"><thead><tr><th>House</th>
      <th class="num" title="Best single guess at tomorrow's settled price: the engine's next-day move at about a third of its strength. The full move is right about direction but overshoots the level (live week Dec 17-23: 5.2% typical error vs 5.8%). Buys and Buy under use the fair price">Tomorrow</th>
      <th class="num" title="Where the price settles over the next day (median 10th-percentile buyout)">Fair price</th><th class="num" title="About 6 in 10 next-day outcomes fell inside this range in testing">Next-day range</th>
      <th class="num" title="Where the engine expects the price to settle 3 days out, and the change from the fair price">In 3 days</th><th class="num">3-day range</th>
      <th class="num" title="Highest buy price that still clears 10% profit selling at the fair price, after the cut and one 24-hour deposit">Buy under</th>
      <th title="The inputs that moved this forecast most (▲ pushed it up, ▼ down)">Why (3 days)</th></tr></thead><tbody>
      ${hs.map(([h, rec]) => {
        const under = Math.floor((rec[0] * (1 - h.cut) - depositRate(h) * vend) / 1.10);
        return `<tr><td>${swatch(h)}${esc(h.name)}</td><td class="num">${rec[8] != null ? money(rec[8]) : `<span class="dim">–</span>`}</td><td class="num">${money(rec[0])}</td><td class="num dim">${money(rec[1])} – ${money(rec[2])}</td>
          <td class="num ${rec[3] > rec[0] * 1.02 ? "good" : rec[3] < rec[0] * 0.98 ? "bad" : ""}">${money(rec[3])} <span class="dim">${pctTxt(Math.log(rec[3] / rec[0]))}</span></td><td class="num dim">${money(rec[4])} – ${money(rec[5])}</td>
          <td class="num">${under > 0 ? money(under) : "–"}</td><td class="why">${engineWhy(rec[7]) || `<span class="dim">no strong signal</span>`}</td></tr>`;
      }).join("")}</tbody></table></div>
    ${(sh => sh ? `<p class="note warn">Reset after a hotfix: ${esc(shockText(sh))}. The engine reads this item only from then on, with wider ranges for a week${(sh[4] || []).length ? `; no buy calls yet in ${esc(sh[4].map(h => state.allHouses.find(x => x.id === h)?.name || h).join(", "))}` : ""}.</p>` : "")(engineShock(baseOf(id)))}
    <p class="note">Settled prices, not the lowest listing: the 10th-percentile buyout over the day ending 1 or 3 days out.${engineBiasText()} Forecast from the ${state.engine.hour ? new Date(state.engine.hour * 3600e3).toLocaleString([], { hour: "numeric", minute: "2-digit", month: "short", day: "numeric" }) : "latest"} scan.</p>`;
}
function renderEngineBuys() {
  const el = document.getElementById("engine-buys");
  if (!el) return;
  if (!state.engine || state.engine.missing || !state.engine.buys) {
    el.innerHTML = `<p class="note">${state.engine?.missing ? "Engine buys appear after the next hourly update." : "Loading engine buys…"}</p>`;
    return;
  }
  const pick = document.getElementById("spread-house")?.value || "any";
  const byId = state.engineRows || (state.engineRows = new Map(state.rowsAll.map(r => [r.id, r])));
  const rows = [];
  for (const h of state.houses.filter(h => pick === "any" || String(h.id) === pick)) {
    for (const [item, low0, fair, lo24, net, grade, leave] of state.engine.buys[String(h.id)] || []) {
      const r = byId.get(item);
      if (!r) continue;
      const vend = state.vendor?.[String(item)] || 0, dep = depositRate(h) * vend;
      const low = r.per[h.idx]?.[0] ?? low0;  // the lowest buyout now, in case it moved since the engine ran
      const under = Math.floor((fair * (1 - h.cut) - dep) / 1.10);
      const profit = Math.round(fair * (1 - h.cut) - dep - low);
      rows.push({ r, h, low, fair, lo24, under, profit, ret: profit / low, grade, leave, gone: low > under });
    }
  }
  rows.sort((a, b) => a.gone - b.gone || (a.grade < b.grade ? -1 : a.grade > b.grade ? 1 : 0) || b.profit - a.profit);
  const live = rows.filter(x => !x.gone);
  el.innerHTML = `<h3 class="panel-head" title="${esc(ENGINE_BUY_TIP)}">Engine buys <span>${live.length} under their buy-under price · ⓘ</span></h3>
    <div class="scroll"><table class="grid" id="engine-table"><thead><tr><th title="A: even the low end of the engine's range clears a profit. B: 10%+ expected profit at the fair price">Item</th><th>House</th>
      <th class="num" title="The lowest buyout now">Buy at</th><th class="num" title="Highest price that still clears 10% profit at the fair price">Buy under</th>
      <th class="num" title="Relist here: where the engine expects the price to settle over the next day">Sell at (fair)</th><th class="num" title="Low end of the engine's next-day range">Low end</th>
      <th class="num" title="Per unit, after the cut and one 24-hour deposit">Profit each</th><th class="num">Return</th>
      <th class="num" title="Units leaving the book a day (sold, cancelled or expired), last 7 days">Leave / day</th><th>Log</th></tr></thead><tbody>
      ${rows.slice(0, state.engineAll ? 300 : 40).map(x => `<tr data-id="${x.r.id}"${x.gone ? ` class="illiquid" title="The lowest buyout has moved above the buy-under price since the engine ran"` : ""}>
        <td><span class="item-graded"><span class="grade g-${x.grade}" title="${esc(x.grade === "A" ? "Grade A: even the low end of the range clears a profit (backtest: 91–93% won)" : "Grade B: 10%+ expected profit at the fair price (backtest: 89–90% won)")}">${x.grade}</span>${itemCell(x.r)}</span></td>
        <td>${swatch(x.h)}${esc(x.h.name)}</td><td class="num">${money(x.low)}</td><td class="num">${money(x.under)}</td><td class="num">${money(x.fair)}</td><td class="num dim">${money(x.lo24)}</td>
        <td class="num ${x.profit > 0 ? "good" : "bad"}">${money(x.profit)}</td><td class="num">${Math.round(x.ret * 100)}%</td><td class="num">${x.leave.toLocaleString()}</td>
        <td class="tr-act">${logBtn({ type: "buy", item: x.r.id, house: x.h.id, qty: 1, price: x.low, strat: "flip", note: `Engine buy (grade ${x.grade}): relist at ${moneyText(x.fair)}` })}</td></tr>`).join("") ||
        `<tr><td colspan="10" class="dim">No engine buys in these houses right now.</td></tr>`}</tbody></table></div>
    ${rows.length > 40 && !state.engineAll ? `<button type="button" class="fk" id="engine-more">Show all ${rows.length}</button>` : ""}`;
  const more = document.getElementById("engine-more");
  if (more) more.onclick = () => { state.engineAll = true; renderEngineBuys(); };
}

// ---------- item detail ----------
async function priceHistory(id) {
  const shard = baseOf(id) % (state.meta.shards || 64);
  const dir = isVariant(id) ? "vhistory" : "history", k = `${dir}/${shard}`;
  if (!state.shards[k]) state.shards[k] = getJSON(`data/${k}.json`).catch(() => ({}));
  return (await state.shards[k])[id] || {};
}
// In-game tooltip text (collector/tooltips.py), loaded on first use: binding, stats, effects, levels, flavour.
let tooltipsP = null;
async function renderTooltip(id, wiki) {
  const el = document.getElementById("item-tip");
  if (!el) return;
  tooltipsP ||= getJSON("data/tooltips.json").catch(() => ({}));
  const tips = await tooltipsP;
  if (state.detailId !== id) return;
  const t = tips[baseOf(id)];
  const lines = t?.l || [];
  const sfx = isVariant(id) ? suffixNote(id) : "";
  const line = ([k, text]) => {
    const cols = String(text).split("\t");
    const inner = cols.length > 1 ? `<span>${esc(cols[0])}</span><span>${esc(cols[1])}</span>` : esc(text);
    return `<div class="tl tl-${esc(k)}${cols.length > 1 ? " two" : ""}">${k === "f" ? `“${inner}”` : inner}</div>`;
  };
  if (!lines.length) {
    el.innerHTML = sfx + `<p class="note">No in-game description in Blizzard's Forever item data for this item yet. <a class="wiki-link" href="${wiki}" target="_blank" rel="noopener noreferrer">See it on Wowhead ↗</a></p>`;
    return;
  }
  el.innerHTML = sfx + lines.map(line).join("") +
    (t.s === "u" ? `<p class="note">Blizzard's Forever item data has no record of this item; levels from Umbral Market for now, full tooltip on a coming update. <a class="wiki-link" href="${wiki}" target="_blank" rel="noopener noreferrer">Full tooltip on Wowhead ↗</a></p>`
      : t.s === "ut" ? `<p class="note">Blizzard's Forever item data has no record of this item; tooltip: <a href="https://umbralmarket.com/forever/item/${baseOf(id)}" target="_blank" rel="noopener">Data by Umbral Market</a>${t.e ? ", read from the WoW Forever game client, so stats can be a few points off" : ""}. <a class="wiki-link" href="${wiki}" target="_blank" rel="noopener noreferrer">Wowhead ↗</a></p>` : "");
}
// Wowhead's WoW Forever database: item pages describe the item as it exists in Forever.
const wikiUrl = id => `https://www.wowhead.com/forever/item=${baseOf(id)}${isVariant(id) ? `?bonus=${bonusOf(id)}` : ""}`;

// keep: a live update redrawing the open window: its scroll and chart zoom stay as they were.
async function openDetail(id, { keep = false } = {}) {
  const dlg = document.getElementById("detail");
  const kept = keep && dlg.open && state.detailId === id ? { top: dlg.scrollTop, range: state.detailRange, preset: state.detailPreset } : null;
  state.detailId = id;
  const raw = state.rows.find(x => x.id === id) || state.rowsAll.find(x => x.id === id);
  if (!raw) return;
  const r = maskRow(raw);
  if (!keep) umamiDo(u => u.track("Item opened", { item: raw.name || String(id), id: String(id), tab: state.view }));
  const info = state.items[baseOf(id)];
  const sub = info ? [info[2], info[3]].filter(Boolean).join(" · ") : "Name not in Blizzard's Forever item data yet";
  const idText = isVariant(id) ? (bonusOf(id) ? `${baseOf(id)} · suffix bonus ${bonusOf(id)}` : `${baseOf(id)} · no suffix`) : id;
  const stats = state.houses.map(h => {
    const p = r.per[h.idx];
    return `<div class="stat"><div class="label"><span title="${esc(houseTitle(h))}">${swatch(h)}${esc(h.name)} <span class="dim">${esc(houseSource(h).split(" · ").slice(0, 2).join(" · "))}</span></span><span class="dim">${Math.round(h.cut * 100)}% cut</span></div>
      ${p ? `<div class="vals"><div title="${esc(MV_NOTE)}"><div class="value-cap dim">Market value <span class="info" aria-hidden="true">ⓘ</span></div><div class="value">${money(p[1])}</div></div>
        <div title="The cheapest single unit listed now"><div class="value-cap dim">Lowest buyout</div><div class="value value-low">${money(p[0])}</div></div></div>` : `<div class="value">Not listed</div>`}
      ${p ? `<dl>${p[5] != null ? `<dt title="Average price of the cheapest 15% of units listed now">Listings value</dt><dd>${money(p[5])}</dd>
        <dt title="Average price paid per unit over the last 7 days, from estimated sales">Sale avg · 7d</dt><dd>${p[6] != null ? `${money(p[6])} <span class="dim">(${p[8] ? "~" : ""}${p[7].toLocaleString()} sold)</span>${seedTag(p[8])}` : `<span class="dim">no sales yet</span>`}</dd>` : ""}
        <dt title="${esc(SALES_RATE_TIP)}">Avg sold / day · 7d</dt><dd class="sales-rate" data-hid="${h.id}" data-per="24"><span class="dim">…</span></dd>
        <dt title="${esc(SALES_RATE_TIP)}">Avg sold / h · 7d</dt><dd class="sales-rate" data-hid="${h.id}" data-per="1"><span class="dim">…</span></dd>
        <dt>Median</dt><dd>${money(p[2])}</dd>
        <dt>Units</dt><dd>${p[3].toLocaleString()}</dd><dt>Listings</dt><dd>${p[4].toLocaleString()}</dd></dl>` : ""}</div>`;
  }).join("");
  const units = r.per.reduce((s, p) => s + (p ? p[3] : 0), 0);
  const wiki = wikiUrl(id);
  const body = document.getElementById("detail-body");
  body.innerHTML = `
    <div class="detail-head"><a class="wiki-icon" href="${wiki}" target="_blank" rel="noopener noreferrer" title="Open ${esc(r.name)} on Wowhead (WoW Forever database)" aria-label="Open ${esc(r.name)} on Wowhead, WoW Forever database, in a new tab">${r.icon ? `<img src="${esc(r.icon)}" alt="">` : `<span class="noicon"></span>`}</a>
      <div><h2 id="detail-title" class="q-${esc(r.quality)}">${esc(r.name)}${r.combined ? ` <span class="dim all-sfx">· all suffixes</span>` : ""}</h2>
        <div class="meta">${idText}${sub ? " · " + esc(sub) : ""} · ${units.toLocaleString()} units in <span class="market-tag-inline" title="${esc(state.houses.map(houseTitle).join("\n"))}">${esc(marketLabel())}</span> · <a class="wiki-link" href="${wiki}" target="_blank" rel="noopener noreferrer">Wowhead ↗</a></div></div>
      <span class="detail-star">${r.combined ? "" : logBtn({ auto: 1, item: id }, "+ Log trade")}${starBtn(id, true)}</span></div>
    ${isVariant(id) ? `<p class="note variant-back">${bonusOf(id) ? "This suffix only." : "Only listings without a suffix."} <a href="#" data-open="${baseOf(id)}">Compare every suffix of ${esc(info?.[0] || "this item")} ›</a></p>`
      : r.combined ? `<p class="note variant-back">Every suffix combined. Prices, search and the side panels list each suffix on its own; pick one below.</p>` : ""}
    <div class="item-tip" id="item-tip" aria-label="In-game tooltip"></div>
    <div class="stat-row">${stats}</div>
    <div class="detail-tabs seg" role="tablist" aria-label="Item view">
      <button class="fk" role="tab" data-dtab="market" aria-selected="${state.detailTab !== "craft"}">Market Data</button>
      <button class="fk" role="tab" data-dtab="craft" aria-selected="${state.detailTab === "craft"}">Crafting <span class="dim" id="dtab-craft-sub"></span></button>
    </div>
    <div id="detail-craft" class="detail-craft"${state.detailTab === "craft" ? "" : " hidden"}><p class="note">Loading recipes…</p></div>
    <div id="detail-market"${state.detailTab === "craft" ? " hidden" : ""}>
    ${investNote(id)}
    <section class="panel detail-wide" id="engine-detail" hidden></section>
    <div class="detail-grid">
      <section class="panel">
        <h3 class="panel-head" title="${esc(MV_NOTE)} Daily points (All range) average that day's hourly values.">Market value and lowest buyout by house <span>hover for values · ⓘ</span></h3>
        <div class="chart-controls">
          <div class="legend" role="group" aria-label="Show houses">${state.houses.map(h => `<button class="toggle" data-series="${h.id}" aria-pressed="${!state.chartHidden.has(String(h.id))}" title="${esc(houseTitle(h))}"><i style="border-color:${HOUSE_STYLE[h.name]?.color}"></i>${esc(h.name)}</button>`).join("")}${classicRef(id).length ? `<button class="toggle" data-series="classic" aria-pressed="${!state.chartHidden.has("classic")}"><i class="classic-key"></i>Classic</button>` : ""}</div>
          <div class="seg" role="group" aria-label="Range">${["1d", "7d", "14d", "All"].map((k, i) => `<button class="fk" data-range="${k}" aria-pressed="${k === chartRangePref()}">${k}</button>`).join("")}</div>
        </div>
        <div class="line-key" aria-label="Line key"><span><svg width="26" height="6" aria-hidden="true"><line x1="0" y1="3" x2="26" y2="3" stroke-width="2" stroke-dasharray="7 5"/></svg>Market value</span><span><svg width="26" height="6" aria-hidden="true"><line x1="0" y1="3" x2="26" y2="3" stroke-width="1.75"/></svg>Lowest buyout</span><span id="bid-key" hidden><svg width="26" height="6" aria-hidden="true"><line x1="0" y1="3" x2="26" y2="3" stroke-width="1.5" stroke-dasharray="1 4" stroke-linecap="round"/></svg>Highest bid</span><span class="dim">Colour = house</span></div>
        <div class="chart-controls pane-controls">
          <div class="legend" role="group" aria-label="Extra panes">
            <button class="toggle" data-pane="volume" aria-pressed="${!!state.chartPanes.volume}" title="Bars under the price lines: units listed at each scan, stacked by house"><i class="vol-key"></i>Volume</button>
<button class="toggle" data-pane="left" aria-pressed="${!!state.chartPanes.left}" title="Bars under the price lines: units that left the auction house each hour in the houses shown, stacked as expired, sold and cancelled. Faint bands are daily averages per hour, for days before hourly counts were kept."><i class="left-key"></i>Left the AH</button>
<button class="toggle" data-pane="low" aria-pressed="${!!state.chartPanes.low}" title="Solid lines: the cheapest single unit listed in each house at each scan. Dashed lines are market value, which blends recent sale prices with the cheapest 15% of listings."><i class="low-key"></i>Lowest buyout</button>
            <button class="toggle" data-pane="bids" id="bid-toggle" hidden aria-pressed="${!!state.chartPanes.bids}" title="Dotted lines with dots: the highest current bid on this item's auctions in each house, each hourly scan. A bid is on one seller's auction (gear only); there are no buy orders."><i class="bid-key"></i>Bids</button>
            <button class="toggle" data-pane="rsi" aria-pressed="${!!state.chartPanes.rsi}" title="Relative Strength Index, 14 points: average gains vs average losses in market value, 0 to 100. Above 70 the price has risen fast (overbought), below 30 it has fallen fast (oversold)"><i class="rsi-key"></i>RSI 14</button>
          </div>
        </div>
        <div class="chart-wrap" id="chart"></div>
        <details class="table-view"><summary>Show as table</summary><div class="scroll" id="chart-table"></div></details>
      </section>
      <section class="panel">
        <h3 class="panel-head" title="${esc(BUY_CHECK_TIP)}">Buy check <span id="buy-check-sub">${r.combined ? "every suffix" : "and your position"}</span></h3>
        <div id="buy-check" class="bc"><p class="note">Loading…</p></div>
      </section>
    </div>
    <section class="panel detail-wide" id="pn-detail" hidden></section>
    <section class="panel detail-wide">
      <h3 class="panel-head" title="Runs of hourly scans when each route made a profit at the F4 Sell at price, after the cut">How long faction gaps last <span>per route · hourly scans</span></h3>
      <div id="gap-hist"><p class="note">Loading…</p></div>
    </section>
    ${launchNote(id)}
    ${isVariant(id) ? "" : variantsPanel(id)}
    <section class="panel detail-wide">
      <h3 class="panel-head">Current listings and bids <span>cheapest first · highest bid first</span></h3>
      <div id="listings"><p class="note">Loading…</p></div>
    </section>
    <section class="panel detail-wide">
      <h3 class="panel-head">Velocity · last 7 days <span>estimated from hourly snapshots</span></h3>
      <div id="velocity"><p class="note">Loading…</p></div>
    </section>
    <section class="panel heat-panel">
        <h3 class="panel-head" ${tipHead("priceAction")}>Price action · hour × day <span>your time zone · ⓘ</span></h3>
        <div class="chart-controls">
          <label class="dim">House <select id="heat-house"></select></label>
          <div class="seg" role="group" aria-label="Measure">
            <button class="fk" data-heat="day" aria-pressed="true">vs day average</button>
            <button class="fk" data-heat="hour" aria-pressed="false">hour over hour</button>
          </div>
        </div>
        <div id="heat"><p class="note">Loading…</p></div>
      </section>
    <section class="panel heat-panel">
        <h3 class="panel-head" ${tipHead("sales")}>Sales · hour × day <span>units sold per hour · your time zone · ⓘ</span></h3>
        <div class="chart-controls">
          <label class="dim">House <select id="vheat-house"></select></label>
        </div>
        <div id="vheat"><p class="note">Loading…</p></div>
      </section>
    </div>`;
  if (!dlg.open) dlg.showModal();  // switching from a base item to one of its suffixes reuses the open window
  body.scrollTop = 0; dlg.scrollTop = kept ? kept.top : 0;
  renderTooltip(id, wiki);
  renderDetailCraft(id);
  renderPatchPanel(id);
  renderEnginePanel(id);
  renderGapHist(id);
  // Opening another item while this one's history loads must not wire this item's chart to that window.
  const token = state.detailToken = (state.detailToken || 0) + 1;
  state.redrawDetail = null;
  const hist = await priceHistory(id);
  if (token !== state.detailToken) return;
  drawLaunchChart(hist, id);
  document.getElementById("velocity").innerHTML = velocityPanel(hist);
  fillSalesRates(hist);
  document.getElementById("listings").innerHTML = listingsPanel(hist, r);
  state.buyCheck = { id, hist, r };
  refreshBuyCheck();
  initItemHeat(hist, r);
  initSalesHeat(hist, r);
  // range: "1d" | "7d" | "14d" | "All", or { t0, t1 } after a drag to zoom. Double-click or Reset zoom
  // goes back to the last range button; a range button clears the zoom.
  // The last range button picked is remembered (localStorage "chartRange"), so every item opens on it.
  let range = kept?.range ?? chartRangePref(), preset = kept?.preset ?? chartRangePref();
  const draw = () => { state.detailRange = range; state.detailPreset = preset; drawChart(hist, range); };
  const press = k => body.querySelectorAll("[data-range]").forEach(x => x.setAttribute("aria-pressed", x.dataset.range === k));
  body.querySelectorAll("[data-range]").forEach(b => b.onclick = () => {
    range = preset = b.dataset.range;
    try { localStorage.setItem("chartRange", range); } catch (e) {}
    press(range);
    draw();
  });
  state.zoomChart = (t0, t1) => {
    if (t0 == null) { range = preset; press(preset); } else { range = { t0, t1 }; press(null); }
    draw();
  };
  state.redrawDetail = draw;  // used by the house toggles (handled in the document click listener)
  if (kept && typeof range === "string") press(range); else if (kept) press(null);
  draw();
  if (kept) dlg.scrollTop = kept.top;  // the panels above may have grown while history loaded
}

// ---------- item window: Crafting view ----------
// Under the house cards, Market Data / Crafting switches the rest of the window. Crafting reuses F5's
// recipe data, columns and settings: "Make it" puts the item's recipe side by side for the houses picked at
// the top right; "Used in" is F5's table for the recipes that use the item, in F5's house.
state.detailTab = "market";  // kept while the page is open, so following a material keeps you on Crafting
function setDetailTab(tab) {
  state.detailTab = tab;
  document.querySelectorAll("#detail-body [data-dtab]").forEach(b => b.setAttribute("aria-selected", b.dataset.dtab === tab));
  document.getElementById("detail-market").hidden = tab === "craft";
  document.getElementById("detail-craft").hidden = tab !== "craft";
  if (tab === "market") state.redrawDetail?.();
}
async function renderDetailCraft(id) {
  const el = document.getElementById("detail-craft"), sub = document.getElementById("dtab-craft-sub");
  const c = await loadCraft();
  if (state.detailId !== id || !el.isConnected) return;
  if (c.missing || !c.recipes) { el.innerHTML = `<p class="note">Recipes appear after the next hourly update.</p>`; return; }
  if (state.ckFor !== id) { state.ckFor = id; state.ckShowAll = false; }
  const base = baseOf(id);
  const makes = Object.entries(c.recipes).filter(([, r]) => r[2] === base);
  const uses = Object.entries(c.recipes).filter(([, r]) => r[4].some(([m]) => m === base));
  sub.textContent = !makes.length && !uses.length ? "none" : [makes.length ? `${makes.length} recipe${makes.length === 1 ? "" : "s"}` : "", uses.length ? `used in ${uses.length}` : ""].filter(Boolean).join(" · ");
  const hsel = document.getElementById("craft-house");
  if (!hsel.options.length) await renderCraft();  // fills F5's house menu
  const hid = hsel.value || String(state.houses[0]?.id);
  const opts = [["skill", "Only recipes I can craft", "Uses the skill typed next to each profession in F5"],
    ["selling", "Only items that sell", "Hides products selling under 1 a day in this house"],
    ["complete", "Hide recipes missing a price", ""]];
  const profs = [...state.profs].map(p => esc(p) + (craftLevel(p) ? ` ${craftLevel(p)}` : "")).join(" · ");
  el.innerHTML = `
    <section class="panel"><h3 class="panel-head" title="Buy every material at today's buyouts (vendor price for thread, vials, flux and the like), craft, and list at the pricing engine's fair price (where the product settles over the next day; 1 copper under the cheapest listing if the engine has none), after the house's cut">Make it <span>${state.houses.length === 1 ? esc(state.houses[0].name) : "houses side by side"} · prices ${c.hour ? timeAgo(c.hour * 3600) : ""}</span></h3>
      ${makes.length ? makes.slice(0, 4).map(([rid, rec]) => craftCompare(rid, rec, base)).join("") : `<p class="note">No recipe makes ${esc(craftName(base))}.</p>`}
    </section>
    <section class="panel"><h3 class="panel-head">Used in <span>${uses.length} recipe${uses.length === 1 ? "" : "s"} · F5 Crafting columns · <a href="#" class="ck-best" data-best-use="${base}" title="Split what you have of this across the recipes that use it">Best use of this ›</a></span></h3>
      ${uses.length ? `<div class="controls ck-controls">
        <label>House <select id="ck-house">${state.houses.map(h => `<option value="${h.id}"${String(h.id) === hid ? " selected" : ""}>${esc(h.name)}</option>`).join("")}</select></label>
        <span class="dim">Professions ${profs ? `<b class="ck-profs">${profs}</b>` : "all"} <a href="#" data-goto-craft>${profs ? "change" : "pick yours"} in F5 ›</a></span>
        ${opts.map(([k, label, tip]) => `<label${tip ? ` title="${esc(tip)}"` : ""}><input type="checkbox" data-ck-opt="${k}"${craftOpt(k) ? " checked" : ""}> ${label}</label>`).join("")}
      </div><div id="ck-used"></div>` : `<p class="note">${esc(craftName(base))} isn't a material in any recipe.</p>`}
    </section>`;
  if (uses.length) renderCraftUses(base, uses);
}
// "Make it": one recipe, a column per house picked at the top right, the best house's column marked.
function craftCompare(rid, rec, base) {
  const c = state.craft, H = state.houses, [, prof, , makes, reagents] = rec;
  const xs = H.map(h => c.calc[h.id]?.[rid]);
  const signed = v => v == null ? "–" : v < 0 ? "−" + money(-v) : money(v);
  const cls = v => v == null ? "" : v > 0 ? "good" : "bad";
  const bi = xs.reduce((b, y, i) => (y?.[2] ?? -Infinity) > (xs[b]?.[2] ?? -Infinity) ? i : b, 0);
  const col = i => H.length > 1 && i === bi && xs[i]?.[2] != null ? " ck-best" : "";
  const vend = new Set(c.vendor || []), craftable = new Set(Object.values(c.recipes).map(r => r[2]));
  const info = state.items[base];
  const listed = m => state.rowsAll.some(r => r.id === m);
  const row = (label, f, tip = "") => `<tr><th scope="row"${tip ? ` title="${esc(tip)}"` : ""}>${label}</th>${xs.map((y, i) => `<td class="num${col(i)}">${y ? f(y) : "–"}</td>`).join("")}</tr>`;
  const mats = reagents.map(([m, n]) => {
    const v = H.map(h => c.reagents[h.id]?.[m]), have = v.filter(z => z != null), lo = Math.min(...have);
    const mi = state.items[m], cell = itemCell({ name: craftName(m), quality: mi?.[1] || "COMMON", icon: mi?.[4] || "" });
    const tags = (vend.has(m) ? ` <span class="tag" title="Bought from a vendor">vendor</span>` : "") +
      (craftable.has(m) ? ` <span class="tag" title="Has its own recipe: open it to compare">craftable</span>` : "");
    return `<tr><th scope="row"><span class="ck-qty">${n}×</span> ${listed(m) ? `<a href="#" data-open="${m}" class="item-link">${cell}</a>` : cell}${tags}</th>
      ${v.map((z, i) => `<td class="num${col(i)}">${z == null ? `<span class="dim">no price</span>` : `${money(z * n)}${H.length > 1 && z === lo && have.length > 1 && have.some(w => w !== lo) ? ` <span class="good" title="Cheapest of the houses shown">◂</span>` : ""}${n !== 1 ? `<div class="dim ck-ea">${moneyText(z)} ea</div>` : ""}`}</td>`).join("")}</tr>`;
  }).join("");
  const best = xs[bi];
  const verdict = best?.[2] == null ? "" : best[2] > 0
    ? (H.length > 1 ? `<b>Best in ${esc(H[bi].name)}</b>: ${money(best[2])} each, buying the materials and selling there.` : `<b>Pays ${money(best[2])} each</b> at today's buyouts.`)
    : `<b>Loses money${H.length > 1 ? " in every house shown" : ""}</b> at today's buyouts: buying it costs less than crafting it.`;
  return `<div class="ck-recipe">
    <div class="ck-prod"><span class="ck-icon">${info?.[4] ? `<img src="${esc(info[4])}" alt="">` : `<span class="noicon"></span>`}</span>
      <div><div class="ck-name q-${esc(info?.[1] || "COMMON")}">${esc(rec[0])}${makes !== 1 ? ` <span class="dim">makes ${makes}</span>` : ""}</div>
      <div class="dim">${esc(prof)} · skill ${craftSkillCell(rid, prof)}</div></div></div>
    <div class="scroll"><table class="grid ck-tab"><thead><tr><th>Materials</th>${H.map((h, i) => `<th class="num${col(i)}">${swatch(h)}${esc(h.name)}</th>`).join("")}</tr></thead><tbody>
      ${mats}
      <tr class="ck-sumrow"><th scope="row">Mats</th>${xs.map((y, i) => `<td class="num${col(i)}">${money(y?.[0])}</td>`).join("")}</tr>
      ${row("Sells for", y => y[1] == null ? `<span class="dim">not listed</span>` : money(y[1]), "At the pricing engine's fair price (1 copper under the cheapest listing if the engine has none), after the house's cut")}
      <tr class="ck-sumrow"><th scope="row">Profit</th>${xs.map((y, i) => `<td class="num${col(i)} ${cls(y?.[2])}">${signed(y?.[2])}</td>`).join("")}</tr>
      ${row("Margin", y => y[2] != null && y[0] ? `${Math.round(y[2] / y[0] * 100)}%` : "–")}
      ${row("Sold/day", (y, ) => y[3] == null ? "–" : `≥ ${num1(y[3])}`, "Units of the product sold per day in that house")}
      ${row("Make", y => y[4] ?? "–", "Up to one day of that house's sales, fewer if buying more materials climbs the order book until a craft stops paying")}
      ${row("Profit if made", y => y[5] ? `<span class="good">${money(y[5])}</span>` : "–")}
    </tbody></table></div>
    ${verdict || H.length > 1 ? `<p class="note">${verdict}${H.length > 1 ? " ◂ marks each material's cheapest house." : ""}</p>` : ""}
  </div>`;
}
// "Used in": F5's table for the recipes that use this item, with F5's professions and checkboxes.
function renderCraftUses(base, uses) {
  const el = document.getElementById("ck-used"); if (!el) return;
  const c = state.craft, hid = document.getElementById("ck-house").value, keep = craftFilter(hid);
  const all = uses.map(([rid, rec]) => ({ rid, rec, x: c.calc[hid]?.[rid] }));
  const mine = state.profs.size ? all.filter(u => state.profs.has(u.rec[1])) : all;
  const rows = mine.filter(keep).sort(craftSort);
  const n = state.ckShowAll ? rows.length : 15;
  el.innerHTML = `<div class="scroll"><table class="grid ck-f5"><thead><tr><th>Recipe</th><th class="num" title="How many of this item one craft takes">Needs</th><th class="hide-sm">Profession</th><th class="num">Skill</th><th class="num">Mats</th><th class="num">Sells for</th><th class="num">Profit</th><th class="num hide-sm">Margin</th><th class="num">Sold/day</th><th class="num">Make</th><th class="num">Profit if made</th></tr></thead>
    <tbody>${rows.slice(0, n).map(r => r.x ? craftRow(r, hid, base) : "").join("") || `<tr><td colspan="11" class="dim">No recipes match${state.profs.size ? " your professions and" : ""} the boxes ticked above.</td></tr>`}</tbody></table></div>
    <p class="note">${rows.length} of ${uses.length} recipes shown${state.profs.size && mine.length < all.length ? `, ${all.length - mine.length} are other professions` : ""}.${rows.length > n ? ` <a href="#" data-ck-all>Show all ${rows.length} ›</a>` : ""}</p>`;
}
document.getElementById("detail").addEventListener("click", e => {
  const t = e.target.closest("[data-dtab], [data-ck-all], [data-goto-craft], [data-best-use]");
  if (!t) return;
  e.preventDefault();
  if (t.dataset.bestUse && typeof openBestUse === "function") return openBestUse(+t.dataset.bestUse);
  if (t.dataset.dtab) return setDetailTab(t.dataset.dtab);
  if (t.hasAttribute("data-ck-all")) { state.ckShowAll = true; return renderDetailCraft(state.detailId); }
  document.getElementById("detail").close();
  document.querySelector('.fk[data-view="craft"]')?.click();
});
document.getElementById("detail").addEventListener("change", e => {
  const t = e.target;
  if (t.id === "ck-house") { const f = document.getElementById("craft-house"); f.value = t.value; renderCraft(); }
  else if (t.dataset.ckOpt) { document.getElementById(`craft-${t.dataset.ckOpt}`).checked = t.checked; renderCraft(); }
  else return;
  renderDetailCraft(state.detailId);
});

// Classic reference points for an item, as chart points on Forever's timeline.
function classicRef(id) {
  const it = state.invest?.items?.[id], launch = state.invest?.launches?.forever;
  if (!it || !launch || !it.cp) return [];
  const t0 = Date.parse(launch + "T12:00:00Z") / 1000;
  return it.cp.map(([day, mkt, source]) => ({ t: t0 + day * 86400, day, mkt, source })).sort((a, b) => a.t - b.t);
}
function foreverDay() {
  const launch = state.invest?.launches?.forever;
  return launch ? Math.floor((Date.now() - Date.parse(launch + "T00:00:00Z")) / 86400000) : null;
}
// "Same point after launch": Classic and Retail lines for the item detail.
function samePeriod(it, id) {
  const day = foreverDay();
  const tag = src => `<span class="src ${src === "write-up" ? "wu" : ""}">${src === "write-up" ? "from write-ups" : esc(src)}</span>`;
  // The Classic price nearest Forever's day (the one "vs Classic" uses), plus how far the daily record goes back.
  const cps = it.cp || [], now = it.cnow, first = cps[0], last = cps[cps.length - 1];
  const classic = !cps.length ? `no same-day Classic price found yet ${tag("write-up")}`
    : (now ? `day ${now[0]}: ${money(now[1])} ${tag(now[2])}` : `no Classic price within a week of day ${day ?? "?"} <span class="dim">(last: day ${last[0]}, ${money(last[1])})</span>`) +
      (cps.length > 1 ? ` <span class="dim">· ${cps.length} days kept, day ${first[0]} to ${last[0]}</span>` : "");
  return `<dl class="same-period">
    <dt>Forever</dt><dd>day ${day ?? "?"} since launch (${esc(state.invest.launches?.forever || "")})</dd>
    <dt>Classic</dt><dd>${classic}</dd>
    <dt>Retail</dt><dd>${retailTable(id, day) || `<span class="dim">No retail price history for this item around the Dragonflight, The War Within or Midnight launches.</span>`}</dd></dl>`;
}
// Real retail prices for this item's group around each expansion launch (Undermine Exchange).
// Retail gold isn't Forever gold, so each row compares an item with its own launch week.
function retailAt(pts, day, tol = 3) {
  let best = null;
  for (const p of pts) if (Math.abs(p[0] - day) <= tol && (!best || Math.abs(p[0] - day) < Math.abs(best[0] - day))) best = p;
  return best;
}
function retailTable(id, day) {
  const data = state.retailLaunches, rows = (data?.series || []).filter(s => s.id === +id && s.pts.length);
  if (!rows.length || day == null) return "";
  const pct = v => v == null ? "–" : `${v >= 0 ? "+" : ""}${Math.round(v * 100)}%`;
  const body = rows.map(s => {
    const week = s.pts.filter(p => p[0] >= 0 && p[0] <= 6);
    const base = week.length ? week.reduce((a, p) => a + p[1], 0) / week.length : null;
    const at = retailAt(s.pts, day);
    const after = s.pts.filter(p => p[0] >= 0);
    const low = after.reduce((m, p) => !m || p[1] < m[1] ? p : m, null);
    const high = after.reduce((m, p) => !m || p[1] > m[1] ? p : m, null);
    const chg = base && at ? at[1] / base - 1 : null;
    return `<tr><td>${esc(s.expansion)}<div class="dim">launched ${esc(s.launch)}</div></td>
      <td class="num">${base ? money(Math.round(base)) : "–"}</td>
      <td class="num">${at ? money(at[1]) : "–"}</td>
      <td class="num"><b>${pct(chg)}</b></td>
      <td class="num">${low && base ? `${pct(low[1] / base - 1)} <span class="dim">day ${low[0]}</span>` : "–"}</td>
      <td class="num">${high && base ? `${pct(high[1] / base - 1)} <span class="dim">day ${high[0]}</span>` : "–"}</td>
      <td>${retailSpark(s.pts, day)}</td></tr>`;
  }).join("");
  return `<table class="grid retail-launch"><caption>This item in retail, from each expansion launch: real daily prices (US region average) ${data.url ? `<a href="${esc(data.url)}" target="_blank" rel="noopener">Undermine Exchange</a>` : ""}</caption>
    <thead><tr><th>Retail launch</th><th class="num">Launch week</th><th class="num">Day ${day}</th><th class="num">Change</th><th class="num">Low, 6 mo</th><th class="num">High, 6 mo</th><th>Day 0 to ${Math.max(60, Math.min(180, day + 30))}</th></tr></thead>
    <tbody>${body}</tbody></table>`;
}
// One-series sparkline of price by day since launch, with a marker at Forever's current day.
function retailSpark(pts, day) {
  const end = Math.max(60, Math.min(180, day + 30));
  const p = pts.filter(q => q[0] >= 0 && q[0] <= end);
  if (p.length < 2) return "";
  const W = 140, H = 32, lo = Math.min(...p.map(q => q[1])), hi = Math.max(...p.map(q => q[1]));
  const x = d => (d / end) * (W - 4) + 2, y = v => H - 3 - (hi > lo ? (v - lo) / (hi - lo) : 0.5) * (H - 6);
  const d = p.map((q, i) => `${i ? "L" : "M"}${x(q[0]).toFixed(1)},${y(q[1]).toFixed(1)}`).join("");
  const at = retailAt(pts, day);
  return `<svg class="retail-spark" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="Price from launch to day ${end}">
    <line x1="${x(day)}" x2="${x(day)}" y1="0" y2="${H}" class="today"/><path d="${d}"/>
    ${at ? `<circle cx="${x(at[0])}" cy="${y(at[1])}" r="3"/>` : ""}</svg>`;
}
// ---------- launch comparison chart ----------
// Price vs launch week, by days since each version's own launch: Forever per house,
// Classic (in Forever's index, since Classic gold and Forever gold compare directly) and
// this same item in retail (each against its own launch week: retail gold doesn't compare).
state.launchHidden = new Set();
const LC_TICKS = [5, 10, 25, 50, 100, 200, 400, 800, 1600, 3200];
function launchSeries(hist, id) {
  const it = state.invest?.items?.[id], launch = state.invest?.launches?.forever;
  if (!it || !launch) return null;
  const l0 = Math.floor(Date.parse(launch + "T00:00:00Z") / 86400000);
  const today = foreverDay();
  const out = [];
  const bases = [];
  for (const h of state.houses) {
    const e = hist[h.id];
    if (!e) continue;
    // Daily rollups, with days that still have hourly points averaged from those instead.
    const days = new Map((e.d || []).map(p => [p[0], [p[2], 1]]));
    const hourly = new Map();
    for (const p of e.h || []) {
      const d = Math.floor(p[0] / 24), a = hourly.get(d) || [0, 0];
      a[0] += p[2]; a[1] += 1; hourly.set(d, a);
    }
    for (const [d, a] of hourly) days.set(d, a);
    const pts = [...days.entries()].map(([d, [sum, n]]) => [d - l0, sum / n]).filter(p => p[0] >= 0 && p[1] > 0).sort((a, b) => a[0] - b[0]);
    if (pts.length < 2) continue;
    const first = pts[0][0];
    const week = pts.filter(p => p[0] < first + 7);
    const base = week.reduce((a, p) => a + p[1], 0) / week.length;
    bases.push(base);
    out.push({ key: `f${h.id}`, name: `Forever · ${h.name}`, short: h.name, kind: "forever", color: HOUSE_STYLE[h.name]?.color || "var(--accent)",
      dash: HOUSE_STYLE[h.name]?.dash || "", base, late: first > 2 ? first : 0,
      pts: pts.map(p => ({ d: p[0], v: p[1] / base * 100, price: p[1] })) });
  }
  if (!out.length) return null;
  const fBase = bases.reduce((a, b) => a + b, 0) / bases.length;
  if ((it.cp || []).length) {
    const wu = it.cp.every(p => p[2] === "write-up");
    out.push({ key: "classic", name: `Classic${wu ? " (from write-ups)" : ""}`, short: wu ? "Classic*" : "Classic", kind: "classic",
      pts: it.cp.map(([d, price]) => ({ d, v: price / fBase * 100, price })).sort((a, b) => a.d - b.d) });
  }
  const dashes = ["6 3", "2 3", "8 3 2 3", "1 2"];
  // Retail: this same item (Forever items only), around each retail expansion launch.
  (state.retailLaunches?.series || []).filter(r => r.id === +id && r.pts.length).forEach((r, k) => {
    const week = r.pts.filter(p => p[0] >= 0 && p[0] <= 6);
    if (!week.length) return;
    const base = week.reduce((a, p) => a + p[1], 0) / week.length;
    const abbr = { Dragonflight: "DF", "The War Within": "TWW", Midnight: "MN" }[r.expansion] ||
      String(r.expansion || "").split(/\s+/).map(w => w[0]).join("").toUpperCase();
    out.push({ key: `r${k}`, name: `Retail · ${r.expansion} launch (${r.launch})`, short: `Retail ${abbr}`, kind: "retail", dash: dashes[k % dashes.length],
      pts: r.pts.filter(p => p[0] >= 0).map(p => ({ d: p[0], v: p[1] / base * 100, price: p[1] })) });
  });
  return { series: out, today, fBase };
}
function drawLaunchChart(hist, id) {
  const el = document.getElementById("launch-chart");
  if (!el) return;
  const data = launchSeries(hist, id);
  if (!data) { el.innerHTML = `<p class="note">Needs Forever history from launch to compare.</p>`; return; }
  const { series, today } = data;
  const legend = document.getElementById("launch-legend");
  legend.innerHTML = series.map(s => `<button class="toggle" data-lc="${s.key}" aria-pressed="${!state.launchHidden.has(s.key)}" title="${esc(s.name)}">
    <i class="lc-key ${s.kind}" style="${s.color ? `border-color:${s.color};` : ""}${s.dash ? "border-top-style:dashed;" : ""}"></i>${esc(s.short)}</button>`).join("");
  legend.querySelectorAll("[data-lc]").forEach(b => b.onclick = () => {
    const k = b.dataset.lc;
    state.launchHidden.has(k) ? state.launchHidden.delete(k) : state.launchHidden.add(k);
    drawLaunchChart(hist, id);
  });
  const shown = series.filter(s => !state.launchHidden.has(s.key));
  const end = Math.min(180, Math.max(45, (today ?? 30) + 21));
  const all = shown.flatMap(s => s.pts.filter(p => p.d <= end));
  if (!all.length) { el.innerHTML = `<p class="note">All lines are hidden. Click a name above to show it.</p>`; return; }
  const W = 800, H = 280, m = { l: 52, r: 120, t: 14, b: 30 };
  const lv = all.map(p => Math.log(p.v));
  let lo = Math.min(...lv, Math.log(100)), hi = Math.max(...lv, Math.log(100));
  const pad = (hi - lo) * 0.08 || 0.2; lo -= pad; hi += pad;
  const x = d => m.l + d / end * (W - m.l - m.r);
  const y = v => H - m.b - (Math.log(v) - lo) / (hi - lo) * (H - m.t - m.b);
  let svg = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Price compared with launch week, by days since launch"><g class="axis">`;
  for (const t of LC_TICKS) if (Math.log(t) >= lo && Math.log(t) <= hi)
    svg += `<line class="gridline${t === 100 ? " base" : ""}" x1="${m.l}" x2="${W - m.r}" y1="${y(t)}" y2="${y(t)}"/><text x="${m.l - 6}" y="${y(t) + 4}" text-anchor="end">${t === 100 ? "launch" : (t / 100) + "×"}</text>`;
  for (let d = 0; d <= end; d += end > 90 ? 30 : 15) svg += `<text x="${x(d)}" y="${H - 10}" text-anchor="middle">day ${d}</text>`;
  svg += `</g>`;
  if (today != null && today <= end) svg += `<g class="event"><line x1="${x(today)}" x2="${x(today)}" y1="${m.t}" y2="${H - m.b}"/><text x="${x(today) + 4}" y="${H - m.b - 6}">Forever today · day ${today}</text></g>`;
  const ends = [];
  for (const s of shown) {
    const pts = s.pts.filter(p => p.d <= end);
    if (!pts.length) continue;
    const tip = p => `${s.name}, day ${p.d}: ${moneyText(p.price)} (${Math.round(p.v)}% of launch week)`;
    if (s.kind === "classic") {
      // A line through every Classic point; with a single point, a level line across the chart
      // (the only same-period Classic price we have), so it still reads as a series.
      if (pts.length > 1) svg += `<path class="classic-line" d="${pts.map((p, i) => `${i ? "L" : "M"}${x(p.d).toFixed(1)},${y(p.v).toFixed(1)}`).join("")}"/>`;
      else svg += `<line class="classic-line level" x1="${x(0)}" x2="${x(end)}" y1="${y(pts[0].v)}" y2="${y(pts[0].v)}"><title>${esc(tip(pts[0]))}</title></line>`;
      svg += pts.map(p => `<g class="classic-pt"><rect x="${x(p.d) - 5}" y="${y(p.v) - 5}" width="10" height="10" transform="rotate(45 ${x(p.d)} ${y(p.v)})"/><title>${esc(tip(p))}</title></g>`).join("");
    } else {
      let d = "", prev = null;
      for (const p of pts) { d += `${prev && p.d - prev.d <= 3 ? "L" : "M"}${x(p.d).toFixed(1)},${y(p.v).toFixed(1)}`; prev = p; }
      svg += `<path class="lc-line ${s.kind}" d="${d}" ${s.color ? `stroke="${s.color}"` : ""} ${s.dash ? `stroke-dasharray="${s.dash}"` : ""}><title>${esc(s.name)}</title></path>`;
      svg += pts.map(p => `<circle class="lc-hit" cx="${x(p.d)}" cy="${y(p.v)}" r="5"><title>${esc(tip(p))}</title></circle>`).join("");
    }
    const last = pts[pts.length - 1];
    if (s.kind === "classic") svg += `<text class="lc-end classic" x="${x(last.d) + 10}" y="${y(last.v) - 8}">${esc(s.short)} · day ${last.d}: ${Math.round(last.v)}% of Forever's first week</text>`;
    else ends.push({ y: y(last.v), name: s.short, kind: s.kind });
  }
  ends.sort((a, b) => a.y - b.y);
  for (let i = 1; i < ends.length; i++) if (ends[i].y - ends[i - 1].y < 13) ends[i].y = ends[i - 1].y + 13;
  svg += ends.map(e => `<text class="lc-end ${e.kind}" x="${W - m.r + 6}" y="${e.y + 4}">${esc(e.name)}</text>`).join("");
  el.innerHTML = svg + `</svg>`;
  const late = series.filter(s => s.late);
  const fCount = series.filter(s => s.kind === "forever").length, rCount = series.filter(s => s.kind === "retail").length;
  const cs = series.find(s => s.kind === "classic");
  document.getElementById("launch-foot").innerHTML =
    `Each line is price ÷ its own first week (log scale). Classic uses Forever's first week as its base, so the gap between ◆ and the Forever lines is the real price gap.` +
    (late.length ? ` Forever history here starts on day ${late[0].late}, so its base is that week.` : "") +
    (cs && cs.pts.length === 1 ? ` Classic has one same-period price so far (day ${cs.pts[0].d}), drawn as a level line. A new Classic point is added each day from Warcraft Maps' same-day price, so the line grows from here.` : "") +
    (!rCount ? ` No retail line: retail has no price history for this item around the Dragonflight, The War Within or Midnight launches.` : "") +
    (!fCount ? ` No Forever history for this item yet.` : "") +
    ` Hover a point for gold values.`;
}
function launchPanel(id) {
  if (!state.invest?.items?.[id]) return "";
  return `<section class="panel launch-panel">
    <h3 class="panel-head">Same point after launch <span>Forever vs Classic vs Retail</span></h3>
    <div class="chart-controls"><div class="legend" id="launch-legend" role="group" aria-label="Show lines"></div></div>
    <div class="chart-wrap" id="launch-chart"><p class="note">Loading…</p></div>
    <p class="note" id="launch-foot"></p></section>`;
}
function investNote(id) {
  const it = state.invest?.items?.[id];
  if (!it) return "";
  const calls = state.invest.houses.map((hid, i) => {
    const s = it.s[i], h = state.houses.find(x => x.id === hid);
    return s && h ? `${esc(h ? h.name : hid)}: <span class="call ${CALLS[s.label].cls}">${CALLS[s.label].text}</span>` : "";
  }).filter(Boolean).join(" · ");
  return `<p class="note invest-note"><b>${esc(GROUP_NAMES[it.group] || it.group)}.</b> ${esc(it.note)} ${calls}</p>`;
}
// "Same point after launch" note and chart: below the market value chart.
function launchNote(id) {
  const it = state.invest?.items?.[id];
  if (!it) return "";
  return `<div class="note"><b>Same point after launch</b>${samePeriod(it, id)}</div>
    ${launchPanel(id)}`;
}

// Buy check (item window, beside the chart): per house, where the lowest buyout sits in its last 7 days,
// against its usual low (median of the daily lows) and RSI 14. With units of this item in F8 Trades, your
// position on top and, per house, what selling them all there at the lowest buyout would make.
const BUY_CHECK_TIP = "Cheap / Fair / Pricey: where the lowest buyout now sits among this house's lowest buyouts of the last 7 days (bottom quarter, middle half, top quarter). Usual low: the median of the daily lows. RSI 14 on market value: under 30 it fell fast, over 70 it rose fast.";
const signedMoney = c => `<span class="${c > 0 ? "good" : c < 0 ? "loss" : "dim"}">${c > 0 ? "+" : c < 0 ? "−" : ""}${money(Math.abs(Math.round(c)))}</span>`;
const pctSigned = x => x == null || !isFinite(x) ? "–" : `${x > 0 ? "+" : x < 0 ? "−" : ""}${Math.abs(Math.round(x * 100))}%`;
function buyCheckHouse(hist, r, h) {
  const p = r.per[h.idx], e = hist[h.id];
  if (!p) return { h, listed: false };
  const now = Date.now() / 1000;
  const hourly = (e?.h || []).map(q => ({ t: q[0] * 3600, min: q[1], mkt: q[2] }));
  const first = hourly.length ? hourly[0].t : Infinity;
  const pts = (e?.d || []).map(q => ({ t: q[0] * 86400 + 43200, min: q[1], mkt: q[2] })).filter(q => q.t < first).concat(hourly);
  const week = pts.filter(q => q.t > now - 7 * 86400 && q.min > 0);
  const out = { h, listed: true, now: p[0] };
  if (week.length < 6) return out;  // too little history to say cheap or dear
  const lows = week.map(q => q.min).sort((a, b) => a - b);
  const byDay = new Map();
  for (const q of week) { const d = Math.floor(q.t / 86400); byDay.set(d, Math.min(byDay.get(d) ?? Infinity, q.min)); }
  const days = [...byDay.values()].sort((a, b) => a - b);
  out.lo = lows[0]; out.hi = lows[lows.length - 1];
  out.usual = days[Math.floor((days.length - 1) / 2)];
  out.pctile = lows.filter(x => x < p[0]).length / lows.length;
  out.rsi = rsi(pts).filter(x => x != null).at(-1) ?? null;
  out.call = out.pctile <= 0.25 ? ["good", "Cheap"] : out.pctile >= 0.75 ? ["bad", "Pricey"] : ["warn", "Fair"];
  return out;
}
// The engine's view of buying here now: fair price, the most to pay for 10%+ profit relisting there (one deposit),
// and a call that replaces the 7-day percentile one when the engine has the item.
function buyCheckEngine(x, r) {
  const rec = !isVariant(r.id) && engineRec(baseOf(r.id), x.h.id);
  if (!rec) return;
  const dep = depositRate(x.h) * (state.vendor?.[String(baseOf(r.id))] || 0);
  x.eng = { fair: rec[0], lo: rec[1], hi: rec[2], f72: rec[3], under: Math.floor((rec[0] * (1 - x.h.cut) - dep) / 1.10), dep };
  x.eng.net = (rec[0] * (1 - x.h.cut) - dep - x.now) / x.now;
  x.call = x.now <= x.eng.under ? ["good", "Buy"] : x.now > rec[2] ? ["bad", "Pricey"] : ["warn", "Fair"];
  const paused = enginePaused(baseOf(r.id), x.h.id);
  if (paused && x.call[1] === "Buy") {
    x.call = ["warn", "Wait"];
    x.callTip = `Under the engine's buy-under price, but ${paused}`;
    return;
  }
  x.callTip = x.now <= x.eng.under ? `Under the engine's buy-under price ${moneyText(x.eng.under)}: relisting at its fair price ${moneyText(rec[0])} makes ${Math.round(x.eng.net * 100)}% after the cut and one deposit`
    : x.now > rec[2] ? `Above the top of the engine's next-day range (${moneyText(rec[1])} – ${moneyText(rec[2])})` : `Inside the engine's next-day range (${moneyText(rec[1])} – ${moneyText(rec[2])}), above its buy-under price ${moneyText(x.eng.under)}`;
}
// Redrawn when a trade is logged or an alert changes while the item window is open.
function refreshBuyCheck() {
  const el = document.getElementById("buy-check"), b = state.buyCheck;
  if (el && b && b.id === state.detailId) el.innerHTML = buyCheck(b.hist, b.r);
}
function buyCheck(hist, r) {
  const v = state.vendor?.[String(baseOf(r.id))] ?? null;
  const rows = state.houses.map(h => buyCheckHouse(hist, r, h));
  const listed = rows.filter(x => x.listed);
  listed.forEach(x => buyCheckEngine(x, r));
  if (!listed.length) return `<p class="note">Not listed in ${esc(marketLabel())} right now.</p>`;
  // Your position: open lots of this item. Each lot sells in the house it was bought in, or a house that
  // trades with it (Horde or Alliance with Blackwater); a lot with no house logged can go anywhere.
  const held = !r.combined && typeof trLedger === "function" ? trLedger().held.find(x => String(x.item) === String(r.id)) : null;
  if (held) for (const x of listed) {
    let qty = 0, cost = 0;
    for (const l of held.lots) {
      const own = trHouse(l.house);
      if (own && own.id !== x.h.id && !canTrade(own, x.h)) continue;
      qty += l.left; cost += l.left * l.each;
    }
    x.qty = qty; x.cost = cost;
    if (qty) { x.net = x.now * (1 - x.h.cut); x.pl = qty * x.net - cost; x.ret = x.pl / cost; }
  }
  const cheapest = listed.reduce((a, b) => b.now < a.now ? b : a);
  const sellable = listed.filter(x => x.qty);
  const best = sellable.length ? sellable.reduce((a, b) => b.pl > a.pl ? b : a) : null;
  let top = "";
  if (held) {
    const avg = held.cost / held.qty, als = typeof alOf === "function" ? alOf(r.id) : [];
    const boughtIn = [...new Set(held.lots.map(l => trHouseName(l.house)))].join(", ");
    top = `<div class="bc-box bc-pos">
      <div class="line"><span>You hold</span><span>${held.qty.toLocaleString()} × ${money(Math.round(avg))}</span></div>
      <div class="line sub"><span>Bought in ${esc(boughtIn)} · cost ${moneyText(Math.round(held.cost))}</span><span></span></div>
      ${best ? `<div class="line total" title="Every unit you can sell there, at its lowest buyout, after its ${Math.round(best.h.cut * 100)}% cut, minus what those units cost"><span>Best: ${esc(best.h.name)}</span><span>${signedMoney(best.pl)}</span></div>
      <div class="line sub"><span>Return${best.qty < held.qty ? ` on ${best.qty.toLocaleString()} of ${held.qty.toLocaleString()}` : ""}</span><span>${pctSigned(best.ret)}</span></div>` : `<div class="line sub"><span>Not listed anywhere you can sell it right now</span><span></span></div>`}
      ${als.length ? als.map(a => `<div class="line sub${a.off ? " dim" : ""}"><span>${esc(AL_KINDS[a.kind].name)} ${a.op === "le" ? "≤" : "≥"}</span><span>${esc(alFmt(a.kind, a.v))}${a.off ? " (paused)" : ""}</span></div>`).join("") : ""}
      <div class="bc-btns">${logBtn({ type: "sell", item: r.id, house: (best || cheapest).h.id, qty: (best || { qty: held.qty }).qty || held.qty, price: (best || cheapest).now }, "Log sell")}<button type="button" class="fk tr-mini" data-alerts="${esc(String(r.id))}">${als.length ? "Edit alerts" : "Set alert"}</button>${logBtn({ auto: 1, item: r.id }, "+ Log buy")}</div>
    </div>`;
  } else if (!r.combined) {
    top = `<div class="bc-box">
      <div class="line"><span>Not holding any</span><span>cheapest ${swatch(cheapest.h)}${esc(cheapest.h.name)} ${money(cheapest.now)}</span></div>
      <div class="bc-btns">${logBtn({ type: "buy", item: r.id, house: cheapest.h.id, qty: 1, price: cheapest.now }, "+ Log buy")}<button type="button" class="fk tr-mini" data-alerts="${esc(String(r.id))}">Set price alert</button></div>
    </div>`;
  }
  const house = x => {
    if (!x.listed) return `<div class="bc-box"><div class="line"><span>${swatch(x.h)}${esc(x.h.name)}</span><span class="dim">not listed</span></div></div>`;
    const pos = x.call && x.hi > x.lo ? Math.min(Math.max((x.now - x.lo) / (x.hi - x.lo), 0), 1) : null;
    const sell = held ? (x.qty ? `<div class="line"><span>${x.qty < held.qty ? `Sell your ${x.qty.toLocaleString()} here` : "If you sell here"}</span><span>${signedMoney(x.pl)}</span></div>${x.eng ? `<div class="line sub" title="Listing at the engine's fair price instead of the lowest buyout, after the cut and one deposit each"><span>At the engine's fair price</span><span>${signedMoney(Math.round(x.qty * (x.eng.fair * (1 - x.h.cut) - x.eng.dep) - x.cost))}</span></div>` : ""}`
      : `<div class="line sub"><span>Can't sell yours here</span><span></span></div>`)
      : `<div class="line sub"><span>Nets after ${Math.round(x.h.cut * 100)}% cut</span><span>${money(Math.round(x.now * (1 - x.h.cut)))}</span></div>`;
    return `<div class="bc-box">
      <div class="line"><span>${swatch(x.h)}${esc(x.h.name)}${x.call ? ` <span class="call ${x.call[0]}" title="${esc(x.callTip || `Lowest buyout is at the ${Math.round(x.pctile * 100)}th percentile of this house's last 7 days`)}">${x.call[1]}</span>` : ""}</span><span>${money(x.now)}</span></div>
      ${x.eng ? `<div class="line sub" title="${esc(ENGINE_TIP)}"><span>Engine fair ${money(x.eng.fair)} · buy under ${x.eng.under > 0 ? money(x.eng.under) : "–"}</span><span class="${x.eng.net >= 0.1 ? "good" : x.eng.net < 0 ? "loss" : ""}">${pctSigned(x.eng.net)}</span></div>` : ""}
      ${pos != null ? `<div class="bc-rng" title="Lowest buyout over the last 7 days: ${esc(moneyText(x.lo))} to ${esc(moneyText(x.hi))}"><div class="bar"><i style="left:${(pos * 100).toFixed(1)}%"></i></div>
        <div class="ends"><span>${money(x.lo)}</span><span class="dim">7-day low range</span><span>${money(x.hi)}</span></div></div>
      <div class="line sub"><span>vs usual low <b class="${x.now < x.usual ? "good" : x.now > x.usual ? "loss" : ""}">${pctSigned(x.now / x.usual - 1)}</b> · RSI ${x.rsi == null ? "–" : Math.round(x.rsi)}${v != null && x.now < v ? ` · <span class="good" title="${esc(`Vendor pays ${moneyText(v)}`)}">below vendor</span>` : ""}</span><span></span></div>`
        : `<div class="line sub"><span>Not enough history yet to rate the price</span><span></span></div>`}
      ${sell}
    </div>`;
  };
  return top + rows.map(house).join("");
}

const CHART_RANGES = ["1d", "7d", "14d", "All"];
function chartRangePref() {
  let k = null;
  try { k = localStorage.getItem("chartRange"); } catch (e) {}
  return CHART_RANGES.includes(k) ? k : "7d";
}

function seriesFor(hist, range) {
  const now = Date.now() / 1000;
  const span = { "1d": 86400, "7d": 7 * 86400, "14d": 14 * 86400 }[range];
  const zoom = typeof range === "object" ? range : null;
  return state.houses.map(h => {
    const e = hist[h.id] || { h: [], d: [] };
    const hourly = e.h.map(p => ({ t: p[0] * 3600, min: p[1], mkt: p[2], qty: p[3] }));
    // Daily points (backfilled or rolled up) fill the time before the first hourly scan.
    const firstHour = hourly.length ? hourly[0].t : Infinity;
    const daily = e.d.map(p => ({ t: p[0] * 86400 + 43200, min: p[1], mkt: p[2], qty: p[3], daily: true }))
      .filter(p => p.t < firstHour);
    let pts = daily.concat(hourly);
    if (zoom) {
      // Zoomed: the points inside, plus one either side so the lines run to both edges.
      const before = pts.filter(p => p.t < zoom.t0), after = pts.filter(p => p.t > zoom.t1);
      pts = pts.filter(p => p.t >= zoom.t0 && p.t <= zoom.t1);
      if (before.length) pts.unshift({ ...before[before.length - 1], lead: true });
      if (after.length) pts.push({ ...after[0], lead: true });
    } else if (span) {
      // Keep the last point before the window as a lead-in, so the line enters from the left edge.
      const before = pts.filter(p => p.t <= now - span);
      pts = pts.filter(p => p.t > now - span);
      if (before.length) pts.unshift({ ...before[before.length - 1], lead: true });
    }
    return { house: h, pts };
  });
}

// Wilder's RSI over a series of points: null until `n` changes have been seen.
// Moves are measured in percent (log returns), so a 1c tick on a 50c item counts as much as 1g on 50g.
// RSI_CUSHION adds a small, equal amount of gain and loss to both averages: without it, a price that only
// drifts by a copper or two in one direction (common when the market value barely moves for hours) reads
// a flat 0 or 100, exactly like a crash. With it, only moves that are big next to ~0.5% over 14 points
// push RSI towards the ends, and steady one-way crashes still read near 0 or 100.
const RSI_N = 14, RSI_CUSHION = 0.005 / RSI_N;
function rsi(pts, n = RSI_N) {
  const out = new Array(pts.length).fill(null);
  if (pts.length <= n) return out;
  const chg = i => pts[i].mkt > 0 && pts[i - 1].mkt > 0 ? Math.log(pts[i].mkt / pts[i - 1].mkt) : 0;
  let g = 0, l = 0;
  for (let i = 1; i <= n; i++) { const d = chg(i); d > 0 ? g += d : l -= d; }
  g /= n; l /= n;
  const val = () => 100 - 100 / (1 + (g + RSI_CUSHION) / (l + RSI_CUSHION));
  out[n] = val();
  for (let i = n + 1; i < pts.length; i++) {
    const d = chg(i);
    g = (g * (n - 1) + Math.max(d, 0)) / n;
    l = (l * (n - 1) + Math.max(-d, 0)) / n;
    out[i] = val();
  }
  return out;
}
function unitsShort(v) {
  return v >= 1e6 ? `${+(v / 1e6).toFixed(1)}M` : v >= 1e4 ? `${Math.round(v / 1e3)}k` : v >= 1e3 ? `${+(v / 1e3).toFixed(1)}k` : `${Math.round(v)}`;
}

// "Left the AH" pane: units that left each house each hour, from velocity.py's hourly rows ("s" sold, "x" expired
// and cancelled) for every hour in meta "vhours" since meta "xsince" (when hourly expiries began; an hour scanned
// with no row means none). Days before that have only daily totals ("v" rows, 8 days kept), shown as that day's
// average per hour (day total / hours scanned, meta "velocity") so the bars on either side compare.
const LEFT_KINDS = [{ key: "exp", name: "Expired", c: "var(--amber)" }, { key: "sold", name: "Sold", c: "var(--good)" }, { key: "canc", name: "Cancelled", c: "#6f6a5e" }];
const LEFT_AVG_OPACITY = .35;
function leftByHour(hist, series, t0, t1) {
  const xs = state.meta?.xsince, vh = state.meta?.vhours || {}, cov = state.meta?.velocity || {};
  const hours = new Map(), dayMap = new Map();
  const add = (o, hid, v) => { o.sold += v[0]; o.exp += v[1]; o.canc += v[2]; o.by.set(hid, v); };
  const blank = () => ({ sold: 0, exp: 0, canc: 0, by: new Map() });
  for (const s of series) {
    const hid = s.house.id, e = hist[hid] || {};
    const sold = new Map((e.s || []).map(r => [r[0], r[1]])), gone = new Map((e.x || []).map(r => [r[0], r]));
    if (xs != null) for (const [H] of vh[hid] || []) {
      const t = H * 3600;
      if (H < xs || t < t0 || t > t1) continue;
      add(hours.get(t) || hours.set(t, blank()).get(t), hid, [sold.get(H) || 0, gone.get(H)?.[1] || 0, gone.get(H)?.[2] || 0]);
    }
    const scanned = new Map((cov[hid] || []).map(r => [r[0], r[1]]));
    for (const r of e.v || []) {
      const d = r[0], n = scanned.get(d);
      const end = Math.min((d + 1) * 86400, xs != null ? xs * 3600 : Infinity);
      if (!n || end <= d * 86400 || end <= t0 || d * 86400 >= t1) continue;
      const o = dayMap.get(d) || dayMap.set(d, { ...blank(), t0: d * 86400, t1: end }).get(d);
      add(o, hid, [r[1] / n, r[4] / n, r[5] / n]);
    }
  }
  return { hours, days: [...dayMap.values()].sort((a, b) => a.t0 - b.t0) };
}
function leftAt(left, hid, t) {
  const v = left.hours.get(t)?.by.get(hid);
  if (v) return { v };
  const d = left.days.find(o => t >= o.t0 && t < o.t1)?.by.get(hid);
  return d ? { v: d, avg: true } : null;
}
const leftShort = v => v > 0 && v < 10 && v % 1 ? v.toFixed(1) : unitsShort(v);
function drawChart(hist, range) {
  const el = document.getElementById("chart");
  const series = seriesFor(hist, range).filter(s => !state.chartHidden.has(String(s.house.id)));
  const span = { "1d": 86400, "7d": 7 * 86400, "14d": 14 * 86400 }[range];
  const withLead = series.flatMap(s => s.pts);
  const all = withLead.filter(p => !p.lead);
  const tableEl = document.getElementById("chart-table");
  if (!series.length) {
    el.innerHTML = `<p class="note" style="padding:30px 0;text-align:center">All houses are hidden. Click a house above to show it.</p>`;
    tableEl.innerHTML = "";
    return;
  }
  if (withLead.length < 2) {
    el.innerHTML = `<p class="note" style="padding:30px 0;text-align:center">Not enough history yet for this range. A point is added every hour.</p>`;
    tableEl.innerHTML = "";
    return;
  }
  const panes = state.chartPanes;
  const W = 800, m = { l: 70, r: 84, t: 12, b: 28 };
  // The SVG scales to the box, so on narrow screens its text shrinks. The end-of-line value boxes are
  // drawn larger there (K) to stay readable: about 9px on a phone, never smaller than on desktop.
  const K = Math.min(1.9, Math.max(1, 560 / (el.clientWidth || 800)));
  // Panes stack under the price lines and share its time axis; each has its own y scale.
  const pB = m.t + (panes.volume || panes.left || panes.rsi ? 220 : 240);  // price pane bottom
  const vT = pB + 16, vB = panes.volume ? vT + 64 : pB;               // volume pane
  const lT = vB + 16, lB = panes.left ? lT + 70 : vB;                  // "Left the AH" pane
  const rT = lB + 16, rB = panes.rsi ? rT + 76 : lB;                  // RSI pane
  const bottom = rB, H = bottom + m.b;
  const zoom = typeof range === "object" ? range : null;
  const t1 = zoom ? zoom.t1 : Math.max(...withLead.map(p => p.t), span ? Date.now() / 1000 : -Infinity);
  const t0 = zoom ? zoom.t0 : span ? t1 - span : Math.min(...all.map(p => p.t));
  // Prices sit far from zero, so the axis spans the data (padded) with round steps instead of starting at 0.
  // Classic on the same day after its own launch, placed on Forever's timeline.
  const ref = state.chartHidden.has("classic") ? [] : classicRef(state.detailId).filter(p => p.t >= t0 - 86400 && p.t <= t1 + 86400);
  // Highest current bid per house at each scan (collector/bids.py), as dotted lines.
  // Only items with bids in this range get the Bids toggle and key; stackable goods never do.
  const bidAll = series.map(s => ({ house: s.house,
    pts: (hist[s.house.id]?.bh || []).map(r => ({ t: r[0] * 3600, mkt: r[1], med: r[2], n: r[3] })).filter(p => p.t >= t0 - 3600 && p.t <= t1 + 3600) }))
    .filter(s => s.pts.length);
  const bidSeries = panes.bids ? bidAll : [];
  // Right gutter: wide enough for the longest current value in the end-of-line boxes.
  const lastOf = (pts, k) => { for (let i = pts.length - 1; i >= 0; i--) if (pts[i][k] > 0 && !pts[i].lead) return pts[i][k]; return 0; };
  const labelLen = Math.max(0, ...series.flatMap(s => [lastOf(s.pts, "mkt"), panes.low ? lastOf(s.pts, "min") : 0]),
    ...bidSeries.map(s => lastOf(s.pts, "mkt"))) ;
  m.r = Math.max(84, Math.ceil((moneyShort(labelLen).length * END_CW + 30) * K));
  for (const [elId, show] of [["bid-toggle", bidAll.length], ["bid-key", bidSeries.length]]) {
    const e = document.getElementById(elId);
    if (e) e.hidden = !show;
  }
  const vals = withLead.map(p => p.mkt).concat(panes.low ? withLead.map(p => p.min).filter(v => v > 0) : [], ref.map(p => p.mkt), bidSeries.flatMap(s => s.pts.map(p => p.mkt)));
  const vMin = Math.min(...vals), vMax = Math.max(...vals);
  const step = niceStep(((vMax - vMin) || vMax || 1) * 1.2 / 4);
  const yMin = Math.max(0, Math.floor((vMin - step * 0.3) / step) * step);
  const yMax = Math.ceil((vMax + step * 0.3) / step) * step;
  const x = t => m.l + (t1 === t0 ? 0 : (t - t0) / (t1 - t0)) * (W - m.l - m.r);
  const y = v => pB - ((v - yMin) / (yMax - yMin)) * (pB - m.t);
  // Break the line across missing scans: 2 hours between hourly points, 2 days around daily ones.
  const joined = (a, b) => b.t - a.t <= (a.daily || b.daily ? 2 * 86400 : 2 * 3600);
  const yTicks = [];
  for (let v = yMin; v <= yMax + step / 2; v += step) yTicks.push(v);
  const xTicks = 5;
  let svg = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Market value over time by auction house">`;
  svg += `<defs><clipPath id="plot-clip"><rect x="${m.l}" y="0" width="${W - m.l - m.r}" height="${H}"/></clipPath></defs>`;
  svg += `<g class="axis">` + yTicks.map(v => `<line class="gridline" x1="${m.l}" x2="${W - m.r}" y1="${y(v)}" y2="${y(v)}"/>
    <text x="${m.l - 8}" y="${y(v) + 4}" text-anchor="end">${moneyShort(v)}</text>`).join("");
  for (let i = 0; i <= xTicks; i++) {
    const t = t0 + (t1 - t0) * i / xTicks;
    svg += `<text x="${x(t)}" y="${H - 8}" text-anchor="middle">${fmtTime(t, t1 - t0)}</text>`;
  }
  svg += `</g>`;
  // Content dates (launch, raid openings) from invest.json, as dashed markers.
  for (const ev of state.invest?.events || []) {
    const t = Date.parse(ev.date + "T00:00:00Z") / 1000;
    if (t < t0 || t > t1) continue;
    svg += `<g class="event"><line x1="${x(t)}" x2="${x(t)}" y1="${m.t}" y2="${bottom}"/><text x="${x(t) + 4}" y="${m.t + 10}">${esc(ev.name)}</text></g>`;
  }
  // Blizzard hotfixes and patch notes naming this item (News › Patch notes), one marker per day, labelled at the
  // bottom of the price pane so they don't collide with the content dates above. Hover for the text.
  const pnDays = {};
  for (const { n, h } of pnFor(state.detailId)) (pnDays[n.d] ||= []).push({ n, h });
  for (const [d, list] of Object.entries(pnDays)) {
    const t = Date.parse(d + "T12:00:00Z") / 1000;
    if (t < t0 || t > t1) continue;
    const dirs = new Set(list.map(e => e.h.dir));
    const arrow = dirs.size === 1 ? { 1: " ▲", "-1": " ▼", 0: "" }[[...dirs][0]] : "";
    const tip = list.map(e => `${d}: ${e.n.text} (guess: ${e.h.dir > 0 ? "up" : e.h.dir < 0 ? "down" : "no call"}, ${e.h.why})`).join("\n");
    svg += `<g class="pn-event"><title>${esc(tip)}</title><line x1="${x(t)}" x2="${x(t)}" y1="${m.t}" y2="${bottom}"/>` +
      `<rect x="${x(t) - 4}" y="${pB - 4}" width="8" height="8" transform="rotate(45 ${x(t)} ${pB})"/>` +
      `<text x="${x(t) + 7}" y="${pB - 8}">Hotfix${list.length > 1 ? ` ×${list.length}` : ""}${arrow}</text></g>`;
  }
  const ends = [];
  for (const s of series) {
    if (!s.pts.some(p => !p.lead)) continue;  // nothing inside this range
    const st = HOUSE_STYLE[s.house.name] || { color: "var(--accent)", dash: "" };
    let d = "", prev = null;
    for (const p of s.pts) {
      d += `${prev && joined(prev, p) ? "L" : "M"}${x(p.t).toFixed(1)},${y(p.mkt).toFixed(1)}`;
      prev = p;
    }
    // Market value: dashed, in the house colour (solid lines are lowest buyout, dotted are bids).
    svg += `<path class="mkt-line" clip-path="url(#plot-clip)" d="${d}" fill="none" stroke="${st.color}" stroke-width="2" stroke-linejoin="round" stroke-dasharray="7 5"/>`;
    const last = s.pts[s.pts.length - 1];
    if (s.pts.length === 1 || s.pts.every(p => p === last)) svg += `<circle cx="${x(last.t)}" cy="${y(last.mkt)}" r="4" fill="${st.color}"/>`;
    ends.push({ y: y(last.mkt), house: s.house.name, c: st.color, v: last.mkt, kind: "mkt" });
  }
  // Lowest buyout per house: solid lines in the house colour.
  if (panes.low) for (const s of series) {
    const pts = s.pts.filter(p => p.min > 0);
    if (!pts.some(p => !p.lead)) continue;
    const st = HOUSE_STYLE[s.house.name] || { color: "var(--accent)" };
    let d = "", prev = null;
    for (const p of pts) { d += `${prev && joined(prev, p) ? "L" : "M"}${x(p.t).toFixed(1)},${y(p.min).toFixed(1)}`; prev = p; }
    svg += `<path class="low-line" clip-path="url(#plot-clip)" d="${d}" fill="none" stroke="${st.color}" stroke-width="1.75" stroke-linejoin="round"/>`;
    const last = pts[pts.length - 1];
    ends.push({ y: y(last.min), house: s.house.name, c: st.color, v: last.min, kind: "low" });
  }
  for (const s of bidSeries) {
    const st = HOUSE_STYLE[s.house.name] || { color: "var(--accent)" };
    let d = "", prev = null;
    for (const p of s.pts) { d += `${prev && p.t - prev.t <= 2 * 3600 ? "L" : "M"}${x(p.t).toFixed(1)},${y(p.mkt).toFixed(1)}`; prev = p; }
    svg += `<g class="bid-line" clip-path="url(#plot-clip)"><path d="${d}" fill="none" stroke="${st.color}" stroke-width="1.5" stroke-dasharray="1 4" stroke-linecap="round"/>` +
      s.pts.map(p => `<circle cx="${x(p.t).toFixed(1)}" cy="${y(p.mkt).toFixed(1)}" r="2.5" fill="${st.color}"><title>${esc(s.house.name)} highest bid ${moneyText(p.mkt)} · median ${moneyText(p.med)} · ${p.n} auction${p.n === 1 ? "" : "s"} with a bid · ${fmtTime(p.t, 86400)}</title></circle>`).join("") + `</g>`;
    const last = s.pts[s.pts.length - 1];
    ends.push({ y: y(last.mkt), house: s.house.name, c: st.color, v: last.mkt, kind: "bid" });
  }
  if (ref.length) {
    const cx = p => x(Math.min(Math.max(p.t, t0), t1));
    if (ref.length > 1) svg += `<path class="classic-line" d="${ref.map((p, i) => `${i ? "L" : "M"}${cx(p).toFixed(1)},${y(p.mkt).toFixed(1)}`).join("")}"/>`;
    svg += ref.map(p => `<g class="classic-pt"><rect x="${cx(p) - 4}" y="${y(p.mkt) - 4}" width="8" height="8" transform="rotate(45 ${cx(p)} ${y(p.mkt)})"/>
      <title>Classic, day ${p.day} after launch: ${moneyText(p.mkt)} (${p.source})</title></g>`).join("");
    const last = ref[ref.length - 1];
    ends.push({ y: y(last.mkt), name: last.source === "write-up" ? "Classic*" : "Classic" });
  }
  // Listing volume: units listed at each scan, stacked by house in fixed house order.
  const times = [...new Set(all.map(p => p.t))].sort((a, b) => a - b);
  const byT = new Map(series.map(s => [s.house.id, new Map(s.pts.filter(p => !p.lead).map(p => [p.t, p]))]));
  if (panes.volume) {
    const tot = times.map(t => series.reduce((a, s) => a + (byT.get(s.house.id).get(t)?.qty || 0), 0));
    const vStep = niceStep(Math.max(...tot, 1) / 2), vMax = Math.max(vStep, Math.ceil(Math.max(...tot, 1) / vStep) * vStep);
    const vy = v => vB - v / vMax * (vB - vT);
    let gap = Infinity;
    for (let i = 1; i < times.length; i++) gap = Math.min(gap, x(times[i]) - x(times[i - 1]));
    const bw = Math.max(1, Math.min(10, (isFinite(gap) ? gap : 20) - 1));
    svg += `<g class="axis"><line class="gridline" x1="${m.l}" x2="${W - m.r}" y1="${vT}" y2="${vT}"/><line class="baseline" x1="${m.l}" x2="${W - m.r}" y1="${vB}" y2="${vB}"/>
      <text x="${m.l - 8}" y="${vT + 4}" text-anchor="end">${unitsShort(vMax)}</text><text x="${m.l - 8}" y="${vB}" text-anchor="end">0</text>
      <text class="pane-label" x="${W - m.r + 6}" y="${vT + 9}">Units listed</text></g><g clip-path="url(#plot-clip)">`;
    times.forEach(t => {
      let base = 0;
      for (const s of series) {
        const q = byT.get(s.house.id).get(t)?.qty || 0;
        if (!q) continue;
        const st = HOUSE_STYLE[s.house.name] || { color: "var(--accent)" };
        const y0 = vy(base), y1 = vy(base + q);
        // A thin surface gap between stacked segments, when the segment is tall enough to keep it.
        svg += `<rect x="${(x(t) - bw / 2).toFixed(1)}" y="${y1.toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.max(0.5, y0 - y1 - (base && y0 - y1 > 3 ? 1 : 0)).toFixed(1)}" fill="${st.color}" opacity="${st.dash ? .7 : .85}"/>`;
        base += q;
      }
    });
    svg += `</g>`;
  }
  // Left the AH: units that left each hour in the houses shown, expired at the base, then sold, then cancelled.
  const leftAH = panes.left ? leftByHour(hist, series, t0, t1) : null;
  if (leftAH) {
    const kinds = LEFT_KINDS;
    const tot = o => o.exp + o.sold + o.canc;
    const big = Math.max(1, ...[...leftAH.hours.values()].map(tot), ...leftAH.days.map(tot));
    const lStep = niceStep(big / 2), lMax = Math.max(lStep, Math.ceil(big / lStep) * lStep);
    const ly = v => lB - v / lMax * (lB - lT);
    let gap = Infinity;
    const hts = [...leftAH.hours.keys()].sort((a, b) => a - b);
    for (let i = 1; i < hts.length; i++) gap = Math.min(gap, x(hts[i]) - x(hts[i - 1]));
    const bw = Math.max(1, Math.min(10, (isFinite(gap) ? gap : x(3600) - x(0)) - 1));
    svg += `<g class="axis"><line class="gridline" x1="${m.l}" x2="${W - m.r}" y1="${lT}" y2="${lT}"/><line class="baseline" x1="${m.l}" x2="${W - m.r}" y1="${lB}" y2="${lB}"/>
      <text x="${m.l - 8}" y="${lT + 4}" text-anchor="end">${unitsShort(lMax)}</text><text x="${m.l - 8}" y="${lB}" text-anchor="end">0</text>
      <text class="pane-label" x="${W - m.r + 6}" y="${lT + 9}">Left the AH</text>` +
      kinds.map((k, i) => `<rect x="${W - m.r + 6}" y="${lT + 16 + i * 12}" width="8" height="8" rx="1" fill="${k.c}"/><text class="pane-label" x="${W - m.r + 18}" y="${lT + 24 + i * 12}">${k.name}</text>`).join("") +
      (leftAH.days.length ? `<rect x="${W - m.r + 6}" y="${lT + 52}" width="8" height="8" rx="1" fill="${kinds[0].c}" opacity="${LEFT_AVG_OPACITY}"/><text class="pane-label" x="${W - m.r + 18}" y="${lT + 60}">daily avg</text>` : "") +
      `</g><g clip-path="url(#plot-clip)">`;
    const stack = (o, x0, w, op) => {
      let base = 0, out = "";
      for (const k of kinds) {
        const v = o[k.key];
        if (!v) continue;
        const y0 = ly(base), y1 = ly(base + v);
        out += `<rect x="${x0.toFixed(1)}" y="${y1.toFixed(1)}" width="${w.toFixed(1)}" height="${Math.max(0.5, y0 - y1 - (base && y0 - y1 > 3 ? 1 : 0)).toFixed(1)}" fill="${k.c}" opacity="${op}"/>`;
        base += v;
      }
      return out;
    };
    for (const d of leftAH.days) {
      const a = x(Math.max(d.t0, t0)), b = x(Math.min(d.t1, t1));
      if (b - a > 1) svg += stack(d, a + 1, b - a - 2, LEFT_AVG_OPACITY);
    }
    for (const t of hts) svg += stack(leftAH.hours.get(t), x(t) - bw / 2, bw, .9);
    svg += `</g>`;
    if (!hts.length && !leftAH.days.length)
      svg += `<text class="pane-empty" x="${(m.l + W - m.r) / 2}" y="${(lT + lB) / 2 + 4}" text-anchor="middle">No sales or expiry counts in this range yet.</text>`;
  }
  // RSI: per visible house, over the points in this range. Needs RSI_N + 1 points to start.
  const rsiBy = new Map(), depth = new Map(state.houses.map(h => [h.id, marketDepth(hist, h)]));
  let rsiNote = "";
  if (panes.rsi) {
    const ry = v => rB - v / 100 * (rB - rT);
    svg += `<g class="axis">${[0, 30, 50, 70, 100].map(v => `<line class="${v === 30 || v === 70 ? "rsi-band" : v === 0 ? "baseline" : "gridline"}" x1="${m.l}" x2="${W - m.r}" y1="${ry(v)}" y2="${ry(v)}"/>`).join("")}
      ${[30, 70].map(v => `<text x="${m.l - 8}" y="${ry(v) + 4}" text-anchor="end">${v}</text>`).join("")}
      <text class="pane-label" x="${W - m.r + 6}" y="${rT + 9}">RSI ${RSI_N}</text></g>`;
    const drawn = [];
    for (const s of series) {
      const pts = s.pts, r = rsi(pts);
      if (!r.some(v => v != null)) continue;
      const st = HOUSE_STYLE[s.house.name] || { color: "var(--accent)", dash: "" };
      const low = depth.get(s.house.id) !== "real";
      let d = "", prev = null;
      pts.forEach((p, i) => {
        if (r[i] == null) { prev = null; return; }
        d += `${prev && joined(prev, p) ? "L" : "M"}${x(p.t).toFixed(1)},${ry(r[i]).toFixed(1)}`;
        prev = p;
      });
      svg += `<path clip-path="url(#plot-clip)" d="${d}" fill="none" stroke="${st.color}" stroke-width="1.5" stroke-linejoin="round" ${st.dash ? `stroke-dasharray="${st.dash}"` : ""} opacity="${low ? .45 : 1}"/>`;
      rsiBy.set(s.house.id, new Map(pts.map((p, i) => [p.t, r[i]]).filter(([, v]) => v != null)));
      drawn.push({ name: s.house.name, low: depth.get(s.house.id) });
    }
    if (!drawn.length) {
      svg += `<text class="pane-empty" x="${(m.l + W - m.r) / 2}" y="${(rT + rB) / 2 + 4}" text-anchor="middle">Not enough history in this range: RSI needs ${RSI_N + 1} points per house. Try a longer range.</text>`;
    } else {
      const thin = drawn.filter(d => d.low === "thin").map(d => d.name), unk = drawn.filter(d => d.low === "unknown").map(d => d.name);
      const list = a => a.length > 1 ? `${a.slice(0, -1).join(", ")} and ${a[a.length - 1]}` : a[0];
      rsiNote = `RSI ${RSI_N} uses the last ${RSI_N} price changes in this range${range === "All" ? " (daily points before hourly scans began, hourly after)" : " (hourly)"}. Above 70 means the price rose fast, below 30 it fell fast. Moves are in percent, and drifts of a fraction of a percent don't count as a trend, so a price that only ticks by a copper or two doesn't pin RSI at 0 or 100.` +
        (thin.length ? ` <b>Low confidence for ${esc(list(thin))}</b>: a thin market (under 2 sold a day, or under 30% of leaving listings bought), where one listing can move the price, so the line is faded.` : "") +
        (unk.length ? ` <b>Low confidence for ${esc(list(unk))}</b>: no sales data yet to judge demand, so the line is faded.` : "");
    }
  }
  svg += endLabels(ends, { W, m, pB, K });
  svg += `<line id="xh" y1="${m.t}" y2="${bottom}" stroke="var(--text-secondary)" stroke-width="1" opacity="0"/>`;
  svg += `<rect id="zoom-band" class="zoom-band" x="0" y="${m.t}" width="0" height="${bottom - m.t}"/>`;
  svg += `<g id="xh-dots"></g><rect x="${m.l}" y="${m.t}" width="${W - m.l - m.r}" height="${bottom - m.t}" fill="transparent" id="hit"/></svg><div class="tip" hidden></div>`;
  svg += zoom ? `<button type="button" class="fk zoom-reset" title="Back to the range you had picked (or double-click the chart)">Reset zoom</button>`
    : `<span class="zoom-hint dim" aria-hidden="true">drag to zoom</span>`;
  if (rsiNote) svg += `<p class="note rsi-note">${rsiNote}</p>`;
  el.innerHTML = svg;

  // Crosshair + tooltip
  const svgEl = el.querySelector("svg"), tip = el.querySelector(".tip"), xh = el.querySelector("#xh"), dots = el.querySelector("#xh-dots");
  svgEl.querySelector("#hit").addEventListener("mousemove", ev => {
    const box = svgEl.getBoundingClientRect();
    const px = (ev.clientX - box.left) * W / box.width;
    const tAt = t0 + (px - m.l) / (W - m.l - m.r) * (t1 - t0);
    const t = times.reduce((a, b) => Math.abs(b - tAt) < Math.abs(a - tAt) ? b : a);
    xh.setAttribute("x1", x(t)); xh.setAttribute("x2", x(t)); xh.setAttribute("opacity", .5);
    // Compact tag: house colour, market value / lowest buyout (and RSI when that pane is on).
    // It sits beside the cursor on the side with more room, at the height farthest from the lines.
    let rows = "", dotSvg = "";
    const lineYs = [];
    for (const s of series) {
      const p = s.pts.find(q => q.t === t);
      const c = HOUSE_STYLE[s.house.name]?.color;
      if (!p) continue;
      dotSvg += `<circle cx="${x(t)}" cy="${y(p.mkt)}" r="4" fill="${c}" stroke="var(--surface-1)" stroke-width="2"/>`;
      lineYs.push(y(p.mkt));
      if (p.min && panes.low) lineYs.push(y(p.min));
      const rv = rsiBy.get(s.house.id)?.get(t);
      // Units listed at this scan (the house's volume bar), when the Volume pane is on.
      const q = panes.volume ? byT.get(s.house.id).get(t)?.qty : null;
      // What left this house in the hour up to this scan (or that day's average per hour, before hourly counts).
      const lv = leftAH ? leftAt(leftAH, s.house.id, t) : null;
      rows += `<div class="row" title="${esc(s.house.name)}"><i style="background:${c}"></i><span>${moneyText(p.mkt)}</span>${p.min ? `<span class="dim">/ ${moneyText(p.min)}</span>` : ""}${q != null ? `<span class="dim">· ${unitsShort(q)}</span>` : ""}${lv ? `${lv.avg ? `<span class="dim">· avg/h</span>` : ""}<span class="dim">· ${leftShort(lv.v[0])} sold</span><span class="amber">· ${leftShort(lv.v[1])} exp</span>${lv.v[2] ? `<span class="dim">· ${leftShort(lv.v[2])} canc</span>` : ""}` : ""}${rv != null ? `<span class="dim">RSI ${Math.round(rv)}${depth.get(s.house.id) !== "real" ? "*" : ""}</span>` : ""}</div>`;
    }
    dots.innerHTML = dotSvg;
    tip.innerHTML = `<div class="tip-when">${new Date(t * 1000).toLocaleString([], { month: "short", day: "numeric", hour: t1 - t0 > 20 * 86400 ? undefined : "numeric" })} <span class="dim">· value / low${panes.volume ? " · units" : ""}${leftAH ? " · left" : ""}</span></div>${rows || `<div class="dim">no data</div>`}${rows.includes("*</span>") ? `<div class="tip-when">* RSI on thin data</div>` : ""}`;
    tip.hidden = false;
    const k = box.width / W, cx = x(t) * k, tw = tip.offsetWidth, th = tip.offsetHeight;
    const left = Math.max(4, Math.min(cx > box.width / 2 ? cx - tw - 12 : cx + 12, box.width - tw - 4));
    // Lines under the tag's width, not just at the cursor.
    for (const s of series) for (const p of s.pts) {
      const px = x(p.t) * k;
      if (px < left - 4 || px > left + tw + 4) continue;
      lineYs.push(y(p.mkt));
      if (p.min && panes.low) lineYs.push(y(p.min));
    }
    // Height: in the bigger empty band of the price pane, above or below the lines under the tag.
    const top0 = m.t * k, bot0 = pB * k;
    const lo = lineYs.length ? Math.min(...lineYs) * k : bot0, hi = lineYs.length ? Math.max(...lineYs) * k : top0;
    const above = lo - top0, below = bot0 - hi;
    const bestTop = above >= below ? Math.max(top0, Math.min(lo - th - 6, top0 + (above - th) / 2))
      : Math.min(bot0 - th, Math.max(hi + 6, hi + (below - th) / 2));
    tip.style.left = `${left}px`;
    tip.style.top = `${Math.max(0, bestTop)}px`;
  });
  svgEl.querySelector("#hit").addEventListener("mouseleave", () => { tip.hidden = true; xh.setAttribute("opacity", 0); dots.innerHTML = ""; });
  // Drag to zoom: press, drag across a stretch of time (a band shows it), let go to zoom to it.
  // Double-click or Reset zoom goes back. Pointer events, so a finger drag works too.
  const hit = svgEl.querySelector("#hit"), band = svgEl.querySelector("#zoom-band");
  const svgX = ev => { const b = svgEl.getBoundingClientRect(); return Math.min(Math.max((ev.clientX - b.left) * W / b.width, m.l), W - m.r); };
  const tOf = px => t0 + (px - m.l) / (W - m.l - m.r) * (t1 - t0);
  let dragFrom = null;
  hit.addEventListener("pointerdown", ev => {
    if (ev.button) return;
    dragFrom = svgX(ev);
    hit.setPointerCapture(ev.pointerId);
  });
  hit.addEventListener("pointermove", ev => {
    if (dragFrom == null) return;
    const a = Math.min(dragFrom, svgX(ev)), b = Math.max(dragFrom, svgX(ev));
    band.setAttribute("x", a); band.setAttribute("width", b - a);
  });
  const endDrag = ev => {
    if (dragFrom == null) return;
    const a = Math.min(dragFrom, svgX(ev)), b = Math.max(dragFrom, svgX(ev));
    dragFrom = null;
    band.setAttribute("width", 0);
    if (b - a < 6) return;   // a click, not a drag
    const za = tOf(a), zb = tOf(b);
    if (zb - za < 2 * 3600) return;   // under two hours: too little to draw
    state.zoomChart?.(za, zb);
  };
  hit.addEventListener("pointerup", endDrag);
  hit.addEventListener("pointercancel", () => { dragFrom = null; band.setAttribute("width", 0); });
  hit.addEventListener("dblclick", () => { if (zoom) state.zoomChart?.(null); });
  el.querySelector(".zoom-reset")?.addEventListener("click", () => state.zoomChart?.(null));

  // Table view of the same points. Where a house has gear bids, its lowest buyout (ask), highest bid
  // and the spread between them sit beside the market value.
  const bidAt = new Map(series.map(s => [s.house.id, new Map((hist[s.house.id]?.bh || []).map(r => [r[0] * 3600, r[1]]))]));
  const hasBids = new Map(series.map(s => [s.house.id, times.some(t => bidAt.get(s.house.id).has(t))]));
  const rowsByT = times.slice().reverse().map(t => `<tr><td>${new Date(t * 1000).toLocaleString()}</td>${series.map(s => {
    const p = s.pts.find(q => q.t === t);
    const rv = rsiBy.get(s.house.id)?.get(t);
    let bidCells = "";
    const ask = p?.min;
    bidCells = `<td class="num">${ask ? money(ask) : "–"}</td>`;
    if (hasBids.get(s.house.id)) {
      const bid = bidAt.get(s.house.id).get(t);
      const sp = bid != null && ask ? spreadText(ask, bid) : "–";
      bidCells += `<td class="num">${bid != null ? money(bid) : "–"}</td><td class="num dim">${sp}</td>`;
    }
    return `<td class="num">${p ? money(p.mkt) : "–"}</td>${bidCells}<td class="num dim">${p ? p.qty.toLocaleString() : ""}</td>${leftAH ? (() => { const v = leftAH.hours.get(t)?.by.get(s.house.id); return `<td class="num dim">${v ? v.map(n => n.toLocaleString()).join(" / ") : ""}</td>`; })() : ""}${panes.rsi ? `<td class="num dim">${rv != null ? Math.round(rv) : ""}</td>` : ""}`;
  }).join("")}</tr>`).join("");
  tableEl.innerHTML = `<table class="grid"><thead><tr><th>Time</th>${series.map(s => `<th class="num" title="${esc(MV_NOTE)}">${esc(s.house.name)} market</th><th class="num" title="Lowest buyout per unit (the ask): the cheapest single unit listed">Lowest</th>${hasBids.get(s.house.id) ? `<th class="num" title="Highest current bid per unit on a gear auction">Bid</th><th class="num" title="Lowest buyout minus highest bid, and that as a share of the buyout">Spread</th>` : ""}<th class="num">Qty</th>${leftAH ? `<th class="num" title="Units sold / expired / cancelled in the hour up to this scan">Sold / exp / canc</th>` : ""}${panes.rsi ? `<th class="num">RSI</th>` : ""}`).join("")}</tr></thead><tbody>${rowsByT}</tbody></table>`;
}
function niceStep(v) {
  const p = Math.pow(10, Math.floor(Math.log10(v)));
  for (const k of [1, 2, 2.5, 5, 10]) if (v <= k * p) return k * p;
  return 10 * p;
}
// Axis labels: the two largest units only, e.g. "42g 50s", "18s", "25c".
// Present value at the right end of each line in the item chart: one box per house, in its colour, with a
// row per line (market value dashed, lowest buyout solid, highest bid dotted, each with a key in that
// style). Boxes sit in the right gutter at the average height of their lines, pushed apart so they never
// overlap, with a thin leader from each line's end to its row. Classic keeps a plain text label.
const END_CW = 6.1;   // character width of the 10px chart font, in SVG units
function endLabels(ends, { W, m, pB, K = 1 }) {
  const gx = W - m.r, x0 = gx + 10 * K, fs = 10 * K, row = 11 * K, padY = 4 * K, gap = 3 * K;
  const order = { mkt: 0, low: 1, bid: 2 }, by = new Map();
  for (const e of ends) if (e.house) (by.has(e.house) ? by.get(e.house) : by.set(e.house, []).get(e.house)).push(e);
  const boxes = [...by.values()].map(list => {
    list.sort((a, b) => order[a.kind] - order[b.kind]);
    const hh = list.length * row + padY;
    return { list, c: list[0].c, hh, y: list.reduce((a, e) => a + e.y, 0) / list.length };
  }).sort((a, b) => a.y - b.y);
  // Push apart downwards, then back up if the last box would leave the price pane.
  for (let i = 1; i < boxes.length; i++) {
    const need = (boxes[i - 1].hh + boxes[i].hh) / 2 + gap;
    if (boxes[i].y - boxes[i - 1].y < need) boxes[i].y = boxes[i - 1].y + need;
  }
  for (let i = boxes.length - 1; i >= 0; i--) {
    const lim = i === boxes.length - 1 ? pB - boxes[i].hh / 2 : boxes[i + 1].y - (boxes[i].hh + boxes[i + 1].hh) / 2 - gap;
    if (boxes[i].y > lim) boxes[i].y = lim;
  }
  const keyDash = { mkt: "3 1.5", low: "", bid: "1 2" };
  let out = `<g class="end-labels">`;
  for (const b of boxes) {
    const top = b.y - b.hh / 2, w = Math.max(...b.list.map(e => moneyShort(e.v).length)) * END_CW * K + 20 * K;
    for (const e of b.list) {
      const ty = Math.min(Math.max(e.y, top + 3 * K), top + b.hh - 3 * K);
      out += `<path d="M${gx},${e.y.toFixed(1)}L${gx + 4 * K},${e.y.toFixed(1)}L${x0},${ty.toFixed(1)}" fill="none" stroke="${b.c}" stroke-width="1" opacity=".7"/>`;
    }
    out += `<rect x="${x0}" y="${top.toFixed(1)}" width="${w.toFixed(1)}" height="${b.hh.toFixed(1)}" rx="2" fill="var(--surface-1)" stroke="${b.c}" stroke-width="1"/>` +
      `<rect x="${x0}" y="${top.toFixed(1)}" width="${3 * K}" height="${b.hh.toFixed(1)}" fill="${b.c}"/>`;
    b.list.forEach((e, i) => {
      const ty = top + padY / 2 + row * (i + 0.8), ky = ty - 3.5 * K;
      out += `<line x1="${x0 + 6 * K}" x2="${x0 + 13 * K}" y1="${ky.toFixed(1)}" y2="${ky.toFixed(1)}" stroke="${b.c}" stroke-width="1.5"${keyDash[e.kind] ? ` stroke-dasharray="${keyDash[e.kind]}"` : ""}/>` +
        `<text x="${x0 + 16 * K}" y="${ty.toFixed(1)}" font-size="${fs}" fill="${e.kind === "mkt" ? "var(--text-primary)" : b.c}" font-weight="${e.kind === "mkt" ? 600 : 400}">` +
        `<title>${esc(e.house)} ${{ mkt: "market value", low: "lowest buyout", bid: "highest bid" }[e.kind]}: ${moneyText(e.v)}</title>${esc(moneyShort(e.v))}</text>`;
    });
  }
  // Labels without a house (Classic): plain text, nudged clear of each other.
  const rest = ends.filter(e => !e.house).sort((a, b) => a.y - b.y);
  for (let i = 1; i < rest.length; i++) if (rest[i].y - rest[i - 1].y < 14) rest[i].y = rest[i - 1].y + 14;
  out += rest.map(e => `<text x="${gx + 6}" y="${e.y + 4}" font-size="11" fill="var(--text-primary)">${esc(e.name)}</text>`).join("");
  return out + `</g>`;
}
function moneyShort(c) {
  c = Math.round(c);
  const g = Math.floor(c / 10000), s = Math.floor((c % 10000) / 100), cu = c % 100;
  if (g) return s ? `${g.toLocaleString()}g ${s}s` : `${g.toLocaleString()}g`;
  if (s) return cu ? `${s}s ${cu}c` : `${s}s`;
  return `${cu}c`;
}
function fmtTime(t, span) {
  const d = new Date(t * 1000);
  if (span <= 2 * 86400) return d.toLocaleTimeString([], { hour: "numeric" });
  // Zoomed to a few days: date and hour, so ticks inside one day don't repeat the date.
  if (span <= 6 * 86400) return d.toLocaleString([], { month: "short", day: "numeric", hour: "numeric" });
  return d.toLocaleDateString([], { month: "short", day: "numeric" });
}

// ---------- price action heatmaps ----------
// "How to read it" hover text for the hour x day charts: Item Detail (Price action, Sales) and the
// F1 Prices side panels (Gold traded, Price heat). Shown as the heading's title, next to an ⓘ.
const HEAT_GRID_HOW = "Rows are dates, columns are hours of the day in your time zone. Avg row: each hour averaged over all the days shown, so it shows the usual pattern. Empty square: no scan that hour. Hover a square for its value.";
const CHART_TIPS = {
  priceAction: "Price action: this item's market value hour by hour in the chosen house. " +
    "\"vs day average\": how far each hour sat above (gold) or below (blue) that day's own average; it shows the hours it is usually cheap or dear. " +
    "\"hour over hour\": the change from the hour before; it shows when moves happen. Gray is flat. " +
    HEAT_GRID_HOW + " Colors max out at the legend ends (the 90th percentile), so one spike doesn't wash out the rest. " +
    "Use it to buy in the blue hours and list for the gold ones.",
  sales: "Sales: units of this item sold in the chosen house between one hourly scan and the next (about :30 past each hour). " +
    "Sold = stacks that shrank, plus listings that vanished with lots of time left at a believable price; ones that may have expired or look like reposts aren't counted, so it's a floor. Brighter green = more sold, dark gray = scanned, none sold. " +
    HEAT_GRID_HOW + " The brightest Avg hours are when buyers are on: the best time to have a listing up.",
  goldTraded: "Gold traded: estimated gold that changed hands per day in the chosen house (or all houses added up), last 14 days. " +
    "Each bar = units counted as sold between hourly scans × their price, scaled up to 24 hours when some hours weren't scanned; today's lighter bar is projected from the hours so far. " +
    "It's a floor: a listing posted and bought between two scans is never seen, and doubtful disappearances aren't counted. Top by gold: the items with the most gold traded a day over 7 days; click one to open it. Hover a bar for the day.",
  priceHeat: "Price heat: how prices across the whole market moved each hour in the chosen house. " +
    "Each square is the median hour-over-hour change in market value of every item with 5+ listed (an hour needs 20 such items, and a scan the hour before). " +
    "Gold = prices rose that hour, blue = fell, gray = flat. " + HEAT_GRID_HOW +
    " Blue Avg hours are when the market tends to dip (buy); gold ones when it tends to climb (list).",
};
const tipHead = key => `title="${esc(CHART_TIPS[key])}"`;
document.querySelectorAll("[data-tip]").forEach(e => { e.title = CHART_TIPS[e.dataset.tip] || ""; });
// Cells are { hour: UTC hour index, v: fraction } laid out as local date (rows) x local hour of day (columns).
function heatColor(v, scale) {
  if (v == null) return "transparent";
  const t = Math.max(-1, Math.min(1, v / scale)), a = [0x2b, 0x2a, 0x26];
  const b = t >= 0 ? [0xe0, 0xb3, 0x41] : [0x4f, 0x86, 0xe0];   // gold = up, blue = down, gray = flat
  const k = Math.abs(t);
  return `rgb(${a.map((c, i) => Math.round(c + (b[i] - c) * k)).join(",")})`;
}
// Lays out { hour, v } cells as local date (rows) x local hour of day (columns), plus an Avg row.
// opts.kind "pct" (default): diverging price moves. "sales": units sold per scanned hour, from zero up.
// opts.minScale: smallest change that gets full color (price only).
function heatGrid(cells, { label, compact = false, kind = "pct", tip = null, minScale = 0.005 }) {
  const sales = kind === "sales";
  const pctTxt = v => `${v >= 0 ? "+" : "−"}${Math.abs(v * 100).toFixed(Math.abs(v) < 0.01 ? 2 : 1)}%`;
  const n1 = v => Number.isInteger(v) ? v.toLocaleString() : v >= 100 ? Math.round(v).toLocaleString() : v.toFixed(1);
  const fmt = sales ? v => `${n1(v)} sold` : pctTxt;
  const vals = cells.map(c => Math.abs(c.v)).sort((a, b) => a - b);
  if (vals.length < 6) return `<p class="note">Not enough hourly history yet. Each scan adds a point, so this fills in over a day or two.</p>`;
  // Color scale: 90th percentile, so one spike doesn't wash out the rest
  // (price: at least 0.5%; sales: of the hours that sold anything, at least 1 unit).
  const nz = vals.filter(v => v > 0);
  const scale = sales ? Math.max(1, nz.length ? nz[Math.floor(nz.length * 0.9)] : 1) : Math.max(minScale, vals[Math.floor(vals.length * 0.9)]);
  const color = v => sales ? salesColor(v, scale) : heatColor(v, scale);
  const days = new Map(), byHour = Array.from({ length: 24 }, () => []);
  for (const c of cells) {
    const d = new Date(c.hour * 3600000), key = d.toDateString();
    if (!days.has(key)) days.set(key, { date: d, v: Array(24).fill(null) });
    days.get(key).v[d.getHours()] = c.v;
    byHour[d.getHours()].push(c.v);
  }
  const rows = [...days.values()].sort((a, b) => a.date - b.date);
  const dayLabel = d => d.toLocaleDateString([], compact ? { month: "numeric", day: "numeric" } : { weekday: "short", month: "short", day: "numeric" });
  const hourLabel = h => new Date(2000, 0, 1, h).toLocaleTimeString([], { hour: "numeric" });
  const cell = (v, title) => `<span class="hc" style="background:${color(v)}" title="${esc(title)}${v == null ? " · not scanned" : " · " + fmt(v)}"></span>`;
  let html = `<div class="heat ${compact ? "compact" : ""}" role="img" aria-label="${esc(label)}"><span></span>`;
  for (let h = 0; h < 24; h++) html += `<span class="hh">${h % (compact ? 6 : 3) === 0 ? hourLabel(h) : ""}</span>`;
  for (const r of rows) {
    html += `<span class="hd">${dayLabel(r.date)}</span>` + r.v.map((v, h) => cell(v, `${dayLabel(r.date)} ${tip ? tip(h) : hourLabel(h)}`)).join("");
  }
  const avg = byHour.map(a => a.length ? a.reduce((s, v) => s + v, 0) / a.length : null);
  html += `<span class="hd avg">Avg</span>` + avg.map((v, h) => cell(v, `Average at ${tip ? tip(h) : hourLabel(h)}`)).join("") + `</div>`;
  const best = avg.map((v, h) => [v, h]).filter(([v]) => v != null);
  const lo = best.reduce((a, b) => b[0] < a[0] ? b : a, best[0]), hi = best.reduce((a, b) => b[0] > a[0] ? b : a, best[0]);
  const sw = (sales ? [0, .1, .25, .45, .7, 1] : [-1, -.6, -.25, 0, .25, .6, 1]).map(t => `<i style="background:${color(t * scale)}"></i>`).join("");
  const ends = sales ? [`0`, `${n1(scale)}+ sold`] : [pctTxt(-scale), pctTxt(scale)];
  const words = sales ? ["quietest", "busiest"] : ["lowest", "highest"];
  return html + `<div class="heat-legend"><span>${ends[0]}</span>${sw}<span>${ends[1]}</span>
    ${best.length ? `<span class="dim">· ${words[0]} on average at ${hourLabel(lo[1])}, ${words[1]} at ${hourLabel(hi[1])}</span>` : ""}</div>`;
}
// Sales: dark gray (scanned, none sold) up to green; unscanned hours stay empty.
function salesColor(v, scale) {
  if (v == null) return "transparent";
  const k = Math.sqrt(Math.max(0, Math.min(1, v / scale))), a = [0x2b, 0x2a, 0x26], b = [0x5c, 0xc9, 0x8a];
  return `rgb(${a.map((c, i) => Math.round(c + (b[i] - c) * k)).join(",")})`;
}
function itemHeatCells(e, mode) {
  const pts = (e?.h || []).filter(p => p[2] > 0);
  if (mode === "hour") {
    const out = [];
    for (let i = 1; i < pts.length; i++) if (pts[i][0] === pts[i - 1][0] + 1) out.push({ hour: pts[i][0], v: pts[i][2] / pts[i - 1][2] - 1 });
    return out;
  }
  // vs day average: each hour against the mean of its own local day.
  const byDay = new Map();
  for (const p of pts) {
    const key = new Date(p[0] * 3600000).toDateString();
    if (!byDay.has(key)) byDay.set(key, []);
    byDay.get(key).push(p);
  }
  return [...byDay.values()].filter(day => day.length >= 3).flatMap(day => {
    const mean = day.reduce((s, p) => s + p[2], 0) / day.length;
    return day.map(p => ({ hour: p[0], v: p[2] / mean - 1 }));
  });
}
function initItemHeat(hist, r) {
  const sel = document.getElementById("heat-house");
  const listed = state.houses.filter(h => (hist[h.id]?.h || []).length);
  if (!listed.length) { document.getElementById("heat").innerHTML = `<p class="note">No hourly history for this item yet.</p>`; return; }
  // Default to the house with the most units right now.
  const top = listed.slice().sort((a, b) => (r.per[b.idx]?.[3] || 0) - (r.per[a.idx]?.[3] || 0))[0];
  sel.innerHTML = listed.map(h => `<option value="${h.id}" ${h === top ? "selected" : ""}>${esc(h.name)}</option>`).join("");
  let mode = "day";
  const draw = () => {
    const h = state.houses.find(x => String(x.id) === sel.value);
    document.getElementById("heat").innerHTML = heatGrid(itemHeatCells(hist[h.id], mode), {
      label: `${r.name}, ${h.name}: market value ${mode === "day" ? "against each day's average" : "change from the hour before"}, by hour of day and date`,
    });
  };
  sel.onchange = draw;
  document.querySelectorAll("[data-heat]").forEach(b => b.onclick = () => {
    document.querySelectorAll("[data-heat]").forEach(x => x.setAttribute("aria-pressed", x === b));
    mode = b.dataset.heat; draw();
  });
  draw();
}
// ---------- sales heat map (hourly units sold, velocity.py "s" rows + meta "vhours") ----------
const SALES_HEAT_MIN = 5;   // fewer sales than this in a house: no pattern to show yet
function salesHeatCells(e, scanned) {
  const sold = new Map((e?.s || []).map(([h, n]) => [h, n]));
  return scanned.map(h => ({ hour: h, v: sold.get(h) || 0 }));
}
// Pearson r between units sold in an hour and the lowest buyout that hour against its local day's
// average. Lowest buyout, not market value: market value mixes in recent sale prices.
function salesPriceCorr(e, scanned) {
  const price = new Map(itemHeatCells({ h: (e?.h || []).map(p => [p[0], p[1], p[1], p[3]]) }, "day").map(c => [c.hour, c.v]));
  const sold = new Map((e?.s || []).map(([h, n]) => [h, n]));
  const xs = [], ys = [];
  for (const h of scanned) if (price.has(h)) { xs.push(price.get(h)); ys.push(sold.get(h) || 0); }
  const n = xs.length;
  if (n < 48) return null;
  const mx = xs.reduce((a, b) => a + b, 0) / n, my = ys.reduce((a, b) => a + b, 0) / n;
  let sxy = 0, sxx = 0, syy = 0;
  for (let i = 0; i < n; i++) { sxy += (xs[i] - mx) * (ys[i] - my); sxx += (xs[i] - mx) ** 2; syy += (ys[i] - my) ** 2; }
  return sxx && syy ? { r: sxy / Math.sqrt(sxx * syy), n } : null;
}
function initSalesHeat(hist, r) {
  const sel = document.getElementById("vheat-house"), el = document.getElementById("vheat");
  const vh = state.meta?.vhours || {};
  const houses = state.houses.filter(h => (vh[h.id] || []).length);
  if (!houses.length) { el.innerHTML = `<p class="note">Hourly sales start with the next hourly scan after this update, then fill in over a few days.</p>`; return; }
  // Default to the house that sold the most of this item.
  const soldIn = h => (hist[h.id]?.s || []).reduce((a, x) => a + x[1], 0);
  const top = houses.slice().sort((a, b) => soldIn(b) - soldIn(a))[0];
  sel.innerHTML = houses.map(h => `<option value="${h.id}" ${h === top ? "selected" : ""}>${esc(h.name)}</option>`).join("");
  const draw = () => {
    const h = state.houses.find(x => String(x.id) === sel.value), e = hist[h.id];
    const scanned = (vh[h.id] || []).map(x => x[0]);
    const total = soldIn(h), days = new Set(scanned.map(x => new Date(x * 3600000).toDateString())).size;
    const span = `${total.toLocaleString()} sold in ${scanned.length} scanned hours`;
    if (total < SALES_HEAT_MIN) {
      el.innerHTML = `<p class="note">Too few sales yet for an hourly pattern in ${esc(h.name)} (${span}).</p>`;
      return;
    }
    const t30 = hr => new Date(2000, 0, 1, hr, 30).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    const tip = hr => `${t30((hr + 23) % 24)} – ${t30(hr)}`;
    const corr = salesPriceCorr(e, scanned);
    const v = velocityStats(e, h.id);
    const notes = [`${span}. Each cell is the units sold between two hourly scans (about :30 past each hour); dark gray = scanned, none sold; empty = not scanned.`];
    if (days < 7) notes.push(`Only ${days} day${days === 1 ? "" : "s"} of hourly scans so far, so one busy hour can set the pattern; it firms up over a week or two.`);
    if (corr) notes.push(`Hour by hour, sales vs lowest buyout against that day's average: r = ${corr.r.toFixed(2)} over ${corr.n} hours (${Math.abs(corr.r) < 0.2 ? "no clear link"
      : corr.r < 0 ? "more sales when it's cheaper than usual for the day" : "more sales when it's dearer than usual for the day"}).`);
    if (v && v.cut1h != null && v.cut1h >= 0.5) notes.push(`Most cheapest listings here are undercut within an hour. Reposts in a fast undercut war can be counted as sales, so these counts may run high.`);
    el.innerHTML = heatGrid(salesHeatCells(e, scanned), {
      kind: "sales", tip,
      label: `${r.name}, ${h.name}: units sold per hour, by hour of day and date`,
    }) + `<p class="note">${notes.join(" ")}</p>`;
  };
  sel.onchange = draw;
  draw();
}
function renderMarketHeat() {
  const sel = document.getElementById("heat-market-house"), el = document.getElementById("side-heat");
  const hm = state.heat;
  if (!hm?.pct) { el.innerHTML = `<div class="empty">Starts after the next hourly update.</div>`; return; }
  if (!sel.options.length) sel.innerHTML = state.houses.map(h => `<option value="${h.id}">${esc(h.name)}</option>`).join("");
  const hi = hm.houses.indexOf(+sel.value), name = state.houses.find(h => h.id === +sel.value)?.name || "";
  // Older files held a median in tenths of a percent; newer ones a trimmed mean, with "unit".
  const unit = hm.unit || 1000;
  const cells = (hm.pct[hi] || []).map((v, i) => v == null ? null : { hour: hm.from + i, v: v / unit }).filter(Boolean);
  // Market-wide drift is small (a few tenths of a percent an hour), so color from 0.1% up.
  el.innerHTML = heatGrid(cells, { compact: true, minScale: 0.001, label: `${name}: average hour-over-hour change in market value across items, by hour of day and date` }) +
    `<p class="note">Average hour-over-hour change in market value across items with 5+ listed, leaving out the biggest 10% of moves each way.</p>`;
}

// ---------- outside sales seeds (sales_seed.py) ----------
// Until a house has 72 h of our own snapshots, sales come from outside: "wa" = WoWAuctions,
// this house's last 7 days; "tsm" = TradeSkillMaster's US region figures via Umbral Market.
const SEED_MIN_HOURS = 72;
const SEED_SRC = {
  wa: { short: "WoWAuctions", tip: "WoWAuctions.net, WoW Forever Normal, this house, last 7 days" },
  tsm: { short: "TSM", tip: "TradeSkillMaster US region figures, via Umbral Market (average for one house; the same for every house)" },
  tsm_s: { short: "TSM · split", tip: "TradeSkillMaster's US region figure (via Umbral Market), split between houses by each house's share of the sales we've seen ourselves" },
  seed: { short: "WA", tip: "WoWAuctions (WoW Forever Normal, this house) for tracked items; our own snapshots for the rest" },
};
function seedTag(src) {
  const s = SEED_SRC[src];
  return s ? ` <span class="src seed" title="Until our own tracking has ${SEED_MIN_HOURS} h of this house: ${esc(s.tip)}">${esc(s.short)}</span>` : "";
}
function ownHours(hid) {
  const today = Math.floor(Date.now() / 86400000);
  return (state.meta.velocity?.[hid] || []).filter(([d]) => d > today - 7).reduce((s, [, n]) => s + n, 0);
}
// Seed row "sd": [day, sold_per_day, through, expired_share, avg_sale, source], or null when our own data rules.
function seedFor(e, hid) {
  const today = Math.floor(Date.now() / 86400000);
  const sd = e?.sd;
  return sd && sd[0] >= today - 3 && ownHours(hid) < SEED_MIN_HOURS ? sd : null;
}

// ---------- velocity and listings (item detail) ----------
// History rows "v": [day, sold, value, sure, expired, cancelled, added, sell hist x6, undercut hist x7]
const HOUR_BUCKETS = ["1 h or less", "1–3 h", "3–6 h", "6–12 h", "12–24 h", "over 24 h"];
function velocityStats(e, hid) {
  const today = Math.floor(Date.now() / 86400000);
  const hours = (state.meta.velocity?.[hid] || []).filter(([d]) => d > today - 7).reduce((s, [, n]) => s + n, 0);
  if (!hours) return null;
  const t = new Array(19).fill(0);
  for (const r of e?.v || []) if (r[0] > today - 7) r.slice(1).forEach((x, i) => { t[i] += x; });
  const perDay = 24 / hours;
  const gone = t[0] + t[3] + t[4];
  const median = (hist, labels) => {
    const n = hist.reduce((a, b) => a + b, 0);
    if (!n) return null;
    let seen = 0;
    for (let i = 0; i < hist.length; i++) { seen += hist[i]; if (seen >= n / 2) return labels[i]; }
  };
  const cut = t.slice(12, 19), watched = cut.reduce((a, b) => a + b, 0);
  return {
    hours, sales: t[0], few: t[0] < MIN_SALES, soldDay: t[0] * perDay, valueDay: t[1] * perDay, avg: t[0] ? t[1] / t[0] : null, sure: t[2],
    through: gone ? t[0] / gone : null, addedDay: t[5] * perDay, cancelledDay: t[4] * perDay, expiredDay: t[3] * perDay,
    sellTime: median(t.slice(6, 12), HOUR_BUCKETS),
    cutTime: median(cut, [...HOUR_BUCKETS, "rarely"]), cut1h: watched ? cut[0] / watched : null,
  };
}
function num1(v) { return v == null ? `<span class="dim">–</span>` : v >= 100 ? Math.round(v).toLocaleString() : v.toFixed(1); }
// Seeds are WoWAuctions rows (WoW Forever Normal, this house); TSM figures are no longer used
// (not Forever-specific). Where we've seen a few sales in this house, our own sale price and
// sell-through win over the seed's.
const OWN_RATE_MIN_SALES = 3;
function houseVelocity(hist, h) {
  const sd = seedFor(hist[h.id], h.id);
  if (!sd) return velocityStats(hist[h.id], h.id);
  const own = velocityStats(hist[h.id], h.id);
  const src = sd[5] === "tsm" && sd.length > 6 ? "tsm_s" : sd[5];
  const ownRates = own && own.soldDay * own.hours / 24 >= OWN_RATE_MIN_SALES;
  const avg = ownRates ? own.avg : sd[4];
  return { seed: src, hours: ownHours(h.id), soldDay: sd[1], valueDay: avg != null ? sd[1] * avg : null, avg,
    through: ownRates ? own.through : sd[2], expiredShare: sd[3],
    rateSrc: ownRates ? null : sd[5] };
}
// Same rule as the Investments "Thin" label: under 2 sold a day, or under 30% of leaving listings bought.
function marketDepth(hist, h) {
  const v = houseVelocity(hist, h);
  if (!v || v.soldDay == null || v.few) return "unknown";
  return v.soldDay < 2 || (v.through != null && v.through < 0.3) ? "thin" : "real";
}
// House cards: average units sold per 24 h and per hour, from the same figures as the
// velocity table's "Avg sold per day · 7d" (per hour = per day ÷ 24, the hourly scans' average).
const SALES_RATE_TIP = "Average units sold, from the last 7 days of hourly snapshots (same figure as Avg sold per day in the Velocity table below). Sales listed and bought within the same hour are missed, so this is a floor.";
function fillSalesRates(hist) {
  const per = new Map(state.houses.map(h => [String(h.id), houseVelocity(hist, h)]));
  for (const dd of document.querySelectorAll("#detail-body .sales-rate")) {
    const x = per.get(dd.dataset.hid), n = dd.dataset.per === "1" ? 1 / 24 : 1;
    if (!x || x.soldDay == null) dd.innerHTML = `<span class="dim">no data yet</span>`;
    else if (!x.seed && x.few) { dd.title = FEW_TIP(x.sales); dd.innerHTML = `<span class="dim">too few sales yet</span>`; }
    else {
      dd.title = x.seed ? "WoWAuctions figure (this house, last 7 days) until our own tracking has 72 h" : `7-day average from ${x.hours} scanned hours`;
      dd.innerHTML = `${num1(x.soldDay * n)} <span class="dim">sold</span>${x.seed ? seedTag(x.seed) : ""}`;
    }
  }
}
function velocityPanel(hist) {
  const per = state.houses.map(h => houseVelocity(hist, h));
  if (per.every(x => !x)) return `<p class="note">Velocity starts building two hourly updates after this feature went live. Check back in a few hours.</p>`;
  const SEEDED = new Set(["Avg sold per day · 7d", "Avg gold traded per day · 7d", "Avg sale price", "Sell-through"]);
  const RATES = new Set(["Avg sale price", "Sell-through"]);
  const PER_DAY = new Set(["Avg sold per day · 7d", "Avg gold traded per day · 7d"]);
  const cell = (f, label) => per.map(x => !x?.seed && x?.few && PER_DAY.has(label) ? fewCell(x.sales) : `<td class="num"${x?.hours && !x.seed ? ` title="7-day figure from ${x.hours} scanned hours"` : ""}>${!x || (x.seed && !SEEDED.has(label)) ? `<span class="dim">–</span>`
    : x.seed && label === "Avg sold per day · 7d" ? `${num1(x.soldDay)}${seedTag(x.seed)}`
    : x.seed && RATES.has(label) && x.rateSrc ? `${f(x)}${seedTag(x.rateSrc)}` : f(x)}</td>`).join("");
  const pctv = v => v == null ? `<span class="dim">–</span>` : `${Math.round(v * 100)}%`;
  const txt = v => v == null ? `<span class="dim">–</span>` : esc(v);
  const rows = [
    ["Avg sold per day · 7d", "At least this many units a day. Sales are inferred from listings that vanished or shrank between hourly snapshots.", x => `≥ ${num1(x.soldDay)}`],
    ["Avg gold traded per day · 7d", "Estimated gold paid per day for the sales counted (sold per day × their prices). A floor, like sales.", x => x.valueDay == null ? `<span class="dim">–</span>` : money(Math.round(x.valueDay))],
    ["Avg sale price", "Average price per unit of the sales counted", x => x.avg == null ? `<span class="dim">–</span>` : money(x.avg)],
    ["Sell-through", "Units sold out of all units that left the house (sold, expired or cancelled)", x => pctv(x.through)],
    ["Time to sell", "Median time from first seen to sold", x => txt(x.sellTime)],
    ["Undercut after", "Median time until a cheaper listing appears, for listings posted as the cheapest", x => txt(x.cutTime)],
    ["Undercut within 1 h", "Share of cheapest-when-posted listings beaten by a newer, cheaper one within an hour", x => pctv(x.cut1h)],
    ["New units per day", "Units newly listed", x => num1(x.addedDay)],
    ["Expired per day", "Units that ran out of time", x => num1(x.expiredDay)],
    ["Cancelled per day", "Units pulled without selling, including reposts at a lower price", x => num1(x.cancelledDay)],
  ];
  const hrs = per.map(x => x ? x.hours : 0);
  return `<div class="scroll"><table class="grid vel"><thead><tr><th></th>${state.houses.map(h => `<th class="num" title="${esc(houseTitle(h))}">${swatch(h)}${esc(h.name)}</th>`).join("")}</tr></thead>
    <tbody>${rows.map(([label, tip, f]) => `<tr><th scope="row" title="${esc(tip)}">${label}</th>${cell(f, label)}</tr>`).join("")}</tbody></table></div>
    <p class="note">Based on ${hrs.map((n, i) => `${n} h in ${esc(state.houses[i].name)}`).join(", ")} of snapshots. Hourly snapshots miss anything listed and bought within the same hour, so sales are a floor.${per.some(x => x?.seed)
      ? ` Houses with under ${SEED_MIN_HOURS} h show outside sales figures instead, tagged by source, until our own tracking takes over: WoWAuctions (WoW Forever Normal, that house, last 7 days). Its sale price and sell-through give way to our own once we've seen a few sales in that house.` : ""}</p>`;
}
function listingsPanel(hist, r) {
  const cols = state.houses.map(h => {
    const levels = hist[h.id]?.l;
    const p = r.per[h.idx];
    if (!levels || !levels.length) return `<div class="book"><div class="label">${swatch(h)}${esc(h.name)}</div><p class="note">Not listed</p></div>`;
    const shown = levels.reduce((s, l) => s + l[1], 0);
    const more = p && p[3] > shown ? `<p class="note">${(p[3] - shown).toLocaleString()} more units at higher prices</p>` : "";
    return `<div class="book"><div class="label">${swatch(h)}${esc(h.name)} <span class="dim">${p ? `${p[3].toLocaleString()} units · ${p[4].toLocaleString()} listings` : ""}</span></div>
      <div class="book-scroll"><table class="grid"><thead><tr><th class="num">Price each</th><th class="num">Qty</th><th class="num" title="Number of listings at this price">Lst</th></tr></thead><tbody>
      ${levels.map(l => `<tr><td class="num">${money(l[0])}</td><td class="num">${l[1].toLocaleString()}</td><td class="num dim">${l[2].toLocaleString()}</td></tr>`).join("")}
      </tbody></table></div>${more}</div>`;
  });
  return `<div class="books">${cols.join("")}</div>${bidsPanel(hist, r)}`;
}
// Ask (lowest buyout) minus bid (highest bid), and as a share of the ask.
function spreadText(ask, bid) { const d = ask - bid; return `${d < 0 ? "−" : ""}${moneyText(Math.abs(d))} · ${Math.round(d / ask * 100)}%`; }
// Current bids (collector/bids.py): gear auctions only. Each bid is on one seller's auction, beside its buyout.
const BID_LEFT = ["< 30 min", "30 min – 2 h", "2 – 12 h", "12 – 48 h"];
function bidsPanel(hist, r) {
  const any = state.houses.some(h => hist[h.id]?.b?.length);
  if (!any) return `<p class="note bids-none">No bids on ${esc(r.name)} in the last scan. Only gear auctions take bids; stackable goods are buyout only.</p>`;
  const cols = state.houses.map(h => {
    const rows = hist[h.id]?.b || [];
    if (!rows.length) return `<div class="book"><div class="label">${swatch(h)}${esc(h.name)} bids</div><p class="note">No bids</p></div>`;
    const units = rows.reduce((a, b) => a + b[1], 0), ask = hist[h.id]?.l?.[0]?.[0], bid = rows[0][0];
    return `<div class="book"><div class="label">${swatch(h)}${esc(h.name)} bids <span class="dim">${rows.length} auction${rows.length === 1 ? "" : "s"} · ${units.toLocaleString()} units</span></div>
      <div class="ask-bid"><span>Buyout <b>${ask ? money(ask) : "–"}</b></span><span>Bid <b>${money(bid)}</b></span><span title="Lowest buyout minus highest bid">Spread <b>${ask ? spreadText(ask, bid) : "–"}</b></span></div>
      <div class="book-scroll"><table class="grid"><thead><tr><th class="num" title="Current bid per unit, or the starting bid if nobody has bid yet">Bid each</th><th class="num">Qty</th><th class="num" title="Buyout per unit on the same auction">Buyout</th><th class="num" title="Time left at the last hourly scan">Left</th></tr></thead><tbody>
      ${rows.map(b => `<tr><td class="num">${money(b[0])}</td><td class="num">${b[1].toLocaleString()}</td><td class="num">${b[2] ? money(b[2]) : `<span class="dim">none</span>`}</td><td class="num dim">${BID_LEFT[b[3]] ?? "?"}</td></tr>`).join("")}
      </tbody></table></div></div>`;
  });
  return `<h4 class="bids-head">Current bids <span class="dim">highest first · from the last hourly scan</span></h4><div class="books">${cols.join("")}</div>`;
}

// ---------- gold traded (side panel) ----------
// market.json: days {house: [[day, hours, units, value, sure_units], ...]}, top {house: [[item, copper/day, units/day], ...]}
function gold(c) { return c == null ? "–" : `${Math.round(c / 10000).toLocaleString()}<span class="gold">g</span>`; }
function renderMarket() {
  const el = document.getElementById("side-market");
  const m = state.market;
  const sel = document.getElementById("market-house");
  if (!sel.options.length) sel.innerHTML = (state.houses.length > 1 ? `<option value="all">All shown</option>` : "") +
    state.houses.map(h => `<option value="${h.id}">${esc(h.name)}</option>`).join("");
  const ids = sel.value === "all" ? state.houses.map(h => String(h.id)) : [sel.value];
  // Houses with under 72 h of our own tracking: an estimate from outside sales figures.
  const seeds = ids.map(id => m?.seed?.[id]).filter(Boolean);
  const name0 = id => state.items[id]?.[0] || `Item ${id}`;
  const seedBlock = !seeds.length ? "" : (() => {
    const value = seeds.reduce((a, x) => a + x.value, 0), units = seeds.reduce((a, x) => a + x.units, 0);
    const top = ids.length === 1 ? seeds[0].top : null;
    return `<div class="mkt-nums"><div><div class="sub">Estimated per day${seedTag("seed")}</div><div class="big">${gold(value)}</div></div>
      <div><div class="sub">Units per day</div><div class="big">${Math.round(units).toLocaleString()}</div></div></div>
      ${top ? `<div class="sub">Top by gold${seedTag("seed")}</div>${top.slice(0, 5).map(([id, v, u]) =>
        `<div class="mini" data-open="${id}"><span class="name">${esc(name0(id))}</span><span class="val">${gold(v)}/day <span class="dim">${u >= 100 ? Math.round(u).toLocaleString() : u} sold</span></span></div>`).join("")}` : ""}
      <p class="note">${seeds.length === ids.length ? "" : "Some houses only. "}From WoWAuctions sales figures (WoW Forever Normal, that house) until we have our own tracking.</p>`;
  })();
  if (!m || !m.days || !Object.keys(m.days).length) {
    el.innerHTML = seedBlock || `<div class="empty">Starts after two hourly updates with velocity tracking.</div>`;
    return;
  }
  // Per day: sum each house's estimate (value scaled to 24 h of coverage).
  const byDay = {};
  for (const id of ids) for (const [d, hrs, units, value] of m.days[id] || []) {
    if (!hrs) continue;
    const x = byDay[d] ||= { d, value: 0, units: 0, hrs: 0, n: 0 };
    x.value += value * 24 / hrs; x.units += units * 24 / hrs; x.hrs += hrs; x.n += 1;
  }
  const today = Math.floor(Date.now() / 86400000);
  const days = Object.values(byDay).filter(x => x.d > today - 14).sort((a, b) => a.d - b.d);
  if (!days.length) { el.innerHTML = seedBlock || `<div class="empty">No recent data.</div>`; return; }
  const last = days[days.length - 1];
  const full = days.filter(x => x.d < today && x.d > today - 8);
  const avg = full.length ? full.reduce((s, x) => s + x.value, 0) / full.length : null;
  const w = 260, h = 64, gap = 2, n = 14, bw = (w - gap * (n - 1)) / n;
  const max = Math.max(...days.map(x => x.value)) || 1;
  const dayName = d => new Date(d * 86400000).toLocaleDateString([], { month: "short", day: "numeric", timeZone: "UTC" });
  const bars = days.map(x => {
    const i = n - 1 - (today - x.d), bh = Math.max(2, x.value / max * (h - 4));
    const partial = x.d === today;
    return `<rect x="${(i * (bw + gap)).toFixed(1)}" y="${(h - bh).toFixed(1)}" width="${bw.toFixed(1)}" height="${bh.toFixed(1)}" rx="2" class="${partial ? "bar partial" : "bar"}"><title>${dayName(x.d)}: about ${Math.round(x.value / 10000).toLocaleString()}g, ${Math.round(x.units).toLocaleString()} units${partial ? " (today, projected from hours so far)" : ""}</title></rect>`;
  }).join("");
  const top = ids.length === 1 && !m.seed?.[ids[0]] ? (m.top?.[ids[0]] || []) : null;
  const name = id => state.items[id]?.[0] || `Item ${id}`;
  el.innerHTML = `
    <div class="mkt-nums">
      <div><div class="sub">${last.d === today ? "Today, projected" : dayName(last.d)}</div><div class="big">${gold(last.value)}</div></div>
      <div><div class="sub">7-day average</div><div class="big">${avg == null ? `<span class="dim">–</span>` : gold(avg)}</div></div>
    </div>
    <svg class="mkt-bars" viewBox="0 0 ${w} ${h}" width="100%" role="img" aria-label="Estimated gold traded per day, last 14 days">${bars}</svg>
    <div class="mkt-axis dim"><span>${dayName(today - 13)}</span><span>today</span></div>
    ${top ? `<div class="sub">Top by gold · 7d</div>${top.slice(0, 5).map(([id, v, u]) =>
      `<div class="mini" data-open="${id}"><span class="name">${esc(name(id))}</span><span class="val">${gold(v)}/day <span class="dim">${u >= 100 ? Math.round(u).toLocaleString() : u} sold</span></span></div>`).join("") || `<div class="empty">None yet.</div>`}` : ""}
    <p class="note">${seedBlock ? "Bars: our own tracking so far. " : ""}Estimated from listings that sold between hourly snapshots, so it's a floor. Hover a bar for the day.</p>${seedBlock}`;
}

// ---------- crafting ----------
// crafting.json calc row: [cost, sell, profit, sold_per_day, make, make_profit, flags]
const PROFESSIONS = ["Alchemy", "Blacksmithing", "Cooking", "Enchanting", "Engineering", "First Aid",
  "Fishing", "Herbalism", "Leatherworking", "Mining", "Skinning", "Tailoring"];
state.levels = JSON.parse(localStorage.getItem("profLevels") || "{}");
// Profession chips, each followed by a skill box once picked. Rebuilt only when the
// picks change, so typing in a skill box keeps its focus.
function renderProfChips() {
  const list = state.craft?.professions?.length ? state.craft.professions : PROFESSIONS;
  document.getElementById("craft-profs").innerHTML = `<span class="dim">PROFESSIONS</span>` + list.map(p => {
    const on = state.profs.has(p);
    return `<span class="prof"><button class="fk chip" data-prof="${esc(p)}" aria-pressed="${on}">${esc(p)}</button><label class="lvl" title="Your current ${esc(p)} skill. Typing a level also picks the profession."><span class="sr-only">${esc(p)} skill</span><input type="number" min="1" max="300" placeholder="lvl" data-level="${esc(p)}" value="${state.levels[p] ?? ""}"></label></span>`;
  }).join("");
}
// [skill needed | null, yellow, grey] -> difficulty at level L: 0 orange, 1 yellow, 2 green, 3 grey, null unknown
function difficulty(sk, L) {
  if (!sk || L == null) return null;
  const [, y, g] = sk;
  if (y == null || g == null) return null;
  if (L >= g) return 3;
  if (L >= Math.round((y + g) / 2)) return 2;
  if (L >= y) return 1;
  return 0;
}
async function renderCraft() {
  const tbody = document.querySelector("#craft-table tbody");
  const hsel = document.getElementById("craft-house");
  if (!hsel.options.length && state.houses.length) hsel.innerHTML = state.houses.map(h =>
    `<option value="${h.id}">${esc(h.name)}</option>`).join("");
  if (!document.querySelector("#craft-profs .prof")) renderProfChips();
  if (!state.craft || state.craft.missing) {
    tbody.innerHTML = `<tr><td colspan="10" class="dim">Loading recipes…</td></tr>`;
    await loadCraft();
    if (!state.craft.missing) renderProfChips();
  }
  const c = state.craft;
  if (c.missing || !c.recipes) {
    tbody.innerHTML = `<tr><td colspan="10" class="dim">Recipes appear after the next hourly update.</td></tr>`;
    return;
  }
  document.getElementById("craft-asof").textContent = c.hour ? `prices ${timeAgo(c.hour * 3600)}` : "";
  // Best Use (bestuse.js) shares the professions, house and checkboxes above, and draws its own view.
  if (state.craftMode === "best" && typeof renderBestUse === "function") return renderBestUse();
  if (!state.profs.size) {
    tbody.innerHTML = `<tr><td colspan="10" class="dim">Pick one or more professions above, and type your skill in each to see only what you can craft.</td></tr>`;
    return;
  }
  const hid = hsel.value;
  const calc = c.calc[hid] || {};
  const minProfit = (+document.getElementById("craft-min").value || 0) * 10000;
  const keep = craftFilter(hid);
  const rows = Object.entries(calc).map(([rid, x]) => ({ rid, rec: c.recipes[rid], x }))
    .filter(({ rec }) => rec && state.profs.has(rec[1]))
    .filter(keep)
    .filter(({ x }) => x[2] == null ? !craftOpt("complete") : x[2] >= minProfit)
    .sort(craftSort);
  tbody.innerHTML = rows.slice(0, 300).map(r => craftRow(r, hid)).join("") ||
    `<tr><td colspan="10" class="dim">No recipes match. Try a lower minimum profit, a higher skill, or untick "Only items that sell".</td></tr>`;
}
// F5's checkboxes are the one source for these settings; the item window's Crafting view shows copies.
const craftOpt = k => document.getElementById(`craft-${k}`).checked;
const craftLevel = p => { const v = +state.levels[p]; return v > 0 ? v : null; };
// Filters shared by F5 and the item window: skill, missing prices, items that sell. Not min profit or
// professions, which each view applies itself. A later "recipes this character knows" filter fits here.
function craftFilter(hid) {
  const c = state.craft, skill = craftOpt("skill"), complete = craftOpt("complete"), selling = craftOpt("selling");
  return ({ rid, rec, x }) => {
    if (!x) return !complete;
    const sk = c.skills?.[rid], L = craftLevel(rec[1]);
    if (skill && L != null && sk && sk[0] != null && L < sk[0]) return false;
    if (complete && (x[6] & 3)) return false;
    // Sales data builds up over the first hours; until a house has it, keep every recipe.
    return !selling || x[3] == null || x[3] >= 1;
  };
}
const craftSort = (a, b) => (b.x?.[5] ?? -Infinity) - (a.x?.[5] ?? -Infinity) || (b.x?.[2] ?? -Infinity) - (a.x?.[2] ?? -Infinity);
const CRAFT_DIFF = [["orange", "Orange: always a skill-up"], ["yellow", "Yellow: usually a skill-up"], ["green", "Green: sometimes a skill-up"], ["grey", "Grey: no skill-up"]];
function craftSkillCell(rid, prof) {
  const sk = state.craft.skills?.[rid];
  const d = difficulty(sk, craftLevel(prof));
  const need = !sk ? `<span class="dim">–</span>` : sk[0] == null ? `<span class="dim" title="Taught by a trainer; Umbral Market lists no learn level">trainer</span>` : sk[0];
  return d == null ? need : `<span class="diff ${CRAFT_DIFF[d][0]}" title="${CRAFT_DIFF[d][1]} at your skill">●</span> ${need}`;
}
const craftName = id => state.items[id]?.[0] || state.craft?.names?.[id] || `Item ${id}`;
// One F5 table row. `uses`: the item window's "Used in" table, which adds a Needs column, links the
// product and highlights that item in the materials line.
function craftRow({ rid, rec, x }, hid, uses = null) {
  const c = state.craft, prices = c.reagents?.[hid] || {};
  const [, prof, product, makes, reagents] = rec;
  const seeded = c.sold_src?.[hid] === "seed";  // outside sales figures until our own tracking has 72 h
  const info = state.items[product];
  const item = { id: product, name: info?.[0] || rec[0], quality: info?.[1] || "COMMON", icon: info?.[4] || "" };
  const mats = reagents.map(([id, q]) => `${q}× ${id === uses ? `<b class="ck-this">${esc(craftName(id))}</b>` : esc(craftName(id))} <span class="dim">${prices[id] != null ? moneyText(prices[id]) : "no price"}</span>`).join(" · ");
  const margin = x[2] != null && x[0] ? x[2] / x[0] : null;
  const flag = x[6] & 4 ? `<span class="dim" title="Fewer than ${MIN_SALES} sales of this item seen in this house so far, so no per-day figure or suggested quantity yet">too few sales yet</span>` : "";
  return `<tr ${uses != null ? "data-open" : "data-id"}="${product}"><td><div>${itemCell(item)}${makes !== 1 ? ` <span class="dim">×${makes}</span>` : ""}</div><div class="mats">${mats}</div></td>
      ${uses != null ? `<td class="num ck-this">${reagents.find(([id]) => id === uses)?.[1] ?? "–"}</td>` : ""}<td class="dim hide-sm">${esc(prof)}</td><td class="num">${craftSkillCell(rid, prof)}</td><td class="num">${money(x[0])}</td><td class="num">${x[1] == null ? `<span class="dim">not listed</span>` : money(x[1])}</td>
      <td class="num ${x[2] > 0 ? "good" : ""}">${x[2] == null ? "–" : (x[2] < 0 ? "−" + money(-x[2]) : money(x[2]))}</td>
      <td class="num hide-sm">${margin == null ? "–" : `${Math.round(margin * 100)}%`}</td>
      <td class="num">${x[3] == null ? flag || "–" : seeded ? `${num1(x[3])}${seedTag("seed")}` : `≥ ${num1(x[3])}`}</td><td class="num">${x[4] ?? "–"}</td>
      <td class="num ${x[5] > 0 ? "good" : ""}">${x[5] ? money(x[5]) : "–"}</td></tr>`;
}
let craftLoading = null;
async function loadCraft() {
  if (state.craft && !state.craft.missing) return state.craft;
  craftLoading ||= getJSON("data/crafting.json").catch(() => ({ missing: true })).then(c => { craftLoading = null; return state.craft = c; });
  return craftLoading;
}

// ---------- wiring ----------
// Item window: a click outside it (on the dimmed backdrop) closes it, like Esc and Back.
document.getElementById("detail").addEventListener("click", e => {
  const d = e.currentTarget, r = d.getBoundingClientRect();
  if (e.target === d && (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom)) d.close();
});
// Phones: start with the filters folded so the table is on the first screen.
if (window.matchMedia?.("(max-width: 700px)").matches) document.getElementById("filters").open = false;
// ---------- visitor stats (Umami) ----------
// Umami sees one page, so each tab is sent as its own page (/wow-forever-dashboard/invest and so on) and opening an
// item window as an "Item opened" event with the item's name. Nothing from the watchlist, portfolio, trades or sync
// code is sent. If the script is blocked or slow to load, calls wait for it or are dropped.
function umamiDo(fn) {
  const ready = () => typeof window.umami?.track === "function";
  if (ready()) { try { fn(window.umami); } catch {} return; }
  document.getElementById("umami-js")?.addEventListener("load", () => { if (ready()) try { fn(window.umami); } catch {} }, { once: true });
}
function statsPage(btn) {
  const view = btn.dataset.view, base = location.pathname.replace(/[^/]*$/, "");
  const label = btn.textContent.replace(/^F\d+/, "").trim();
  umamiDo(u => u.track(p => ({ ...p, url: `${base}${view}`, title: `${btn.querySelector("b")?.textContent || ""} ${label} · WoW Forever AH`.trim() })));
}
const tabButtons = document.querySelectorAll('.tabs [role="tab"]');
function showView(btn) {
  if (btn.dataset.view !== state.view) statsPage(btn);
  tabButtons.forEach(x => x.setAttribute("aria-selected", x === btn));
  document.querySelectorAll("#mbar [data-mview]").forEach(x => x.setAttribute("aria-current", x.dataset.mview === btn.dataset.view ||
    (x.dataset.mview === "more" && ["gaps", "craft", "invest", "sectors"].includes(btn.dataset.view)) ? "page" : "false"));
  const more = document.getElementById("mbar-more");
  if (more) more.hidden = true;
  state.view = btn.dataset.view;
  document.querySelectorAll(".view").forEach(v => v.hidden = v.id !== `view-${btn.dataset.view}`);
  // The side panels (flips, movers, heat, gold traded, watchlist) belong to Prices; other tabs get the full width.
  document.querySelector(".col-side").hidden = btn.dataset.view !== "prices";
  if (btn.dataset.view === "invest") renderInvest();
  if (btn.dataset.view === "craft") renderCraft();
  if (btn.dataset.view === "flips") renderSpreads();
  if (btn.dataset.view === "sectors") renderSectors();
  if (btn.dataset.view === "trades") renderTrades();
  if (btn.dataset.view === "news") renderNews();
}
tabButtons.forEach(b => b.onclick = () => showView(b));
// The landing pageview: the tab the page opens on (News).
statsPage([...tabButtons].find(b => b.dataset.view === state.view) || tabButtons[0]);
// Phones: a bottom bar in place of the F-key tabs. More opens the rest of the views.
document.getElementById("mbar")?.addEventListener("click", e => {
  const b = e.target.closest("[data-mview]");
  if (!b) return;
  if (b.dataset.mview === "more") { const m = document.getElementById("mbar-more"); m.hidden = !m.hidden; return; }
  const tab = [...tabButtons].find(t => t.dataset.view === b.dataset.mview);
  if (tab) { showView(tab); window.scrollTo({ top: 0 }); }
});
document.addEventListener("keydown", e => {
  // F1–F8 by tab name; W folds or opens the watchlist sidebar, P the portfolio.
  const typing = /^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement?.tagName);
  if ((e.key === "w" || e.key === "W") && !typing && !e.ctrlKey && !e.metaKey && !e.altKey && !document.getElementById("detail").open) {
    e.preventDefault(); document.getElementById("watch-toggle").click(); return;
  }
  if ((e.key === "p" || e.key === "P") && !typing && !e.ctrlKey && !e.metaKey && !e.altKey && !document.getElementById("detail").open
    && !document.getElementById("port-side").hidden) {
    e.preventDefault(); document.getElementById("port-toggle").click(); return;
  }
  const view = { F1: "news", F2: "prices", F3: "flips", F4: "gaps", F5: "craft", F6: "invest", F7: "sectors", F8: "trades" }[e.key];
  const tab = view && [...tabButtons].find(b => b.dataset.view === view);
  if (tab && !document.getElementById("detail").open) { e.preventDefault(); showView(tab); return; }
  if (e.key === "/" && !typing && !document.getElementById("detail").open) {
    e.preventDefault(); document.getElementById("search").focus();
  }
});
document.getElementById("search").addEventListener("input", () => { state.shown = 100; renderPrices(); });

// ---------- search dropdown ----------
// Up to AC_MAX matches as you type: items listed in the chosen houses first, then items listed only in
// other houses, then suffixes seen lately but not listed now. Within each, every word typed must match
// the start of a word in the name (so "rod fiery" finds "Aboriginal Rod of Fiery Wrath"), names starting
// with the text come first, then by units listed. A last line counts the matches that did not fit.
// Arrow keys move, Enter opens the item window, Esc closes the list. Typing still filters the table.
const acInput = document.getElementById("search"), acList = document.getElementById("search-list");
const AC_MAX = 12;
let acItems = [], acActive = -1, acMore = 0;
function acRank(r, q, words) {
  const n = r.name.toLowerCase(), id = String(r.id);
  if (id === q) return 0;
  if (n.startsWith(q)) return 1;
  const nw = n.split(/[\s'()-]+/);
  if (words.every(w => nw.some(x => wordMatch(x, w)))) return 2;
  return n.includes(q) || id.startsWith(q) ? 3 : -1;
}
function acMatches(q) {
  q = q.trim().toLowerCase();
  acMore = 0;
  if (!q) return [];
  const words = q.split(/[\s'()-]+/).filter(Boolean), scored = [];
  for (const raw of state.rowsAll) {
    if (raw.combined) continue;
    const rank = acRank(raw, q, words);
    if (rank < 0) continue;
    const r = maskRow(raw), here = r.per.some(Boolean), anywhere = raw.per.some(Boolean);
    scored.push([here ? 0 : anywhere ? 1 : 2, rank, { ...r, elsewhere: !here && anywhere ? raw : null, unlisted: !anywhere }]);
  }
  scored.sort((a, b) => a[0] - b[0] || a[1] - b[1] || b[2].units - a[2].units);
  acMore = Math.max(0, scored.length - AC_MAX);
  return scored.slice(0, AC_MAX).map(x => x[2]);
}
// Under the name: why a line is not in the table (listed only in houses you did not pick, or not listed now).
function acWhere(r) {
  if (r.unlisted) return `<small class="ac-where" title="Seen in the last few days. Its window keeps the history.">None listed now</small>`;
  if (!r.elsewhere) return "";
  const hs = state.allHouses.filter((h, k) => r.elsewhere.per[k]).map(h => h.name).join(" + ");
  return `<small class="ac-where" title="Not listed in the houses you picked">Listed only in ${esc(hs)}</small>`;
}
// Price cell of a dropdown line: the lowest market value in the chosen houses, else where it is listed.
function acPrice(r) {
  const src = r.elsewhere || r;
  const listed = src.per.map((p, k) => p ? [p[1], state.allHouses[k]] : null).filter(Boolean).sort((a, b) => a[0] - b[0]);
  if (!listed.length) return "–";
  return `<span class="dim">mkt</span> ${money(listed[0][0])} <span class="dim">${esc(listed[0][1].name[0])}</span>`;
}
function acRender() {
  acItems = acMatches(acInput.value);
  acActive = acItems.length ? 0 : -1;
  if (!acItems.length) return acClose(acInput.value.trim() ? `<li class="ac-empty" role="presentation">No items match.</li>` : "");
  acList.innerHTML = acItems.map((r, i) => {
    const icon = r.icon ? `<img src="${esc(r.icon)}" alt="" loading="lazy">` : `<span class="noicon"></span>`;
    return `<li id="ac-${i}" role="option" data-ac="${r.id}" aria-selected="${i === acActive}">
      ${icon}<span class="ac-name q-${esc(r.quality)}" title="${esc(r.name)}">${esc(r.name)}${acWhere(r)}</span><span class="dim">${isVariant(r.id) ? (r.bonus ? `${r.base}·${r.bonus}` : r.base) : r.id}</span>
      <span class="ac-price" title="Lowest market value across houses (not the cheapest listing)">${acPrice(r)}</span>
      <span class="dim ac-qty">${(r.elsewhere || r).units.toLocaleString()}</span></li>`;
  }).join("") + (acMore ? `<li class="ac-empty" role="presentation">${acMore.toLocaleString()} more ${acMore === 1 ? "match" : "matches"}. Type more of the name, or see them all in the table.</li>` : "");
  acList.hidden = false;
  acInput.setAttribute("aria-expanded", "true");
  acInput.setAttribute("aria-activedescendant", "ac-0");
}
function acClose(msg = "") {
  acList.innerHTML = msg;
  acList.hidden = !msg;
  acInput.setAttribute("aria-expanded", msg ? "true" : "false");
  acInput.removeAttribute("aria-activedescendant");
}
function acMove(d) {
  if (!acItems.length) return;
  acActive = (acActive + d + acItems.length) % acItems.length;
  acList.querySelectorAll("[role=option]").forEach((li, i) => li.setAttribute("aria-selected", i === acActive));
  acList.children[acActive].scrollIntoView({ block: "nearest" });
  acInput.setAttribute("aria-activedescendant", `ac-${acActive}`);
}
function acPick(id) { acClose(); acInput.blur(); openDetail(id); }
acInput.addEventListener("input", acRender);
acInput.addEventListener("focus", () => { if (acInput.value.trim()) acRender(); });
acInput.addEventListener("blur", () => setTimeout(() => acClose(), 120));
acInput.addEventListener("keydown", e => {
  if (e.key === "ArrowDown") { e.preventDefault(); acList.hidden ? acRender() : acMove(1); }
  else if (e.key === "ArrowUp") { e.preventDefault(); acMove(-1); }
  else if (e.key === "Enter" && acActive >= 0 && !acList.hidden) { e.preventDefault(); acPick(acItems[acActive].id); }
  else if (e.key === "Escape" && !acList.hidden) { e.preventDefault(); e.stopPropagation(); acClose(); }
});
// mousedown, not click: picking must happen before the input's blur closes the list.
acList.addEventListener("mousedown", e => {
  const li = e.target.closest("[data-ac]");
  if (li) { e.preventDefault(); acPick(toId(li.dataset.ac)); }
});
document.getElementById("metric").value = String(state.metric);
document.getElementById("metric").addEventListener("change", e => { state.metric = +e.target.value; localStorage.setItem("metric", e.target.value); renderPrices(); renderWatch(); });
document.getElementById("more").onclick = () => { state.shown += 200; renderPrices(); };
document.getElementById("gap-route").onchange = renderGaps;
document.getElementById("gap-sort").value = (localStorage.getItem("gapSort") || "total").replace(/^day$/, "total");
document.getElementById("gap-sort").onchange = () => { state.gapSort = null; renderGaps(); };
document.querySelector("#gap-table thead").addEventListener("click", e => {
  const th = e.target.closest("th[data-gsort]");
  if (!th) return;
  const key = th.dataset.gsort, text = ["name", "b", "s"].includes(key);
  state.gapSort = { key, dir: state.gapSort?.key === key ? -state.gapSort.dir : (text ? 1 : -1) };
  renderGaps();
});
document.getElementById("gap-sellat").value = localStorage.getItem("gapSellAt") || "low";
document.getElementById("gap-sellat").onchange = renderGaps;
document.getElementById("gap-liquid").onchange = renderGaps;
document.getElementById("gap-spikes").checked = localStorage.getItem("gapHideSpikes") !== "0";
document.getElementById("gap-spikes").onchange = renderGaps;
document.getElementById("gap-engine").checked = localStorage.getItem("gapEngine") !== "0";
document.getElementById("gap-engine").onchange = renderGaps;
{
  let o = {};
  try { o = JSON.parse(localStorage.getItem("spreadOpts") || "{}"); } catch { o = {}; }
  const kindSel = document.getElementById("spread-kind");
  if (o.kind && [...kindSel.options].some(x => x.value === o.kind)) kindSel.value = o.kind;
  if (o.grade) document.getElementById("spread-grade").value = o.grade;
  if (o.sortBy) document.getElementById("spread-sort").value = o.sortBy === "day" ? "total" : o.sortBy;
  document.getElementById("spread-liquid").checked = !!o.hideThin;
  for (const id of ["spread-house", "spread-kind", "spread-grade", "spread-sort", "spread-liquid"]) document.getElementById(id).onchange = renderSpreads;
}
document.getElementById("gap-buy").onchange = renderGaps;
document.getElementById("gap-sell").onchange = renderGaps;
document.getElementById("gap-swap").onclick = () => {
  const b = document.getElementById("gap-buy"), s = document.getElementById("gap-sell"), v = b.value;
  b.value = s.value; s.value = v;
  renderGaps();
};
document.getElementById("mover-house").onchange = renderMovers;
document.getElementById("heat-market-house").onchange = renderMarketHeat;
document.getElementById("market-house").onchange = renderMarket;
document.getElementById("invest-house").onchange = renderInvest;
document.getElementById("invest-group").onchange = renderInvest;
document.getElementById("gap-qty").oninput = renderGaps;
["craft-house", "craft-selling", "craft-complete", "craft-skill"].forEach(id => document.getElementById(id).onchange = renderCraft);
document.getElementById("craft-profs").addEventListener("input", e => {
  const box = e.target.closest("[data-level]");
  if (!box) return;
  const v = parseInt(box.value, 10);
  const p = box.dataset.level;
  if (v > 0) state.levels[p] = v; else delete state.levels[p];
  localStorage.setItem("profLevels", JSON.stringify(state.levels));
  if (v > 0 && !state.profs.has(p)) {  // typing a level picks the profession, without redrawing the box
    state.profs.add(p);
    localStorage.setItem("profs", JSON.stringify([...state.profs]));
    document.querySelector(`#craft-profs [data-prof="${CSS.escape(p)}"]`)?.setAttribute("aria-pressed", "true");
  }
  renderCraft();
});
document.getElementById("craft-min").oninput = renderCraft;
document.addEventListener("click", e => {
  const star = e.target.closest("[data-star]");
  if (star) {
    const id = toId(star.dataset.star);
    state.watch.has(id) ? state.watch.delete(id) : state.watch.add(id);
    localStorage.setItem("watch", JSON.stringify([...state.watch]));
    document.querySelectorAll(`[data-star="${id}"]`).forEach(s => s.outerHTML = starBtn(id, s.dataset.big));
    renderWatch();
    return;
  }
  // House (and Classic) toggles in the item chart: hidden series leave the chart, tooltip and table,
  // and the axis rescales. Delegated, so the buttons work however the detail window was rendered.
  const ser = e.target.closest("#detail [data-series]");
  if (ser) {
    const k = ser.dataset.series, on = state.chartHidden.has(k);
    on ? state.chartHidden.delete(k) : state.chartHidden.add(k);
    ser.setAttribute("aria-pressed", on);
    localStorage.setItem("chartHidden", JSON.stringify([...state.chartHidden]));
    state.redrawDetail?.();
    return;
  }
  if (e.target.closest("[data-house-all]")) { setHouses(state.allHouses.map(h => h.id)); return; }
  // Clicking outside the open Houses menu closes it.
  const pick = document.getElementById("house-pick");
  if (pick.open && !pick.contains(e.target)) pick.open = false;
  const pane = e.target.closest("#detail [data-pane]");
  if (pane) {
    const k = pane.dataset.pane;
    state.chartPanes[k] = !state.chartPanes[k];
    pane.setAttribute("aria-pressed", state.chartPanes[k]);
    localStorage.setItem("chartPanes", JSON.stringify(state.chartPanes));
    state.redrawDetail?.();
    return;
  }
  const prof = e.target.closest("[data-prof]");
  if (prof) {
    const p = prof.dataset.prof;
    state.profs.has(p) ? state.profs.delete(p) : state.profs.add(p);
    localStorage.setItem("profs", JSON.stringify([...state.profs]));
    renderProfChips();
    renderCraft();
    return;
  }
  const th = e.target.closest("th[data-sort]");
  if (th) {
    const key = th.dataset.sort;
    state.sort = { key, dir: state.sort.key === key ? -state.sort.dir : (key === "name" ? 1 : -1) };
    renderPrices();
    return;
  }
  const tr = e.target.closest("tbody tr[data-id], [data-open]");
  if (tr && (!e.target.closest("#detail") || tr.matches("[data-open]"))) {
    e.preventDefault();
    openDetail(toId(tr.dataset.id || tr.dataset.open));
  }
});

// Keyboard: Enter on a focusable row that opens an item (the suffix list in the item window).
document.addEventListener("keydown", e => {
  const row = e.key === "Enter" && e.target.closest?.("[data-open][tabindex]");
  if (row) { e.preventDefault(); openDetail(toId(row.dataset.open)); }
});

load();

document.getElementById("house-menu").addEventListener("change", e => {
  const box = e.target.closest("[data-house-pick]");
  if (!box) return;
  const ids = [...document.querySelectorAll("[data-house-pick]:checked")].map(x => +x.dataset.housePick);
  if (!ids.length) { box.checked = true; return; }  // keep at least one house
  setHouses(ids);
});

// ---------- header sort for every other table ----------
// Tables without their own sort (Prices, Watchlist, Faction gaps and Sectors have one) sort by
// clicking a header: again to reverse, an arrow shows which way. The sort sticks when the table
// redraws (new hour, house change), by table and column name.
const TSORT = new Map();
const OWN_SORT = "#price-table, #gap-table, #sec-table";
function tableKey(t) {
  const host = t.id || t.closest("[id]")?.id || "";
  return `${host}|${t.className}`;
}
function headCells(t) { const r = t.tHead?.rows; return r && r.length ? [...r[r.length - 1].cells] : []; }
function colIndexOf(t, th) {
  let i = 0;
  for (const c of headCells(t)) { if (c === th) return i; i += c.colSpan || 1; }
  return -1;
}
function cellSortVal(td) {
  if (!td) return null;
  if (td.dataset.v != null) return +td.dataset.v;
  const t = td.textContent.replace(/\s+/g, " ").trim();
  if (!t || /^[–—-]$/.test(t)) return null;
  const m = t.match(/^(?:(\d[\d,]*)g)?\s*(?:(\d+)s)?\s*(?:(\d+)c)?(?=\s|$|\D)/);
  if (m && (m[1] || m[2] || m[3])) return (+(m[1] || "0").replace(/,/g, "")) * 10000 + (+(m[2] || 0)) * 100 + (+(m[3] || 0));
  const n = t.match(/^([▲▼+−-]?)\s*~?([\d,]*\.?\d+)\s*([kM])?/);
  if (n) {
    let v = +n[2].replace(/,/g, "") * (n[3] === "k" ? 1e3 : n[3] === "M" ? 1e6 : 1);
    if (n[1] === "▼" || n[1] === "−" || n[1] === "-") v = -v;
    return v;
  }
  return t.toLowerCase();
}
function applyTableSort(t) {
  const st = TSORT.get(tableKey(t)), body = t.tBodies[0];
  if (!body) return;
  const labelOf = c => c.textContent.replace(/[▲▼]/g, "").trim();
  const th = st ? headCells(t).find(c => labelOf(c) === st.label) : null;
  const mark = st ? (st.dir > 0 ? " ▲" : " ▼") : "";
  // Only touch the header where it differs, so redraws don't loop through the observer below.
  for (const c of headCells(t)) {
    if (!c.classList.contains("tsort")) c.classList.add("tsort");
    const m = c.querySelector(".sort-mark");
    if (c === th) {
      if (m?.textContent !== mark) { m?.remove(); c.insertAdjacentHTML("beforeend", `<span class="sort-mark">${mark}</span>`); }
      c.setAttribute("aria-sort", st.dir > 0 ? "ascending" : "descending");
    } else if (m) { m.remove(); c.removeAttribute("aria-sort"); }
  }
  if (!th) return;
  const col = colIndexOf(t, th), width = headCells(t).reduce((a, c) => a + (c.colSpan || 1), 0);
  const rows = [...body.rows];
  const keep = rows.filter(r => r.cells.length === width || [...r.cells].reduce((a, c) => a + c.colSpan, 0) === width);
  if (keep.length < 2) return;
  const rest = rows.filter(r => !keep.includes(r));
  const at = r => { let i = 0; for (const c of r.cells) { if (i === col) return c; i += c.colSpan || 1; } return null; };
  const vals = new Map(keep.map(r => [r, cellSortVal(at(r))]));
  keep.sort((a, b) => {
    const x = vals.get(a), y = vals.get(b);
    if (x == null && y == null) return 0;
    if (x == null) return 1;
    if (y == null) return -1;
    if (typeof x !== typeof y) return typeof x === "number" ? -1 : 1;
    return (x < y ? -1 : x > y ? 1 : 0) * st.dir;
  });
  const order = keep.concat(rest);
  if (order.every((r, i) => body.rows[i] === r)) return;
  body.append(...order);
}
function sortAllTables() {
  for (const t of document.querySelectorAll("table.grid")) if (!t.matches(OWN_SORT) && t.tHead) applyTableSort(t);
}
document.addEventListener("click", e => {
  const th = e.target.closest("table.grid thead th");
  if (!th) return;
  const t = th.closest("table");
  if (t.matches(OWN_SORT) || th.matches("[data-sort], [data-gsort], [data-sec-sort]")) return;
  if (e.target.closest("a, button, input, select")) return;
  const label = th.textContent.replace(/[▲▼]/g, "").trim(), key = tableKey(t), cur = TSORT.get(key);
  const first = cellSortVal(t.tBodies[0]?.rows[0]?.cells[colIndexOf(t, th)]);
  TSORT.set(key, { label, dir: cur?.label === label ? -cur.dir : (typeof first === "string" ? 1 : -1) });
  applyTableSort(t);
});
let tsortQueued = false;
new MutationObserver(() => {
  if (tsortQueued) return;
  tsortQueued = true;
  requestAnimationFrame(() => { tsortQueued = false; sortAllTables(); });
}).observe(document.body, { childList: true, subtree: true });
