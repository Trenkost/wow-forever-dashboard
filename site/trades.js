"use strict";
// ---------- F8 Trades: a profit tracker ----------
// Every buy and sell you log is saved in this browser (localStorage "trades"), with CSV export and
// import for backups and other devices. Loaded before app.js; it only uses app.js helpers (state,
// money, esc, parseMoney, itemCell, showView, ...) inside functions, which run after app.js has loaded.
//
// Accounting is first in, first out per item: a sell (or "used in craft") takes the oldest units
// bought first, wherever they were bought. A sale's profit = what you got after the AH cut - what those
// units cost - its deposit, and it counts toward the strategy of the buy it came from. Units you sell
// without a logged buy (farmed, looted, crafted) cost nothing and count toward the sell's own strategy.
// "Used in craft" turns bought materials into a cost of the Crafting strategy (or whichever you pick),
// so a crafted item's sale and its materials net out there. "Listing fee" is a deposit you lost on an
// auction that expired or that you cancelled.

const TR_KEY = "trades";
const STRATS = [
  ["gap", "F4 faction flip"], ["flip", "F3 same-house flip"], ["craft", "Crafting"],
  ["invest", "Invest"], ["farm", "Farmed"], ["other", "Other"],
];
const STRAT_NAME = Object.fromEntries(STRATS);
const TR_TYPES = [["buy", "Buy"], ["sell", "Sell"], ["use", "Used in craft"], ["fee", "Listing fee"]];
const TR_TYPE_NAME = Object.fromEntries(TR_TYPES);
const TR = { list: [], period: localStorage.getItem("trPeriod") || "all", strat: "", undo: null, editing: null, cutTouched: false };

function trLoad() {
  try {
    const raw = JSON.parse(localStorage.getItem(TR_KEY) || "[]");
    TR.list = Array.isArray(raw) ? raw : Array.isArray(raw.trades) ? raw.trades : [];
  } catch { TR.list = []; }
}
function trSave() { localStorage.setItem(TR_KEY, JSON.stringify({ v: 1, trades: TR.list })); }
trLoad();
const trNewId = () => `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
// Item ids: numbers for plain items, "item:bonus" strings for random-suffix variants (as in app.js).
const trItemId = v => String(v).includes(":") ? String(v) : +v;
const trHouse = id => state.allHouses.find(h => String(h.id) === String(id));
const trHouseName = id => trHouse(id)?.name || (id ? `House ${id}` : "–");
const trRow = id => state.rowsAll.find(r => String(r.id) === String(id));

// ---------- ledger ----------
// Returns realized events (one per lot a sale or craft used, plus fees), what's still held per item, and
// per-trade numbers for the log.
function trLedger(list = TR.list) {
  const order = list.map((t, i) => [t, i]).sort((a, b) => a[0].t - b[0].t || a[1] - b[1]).map(x => x[0]);
  const lots = new Map(), events = [], per = new Map();
  const lotsOf = id => { const k = String(id); if (!lots.has(k)) lots.set(k, []); return lots.get(k); };
  for (const t of order) {
    const gross = t.qty * t.price, cut = t.type === "sell" ? (t.cut || 0) : 0, dep = t.dep || 0;
    if (t.type === "buy") {
      lotsOf(t.item).push({ qty: t.qty, left: t.qty, each: t.price, strat: t.strat, house: t.house, t: t.t, name: t.name });
      per.set(t.id, { net: -gross, profit: null });
      continue;
    }
    if (t.type === "fee") {
      events.push({ t: t.t, tr: t, item: t.item, name: t.name, strat: t.strat, qty: 0, proceeds: 0, cost: 0, dep, kind: "fee" });
      per.set(t.id, { net: -dep, profit: -dep });
      continue;
    }
    // sell or use: take the oldest units first.
    const each = t.type === "sell" ? (gross - cut) / t.qty : 0;
    let need = t.qty, profit = 0, unbacked = 0;
    for (const lot of lotsOf(t.item)) {
      if (!need) break;
      const n = Math.min(need, lot.left);
      if (!n) continue;
      lot.left -= n; need -= n;
      const ev = { t: t.t, tr: t, item: t.item, name: t.name, strat: lot.strat, qty: n, proceeds: n * each, cost: n * lot.each, dep: 0, kind: t.type };
      // Crafting materials are a cost of what they were used for, not of why they were bought.
      if (t.type === "use") ev.strat = t.strat;
      events.push(ev); profit += ev.proceeds - ev.cost;
    }
    if (need) {  // nothing logged to cover these: farmed, looted or crafted, so they cost nothing
      unbacked = need;
      if (t.type === "sell") events.push({ t: t.t, tr: t, item: t.item, name: t.name, strat: t.strat, qty: need, proceeds: need * each, cost: 0, dep: 0, kind: "sell", free: true });
      profit += need * each;
    }
    if (dep) { events.push({ t: t.t, tr: t, item: t.item, name: t.name, strat: t.strat, qty: 0, proceeds: 0, cost: 0, dep, kind: "fee" }); profit -= dep; }
    per.set(t.id, { net: t.type === "sell" ? gross - cut - dep : 0, profit, unbacked });
  }
  const held = [];
  for (const [item, ls] of lots) {
    const open = ls.filter(l => l.left > 0);
    if (!open.length) continue;
    const qty = open.reduce((a, l) => a + l.left, 0), cost = open.reduce((a, l) => a + l.left * l.each, 0);
    held.push({ item: trItemId(item), name: open[open.length - 1].name, qty, cost, lots: open });
  }
  return { events, held, per };
}

// ---------- valuing what you hold ----------
// Each lot is valued only in a house you can sell it in: the house you bought it in. Lots bought for an
// F4 faction flip can also go to the houses that house trades with (Horde or Alliance with Blackwater),
// never across factions. Of those, it takes the one where the price, after that house's cut, is
// highest. Lot houses don't depend on the Houses picker. Basis: market value or lowest buyout (the
// Portfolio toggle, saved), used by the Portfolio and Position P/L alerts; F8 shows both.
TR.basis = localStorage.getItem("portBasis") === "low" ? "low" : "mkt";
// "mkt" values holdings at the pricing engine's fair price (market value where the engine has none).
const TR_BASIS_NAME = { mkt: "fair price", low: "lowest buyout" };
// "Sell in" (Portfolio and F8 Holdings, saved): "auto" = the rule above, or one house for every lot that
// can be sold there. A lot that can't reach it (the other faction's house) keeps the auto house, flagged.
TR.sellIn = localStorage.getItem("sellIn") || "auto";
function trSellHouses(lot) {
  const own = trHouse(lot.house), pick = TR.sellIn !== "auto" && trHouse(TR.sellIn);
  if (pick && (!own || pick.id === own.id || canTrade(pick, own))) return [pick];
  lot.forced = !!pick;  // picked a house this lot can't be sold in
  if (!own) return state.houses;  // no house logged: any house shown
  return lot.strat === "gap" ? state.allHouses.filter(x => x.id === own.id || canTrade(x, own)) : [own];
}
const trSellName = () => TR.sellIn === "auto" ? "where you bought it" : trHouseName(TR.sellIn);
// The Sell in picker, shown in the Portfolio and above F8 Holdings.
function trSellPicker(id) {
  const auto = `<option value="auto"${TR.sellIn === "auto" ? " selected" : ""}>Where bought (auto)</option>`;
  return `<label class="sell-in" title="The auction house P/L is calculated for. Auto: the house each lot was bought in (F4 faction flips: the best house it can trade to). A house you pick is used for every lot that can be sold there; Horde and Alliance can't sell to each other, so those lots keep their own house (marked *).">Sell in <select data-sell-in id="${id}">${auto}${state.allHouses.map(h => `<option value="${h.id}"${String(TR.sellIn) === String(h.id) ? " selected" : ""}>${esc(h.name)}</option>`).join("")}</select></label>`;
}
document.addEventListener("change", e => {
  if (!e.target.matches?.("[data-sell-in]")) return;
  TR.sellIn = e.target.value; localStorage.setItem("sellIn", TR.sellIn);
  renderTrades();
  if (typeof alCheck === "function") alCheck();  // Position P/L alerts use the same house
});
// Per house: prices before and after the cut. Then per basis: value, units and cost of the lots that are
// listed where they can be sold, the house used (the one holding most of those units) and each house used.
function trValue(h) {
  const r = trRow(h.item);
  if (!r) return null;
  const opt = x => { const p = r.per[x.idx]; return p ? { h: x, low: p[0] * (1 - x.cut), mkt: (p[10] ?? p[1]) * (1 - x.cut), lowRaw: p[0], mktRaw: p[10] ?? p[1] } : null; };
  const out = { r, opts: state.allHouses.map(opt).filter(Boolean) };
  for (const basis of ["mkt", "low"]) {
    const v = { value: 0, qty: 0, cost: 0, houses: new Map() };
    for (const l of h.lots) {
      const o = trSellHouses(l).map(opt).filter(Boolean).sort((a, b) => b[basis] - a[basis])[0];
      if (!o) continue;
      v.value += l.left * o[basis]; v.qty += l.left; v.cost += l.left * l.each;
      v.houses.set(o.h, (v.houses.get(o.h) || 0) + l.left);
      if (l.forced) v.forced = (v.forced || 0) + l.left;
      (l.val ||= {})[basis] = o[basis];
    }
    if (!v.qty) return null;  // not listed anywhere it can be sold
    v.each = v.value / v.qty;
    v.h = [...v.houses].sort((a, b) => b[1] - a[1])[0][0];
    v.o = out.opts.find(o => o.h === v.h);
    v.houses = [...v.houses.keys()];
    out[basis] = v;
  }
  out.best = { h: out.mkt.h, mkt: out.mkt.each, low: out.low.each };
  return out;
}
const trEach = (v, basis = TR.basis) => v ? v[basis] : null;
const trWhere = e => e.houses.map(x => swatch(x)).join("") + (e.forced ? `<span class="dim" title="${e.forced} can't be sold in ${esc(trSellName())}, so valued where bought">*</span>` : "");

const TR_PERIODS = { all: ["All time", Infinity], "30d": ["30 days", 30], "7d": ["7 days", 7], "1d": ["24 hours", 1] };
const trInPeriod = t => TR.period === "all" || t >= Date.now() - TR_PERIODS[TR.period][1] * 86400e3;
const trSigned = (c, cls = true) => {
  if (c == null) return `<span class="dim">–</span>`;
  const r = Math.round(c);
  return `<span class="${cls ? (r > 0 ? "good" : r < 0 ? "loss" : "dim") : ""}">${r < 0 ? "−" : r > 0 ? "+" : ""}${money(Math.abs(r))}</span>`;
};
const trPct = v => v == null || !isFinite(v) ? `<span class="dim">–</span>` : `<span class="${v > 0 ? "good" : v < 0 ? "loss" : "dim"}">${v > 0 ? "+" : ""}${Math.round(v * 100)}%</span>`;
function trWhen(t) {
  const d = new Date(t);
  return d.toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}
function trItemCell(id, name) {
  const r = trRow(id);
  return r ? itemCell(r) : `<span class="item"><span class="noicon"></span><span>${esc(name || `Item ${id}`)}</span></span>`;
}

// ---------- render ----------
function renderTrades() {
  if (typeof refreshBuyCheck === "function") refreshBuyCheck();  // the item window's position block
  if (!document.getElementById("view-trades") || !state.allHouses?.length) return;
  renderPortfolio();
  nwAutoSnap(); renderNetWorth();
  const { events, held, per } = trLedger();
  const strat = TR.strat;
  const evs = events.filter(e => trInPeriod(e.t) && (!strat || e.strat === strat));
  const heldS = held.map(h => ({ ...h, v: trValue(h) }));
  // Holdings split by strategy, lot by lot.
  const heldBy = {};
  for (const h of heldS) for (const l of h.lots) {
    const s = heldBy[l.strat] ||= { cost: 0, value: 0, priced: true };
    s.cost += l.left * l.each;
    if (h.v && l.val) s.value += l.left * l.val.mkt; else s.priced = false;
  }
  const realized = evs.reduce((a, e) => a + e.proceeds - e.cost - e.dep, 0);
  // Return is on everything the realized profit had to pay for: units sold, materials used, deposits.
  const soldCost = evs.reduce((a, e) => a + e.cost + e.dep, 0);
  const heldF = strat ? heldS.map(h => ({ ...h, lots: h.lots.filter(l => l.strat === strat) })).filter(h => h.lots.length)
    .map(h => ({ ...h, qty: h.lots.reduce((a, l) => a + l.left, 0), cost: h.lots.reduce((a, l) => a + l.left * l.each, 0) })) : heldS;
  const tied = heldF.reduce((a, h) => a + h.cost, 0);
  // Strategy filter: only that strategy's lots (their values were set per lot by trValue).
  const lotVal = (h, basis) => h.v ? h.lots.reduce((a, l) => a + (l.val ? l.left * l.val[basis] : 0), 0) : 0;
  const valMkt = heldF.reduce((a, h) => a + lotVal(h, "mkt"), 0);
  const valLow = heldF.reduce((a, h) => a + lotVal(h, "low"), 0);
  const unpricedCost = heldF.reduce((a, h) => a + h.lots.reduce((b, l) => b + (h.v && l.val ? 0 : l.left * l.each), 0), 0);
  const unreal = valMkt - (tied - unpricedCost);
  const sales = evs.filter(e => e.kind === "sell");
  const salesN = new Set(sales.map(e => e.tr.id)).size;
  const trades = TR.list.filter(t => trInPeriod(t.t) && (!strat || t.strat === strat));
  const spent = trades.filter(t => t.type === "buy").reduce((a, t) => a + t.qty * t.price, 0);

  const periodName = TR_PERIODS[TR.period][0].toLowerCase();
  document.getElementById("trades-asof").textContent = TR.list.length ? `${TR.list.length} trade${TR.list.length === 1 ? "" : "s"} logged` : "";
  document.getElementById("tr-strip").innerHTML = `
    <div class="tr-kpi" title="Sales after the AH cut, minus what those units cost and deposits, ${esc(periodName)}"><span class="dim">Realized · ${esc(periodName)}</span><b>${trSigned(realized)}</b><span class="dim">${salesN} sale${salesN === 1 ? "" : "s"}${soldCost ? ` · ${trPct(realized / soldCost)} on cost` : ""}</span></div>
    <div class="tr-kpi" title="What you hold, valued at the engine's fair price after the cut, sold in: ${esc(trSellName())}, minus what it cost. At lowest buyout: ${esc(moneyText(Math.round(valLow - (tied - unpricedCost))))}"><span class="dim">Unrealized · now</span><b>${heldF.length ? trSigned(unreal) : trSigned(0)}</b><span class="dim">at lowest ${trSigned(valLow - (tied - unpricedCost))}</span></div>
    <div class="tr-kpi" title="What you paid for everything you still hold"><span class="dim">Gold tied up</span><b>${money(Math.round(tied))}</b><span class="dim">${heldF.length} item${heldF.length === 1 ? "" : "s"} · worth ${money(Math.round(valMkt))}</span></div>
    <div class="tr-kpi" title="Realized plus unrealized"><span class="dim">Total P/L</span><b>${trSigned(realized + unreal)}</b><span class="dim">spent ${money(Math.round(spent))} ${esc(periodName)}</span></div>
    ${TR.undo ? `<button type="button" class="fk" data-tr-undo><b>↶</b>Undo delete</button>` : ""}`;

  // By strategy
  const sRows = STRATS.map(([k, name]) => {
    const e = events.filter(x => x.strat === k && trInPeriod(x.t));
    const ts = TR.list.filter(t => t.strat === k && trInPeriod(t.t));
    const rz = e.reduce((a, x) => a + x.proceeds - x.cost - x.dep, 0), cost = e.reduce((a, x) => a + x.cost + x.dep, 0);
    const proceeds = e.reduce((a, x) => a + x.proceeds, 0);
    const hb = heldBy[k];
    if (!ts.length && !e.length && !hb) return null;
    return `<tr data-tr-strat="${k}"${strat === k ? ` class="on"` : ""}><td>${esc(name)}</td><td class="num">${ts.length}</td>
      <td class="num">${money(Math.round(ts.filter(t => t.type === "buy").reduce((a, t) => a + t.qty * t.price, 0)))}</td>
      <td class="num hide-sm">${money(Math.round(proceeds))}</td><td class="num">${trSigned(rz)}</td><td class="num">${cost ? trPct(rz / cost) : `<span class="dim">–</span>`}</td>
      <td class="num hide-sm">${hb ? money(Math.round(hb.cost)) : `<span class="dim">–</span>`}</td>
      <td class="num">${hb ? trSigned(hb.value - hb.cost) : `<span class="dim">–</span>`}${hb && !hb.priced ? ` <span class="dim" title="Some of it isn't listed in the houses shown">*</span>` : ""}</td></tr>`;
  }).filter(Boolean);
  document.querySelector("#tr-strat-table tbody").innerHTML = sRows.join("") || `<tr><td colspan="8" class="dim">Log a trade to see which strategies pay off.</td></tr>`;

  // Holdings
  const sp = document.getElementById("tr-held-sell");
  if (sp) sp.innerHTML = trSellPicker("tr-sell-in");
  document.querySelector("#tr-held-table tbody").innerHTML = heldF.sort((a, b) => b.cost - a.cost).map(h => {
    const v = h.v, avg = h.cost / h.qty;
    const strats = [...new Set(h.lots.map(l => STRAT_NAME[l.strat] || l.strat))].join(", ");
    const bought = [...new Set(h.lots.map(l => trHouseName(l.house)))].join(", ");
    const tip = v ? `Valued where you can sell it: ${v.mkt.houses.map(x => x.name).join(", ")}.\n` + v.opts.map(o => `${o.h.name}: lowest ${moneyText(o.lowRaw)}, market ${moneyText(o.mktRaw)}; after ${Math.round(o.h.cut * 100)}% cut ${moneyText(Math.round(o.low))} / ${moneyText(Math.round(o.mkt))}`).join("\n") : "Not listed in the house you bought it in";
    const pl = h.lots.filter(l => v && l.val), pq = pl.reduce((a, l) => a + l.left, 0), pc = pl.reduce((a, l) => a + l.left * l.each, 0);
    const mv = lotVal(h, "mkt"), lv = lotVal(h, "low");
    return `<tr data-id="${h.item}"><td>${trItemCell(h.item, h.name)}</td><td class="dim hide-sm">${esc(strats)}</td><td class="dim hide-sm">${esc(bought)}</td>
      <td class="num">${h.qty.toLocaleString()}</td><td class="num">${money(Math.round(avg))}</td><td class="num hide-sm">${money(Math.round(h.cost))}</td>
      <td class="num" title="${esc(tip)}">${pq ? `${trWhere(v.mkt)}${money(Math.round(mv / pq))}` : `<span class="dim">not listed</span>`}</td>
      <td class="num hide-sm" title="${esc(tip)}">${pq ? `${trWhere(v.low)}${money(Math.round(lv / pq))}` : `<span class="dim">–</span>`}</td>
      <td class="num" title="At lowest buyout: ${pq ? esc(moneyText(Math.round(lv - pc))) : "–"}">${pq ? trSigned(mv - pc) : `<span class="dim">–</span>`}</td>
      <td class="num">${pq ? trPct(mv / pc - 1) : `<span class="dim">–</span>`}</td>
      <td class="tr-act"><button type="button" class="fk tr-mini" data-tr-sell="${h.item}" title="Log a sale of this item">Sell</button></td></tr>`;
  }).join("") || `<tr><td colspan="11" class="dim">Nothing held. Buys you log show up here until you log them as sold.</td></tr>`;

  // Realized by item
  const byItem = new Map();
  for (const e of evs) {
    const k = String(e.item), x = byItem.get(k) || { item: e.item, name: e.name, qty: 0, proceeds: 0, cost: 0, dep: 0, last: 0 };
    if (e.kind === "sell") x.qty += e.qty;
    x.proceeds += e.proceeds; x.cost += e.cost; x.dep += e.dep; x.last = Math.max(x.last, e.t);
    byItem.set(k, x);
  }
  document.querySelector("#tr-item-table tbody").innerHTML = [...byItem.values()].sort((a, b) => (b.proceeds - b.cost - b.dep) - (a.proceeds - a.cost - a.dep)).map(x =>
    `<tr data-id="${x.item}"><td>${trItemCell(x.item, x.name)}</td><td class="num">${x.qty.toLocaleString()}</td><td class="num">${money(Math.round(x.proceeds))}</td>
      <td class="num hide-sm">${money(Math.round(x.cost))}</td><td class="num hide-sm">${x.dep ? money(Math.round(x.dep)) : `<span class="dim">–</span>`}</td>
      <td class="num">${trSigned(x.proceeds - x.cost - x.dep)}</td><td class="num">${x.cost ? trPct((x.proceeds - x.cost - x.dep) / x.cost) : `<span class="dim">–</span>`}</td>
      <td class="num hide-sm" data-v="${x.last}">${esc(trWhen(x.last))}</td></tr>`).join("") ||
    `<tr><td colspan="8" class="dim">No sales ${TR.period === "all" ? "yet" : `in the last ${esc(periodName)}`}.</td></tr>`;

  // Log, newest first
  const log = trades.slice().sort((a, b) => b.t - a.t);
  document.querySelector("#tr-log-table tbody").innerHTML = log.map(t => {
    const p = per.get(t.id) || {};
    const net = t.type === "buy" ? -(t.qty * t.price) : t.type === "sell" ? t.qty * t.price - (t.cut || 0) - (t.dep || 0) : t.type === "fee" ? -(t.dep || 0) : null;
    return `<tr data-id="${t.item}"><td data-v="${t.t}">${esc(trWhen(t.t))}</td><td><span class="call ${t.type === "buy" ? "amber" : t.type === "sell" ? "good" : "dim"}">${esc(TR_TYPE_NAME[t.type] || t.type)}</span></td>
      <td>${trItemCell(t.item, t.name)}</td><td>${trHouse(t.house) ? swatch(trHouse(t.house)) : ""}${esc(trHouseName(t.house))}</td>
      <td class="num">${t.type === "fee" ? `<span class="dim">–</span>` : t.qty.toLocaleString()}</td><td class="num">${t.type === "fee" ? `<span class="dim">–</span>` : money(t.price)}</td>
      <td class="num hide-sm">${t.cut ? money(t.cut) : `<span class="dim">–</span>`}</td><td class="num hide-sm">${t.dep ? money(t.dep) : `<span class="dim">–</span>`}</td>
      <td class="num">${net == null ? `<span class="dim">–</span>` : trSigned(net, false)}</td>
      <td class="num" title="${p.unbacked ? esc(`${p.unbacked} sold without a logged buy, counted as free`) : "Profit on this sale, first in first out"}">${p.profit == null ? `<span class="dim">–</span>` : trSigned(p.profit)}${p.unbacked ? `<span class="dim">*</span>` : ""}</td>
      <td class="dim hide-sm">${esc(STRAT_NAME[t.strat] || t.strat || "")}</td><td class="dim hide-sm tr-note">${esc(t.note || "")}</td>
      <td class="tr-act"><button type="button" class="fk tr-mini" data-tr-edit="${esc(t.id)}" aria-label="Edit this trade" title="Edit">✎</button><button type="button" class="fk tr-mini" data-tr-del="${esc(t.id)}" aria-label="Delete this trade" title="Delete">×</button></td></tr>`;
  }).join("") || `<tr><td colspan="13" class="dim">${TR.list.length ? "No trades in this period or strategy." : "No trades yet. Press “+ Log trade” here, in an item window, or on a row in F3 or F4."}</td></tr>`;
}

// ---------- Portfolio side panel ----------
// Every item still held (from F8's ledger) with what it would fetch now after the AH cut, in the house
// shown where its market value is highest, and the gain or loss against what it cost. Shown once a trade
// is logged; redrawn with F8 (on load, on each trade change, house change and live price update).
function renderPortfolio() {
  const side = document.getElementById("port-side");
  if (!side || !state.allHouses?.length) return;
  const { events, held } = trLedger();
  const wasHidden = side.hidden;
  side.hidden = !TR.list.length;
  if (wasHidden !== side.hidden && typeof foldLeft === "function") foldLeft();
  if (side.hidden) return;
  const basis = TR.basis, other = basis === "mkt" ? "low" : "mkt", bName = TR_BASIS_NAME[basis];
  const rows = held.map(h => { const v = trValue(h); return { ...h, v, e: trEach(v), x: trEach(v, other) }; });
  const priced = rows.filter(h => h.v);
  const cost = rows.reduce((a, h) => a + h.cost, 0), pCost = priced.reduce((a, h) => a + h.e.cost, 0);
  const worth = priced.reduce((a, h) => a + h.e.value, 0), worthX = priced.reduce((a, h) => a + h.x.value, 0);
  const realized = events.reduce((a, e) => a + e.proceeds - e.cost - e.dep, 0);
  const unpriced = rows.length - priced.length;
  document.getElementById("port-count").textContent = rows.length ? String(rows.length) : "";
  document.getElementById("port-sum").innerHTML = rows.length ? `
    <div class="port-basis" role="group" aria-label="Value holdings at"><span class="dim">Value at</span>
      <button type="button" class="fk tr-mini" data-port-basis="mkt" aria-pressed="${basis === "mkt"}" title="The pricing engine's fair price (where the price settles over the next day; market value if the engine has no forecast), after the cut, in the Sell in house">Fair price</button>
      <button type="button" class="fk tr-mini" data-port-basis="low" aria-pressed="${basis === "low"}" title="Lowest buyout, after the cut, in the Sell in house: what undercutting today would fetch">Lowest buyout</button></div>
    <div class="port-basis">${trSellPicker("port-sell-in")}</div>
    <div class="port-pl" title="Worth now at ${bName} after the AH cut, minus what it cost${unpriced ? `. Leaves out ${unpriced} item${unpriced === 1 ? "" : "s"} not listed where you can sell ${unpriced === 1 ? "it" : "them"}` : ""}"><span class="dim">Unrealized</span><b>${trSigned(worth - pCost)}</b>${trPct(pCost ? worth / pCost - 1 : null)}</div>
    <div title="What you paid for everything you still hold"><span class="dim">Cost</span><b>${money(Math.round(cost))}</b></div>
    <div title="At ${bName}, after the cut, sold in: ${esc(trSellName())}"><span class="dim">Worth now</span><b>${money(Math.round(worth))}</b></div>
    <div title="Unrealized if valued at ${TR_BASIS_NAME[other]} instead"><span class="dim">At ${other === "low" ? "lowest" : "fair price"}</span><b>${trSigned(worthX - pCost)}</b></div>
    <div title="Profit already taken from sales, all time"><span class="dim">Realized</span><b>${trSigned(realized)}</b></div>` : "";
  const table = document.getElementById("port-table");
  table.tHead.innerHTML = rows.length ? `<tr><th>Item</th><th class="num" title="What it would fetch now at ${bName} after the AH cut, in the Sell in house. Per unit below, with that house's color; hover for every house">Worth</th><th class="num" title="Gain or loss against what you paid, at ${bName}">P/L</th></tr>` : "";
  table.tBodies[0].innerHTML = rows.sort((a, b) => b.cost - a.cost).map(h => {
    const v = h.v, e = h.e, avg = h.cost / h.qty;
    const tip = v ? `Valued in ${e.houses.map(x => x.name).join(" and ")} (where you can sell it).\n` + v.opts.map(o => `${o.h.name}: market ${moneyText(o.mktRaw)}, lowest ${moneyText(o.lowRaw)}; after ${Math.round(o.h.cut * 100)}% cut ${moneyText(Math.round(o.mkt))} / ${moneyText(Math.round(o.low))} each`).join("\n") : "Not listed in the house you bought it in";
    return `<tr data-id="${h.item}" class="${alRingCls(h.item).trim()}"><td><span class="port-item">${alBell(h.item, h.name)}${trItemCell(h.item, h.name)}</span><span class="low-sub">${h.qty.toLocaleString()} × ${money(Math.round(avg))}</span></td>
      <td class="num" title="${esc(tip)}">${v ? `${money(Math.round(e.value))}<span class="low-sub">${trWhere(e)}${money(Math.round(e.each))}</span>` : `<span class="dim">not listed</span>`}</td>
      <td class="num">${v ? `${trSigned(e.value - e.cost)}<span class="low-sub">${trPct(e.value / e.cost - 1)}</span>` : `<span class="dim">–</span>`}</td></tr>`;
  }).join("") || `<tr><td class="dim" colspan="3">No open positions. Buys you log in F8 show up here until you sell them.</td></tr>`;
  alMarks();
}
document.getElementById("port-sum")?.addEventListener("click", e => {
  const b = e.target.closest("[data-port-basis]");
  if (!b || b.dataset.portBasis === TR.basis) return;
  TR.basis = b.dataset.portBasis; localStorage.setItem("portBasis", TR.basis);
  renderPortfolio();
  if (typeof alCheck === "function") alCheck();  // Position P/L alerts read the same number
});

// ---------- log a trade (form) ----------
function trDialog() { return document.getElementById("trade-dlg"); }
function trF(id) { return document.getElementById(id); }
// The small "+" on F3 and F4 rows and in the item window: prefill holds item, house, qty, price, strat, note.
function logBtn(prefill, label = "+") {
  return `<button type="button" class="fk tr-mini tr-log" data-log="${esc(JSON.stringify(prefill))}" title="Log this trade in F8 Trades" aria-label="Log this trade">${label}</button>`;
}
function trFillHouses() {
  const sel = trF("tf-house"), keep = sel.value;
  sel.innerHTML = state.allHouses.map(h => `<option value="${h.id}">${esc(h.name)}</option>`).join("");
  if (keep) sel.value = keep;
  trHouseLabels();
}
// The AH cut only comes out of sales, so only the Sell form names it beside each house.
function trHouseLabels() {
  for (const o of trF("tf-house").options) {
    const h = trHouse(o.value);
    if (h) o.textContent = TR.type === "sell" ? `${h.name} · ${Math.round(h.cut * 100)}% cut` : h.name;
  }
}
function trSetType(type) {
  TR.type = type;
  trDialog().querySelectorAll("[data-tf-type]").forEach(b => b.setAttribute("aria-pressed", b.dataset.tfType === type));
  trDialog().dataset.type = type;
  trF("tf-price-l").firstChild.textContent = type === "buy" ? "Price each " : type === "sell" ? "Sold for each " : "Cost each ";
  trHouseLabels(); trAutoCut(); trHint();
}
function trAutoCut() {
  if (TR.cutTouched) return;
  const h = trHouse(trF("tf-house").value), price = parseMoney(trF("tf-price").value), qty = +trF("tf-qty").value || 0;
  trF("tf-cut").value = TR.type === "sell" && h && price != null ? moneyText(Math.round(price * qty * h.cut)) : "";
}
// Under the form: today's prices in that house, what you hold, and the total.
function trHint() {
  const id = TR.formItem, r = id != null ? trRow(id) : null, h = trHouse(trF("tf-house").value);
  const p = r && h ? r.per[h.idx] : null;
  const price = parseMoney(trF("tf-price").value), qty = +trF("tf-qty").value || 0;
  const cut = TR.type === "sell" ? (parseMoney(trF("tf-cut").value) || 0) : 0, dep = parseMoney(trF("tf-dep").value) || 0;
  const held = id != null ? trLedger(TR.list.filter(t => t.id !== TR.editing)).held.find(x => String(x.item) === String(id)) : null;
  const parts = [];
  if (p) parts.push(`${esc(h.name)} now: lowest <button type="button" class="linkish" data-tf-price="${p[0]}">${money(p[0])}</button> · market <button type="button" class="linkish" data-tf-price="${p[1]}">${money(p[1])}</button>`);
  else if (r && h) parts.push(`Not listed in ${esc(h.name)} now.`);
  if (held) parts.push(`You hold ${held.qty.toLocaleString()} at ${money(Math.round(held.cost / held.qty))} avg`);
  const total = TR.type === "fee" ? -dep : price != null && qty ? (TR.type === "buy" ? -qty * price : TR.type === "sell" ? qty * price - cut - dep : null) : null;
  if (total != null) parts.push(`${TR.type === "buy" ? "Cost" : TR.type === "sell" ? "You get" : "Lost"} ${trSigned(total, false)}`);
  if (TR.type === "sell" && held && price != null && qty) {
    const sold = Math.min(qty, held.qty), lotsCost = (() => {
      let need = sold, c = 0;
      for (const l of held.lots) { const n = Math.min(need, l.left); c += n * l.each; need -= n; if (!need) break; }
      return c;
    })();
    parts.push(`Profit ${trSigned(qty * price - cut - dep - lotsCost)}${qty > held.qty ? ` <span class="dim">(${qty - held.qty} counted as free)</span>` : ""}`);
  }
  trF("tf-hint").innerHTML = parts.join(" · ") || "Pick an item to see its prices.";
}
function trItemOptions(q) {
  const list = trF("tf-items");
  list.innerHTML = acMatches(q).map(r => `<option value="${esc(r.name)} #${r.id}"></option>`).join("");
}
function trPickItem(text) {
  const m = String(text).match(/#(\d+(?::\d+)?)\s*$/);
  let r = m ? trRow(m[1]) : null;
  if (!r && text.trim()) r = acMatches(text).find(x => x.name.toLowerCase() === text.trim().toLowerCase()) || null;
  TR.formItem = r ? r.id : null;
  TR.formName = r ? r.name : text.replace(/\s*#[\d:]+\s*$/, "").trim();
  trF("tf-icon").innerHTML = r ? itemCell(r) : "";
  trHint();
}
function trToLocal(t) {
  const d = new Date(t), z = n => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${z(d.getMonth() + 1)}-${z(d.getDate())}T${z(d.getHours())}:${z(d.getMinutes())}`;
}
// pre: { type, item, house, qty, price, cut, dep, strat, note, t } (copper), or an existing trade to edit.
function openTradeForm(pre = {}, editId = null) {
  if (!state.allHouses?.length) return;
  trFillHouses();
  TR.editing = editId;
  const dlg = trDialog();
  dlg.querySelector("#trade-title").textContent = editId ? "Edit trade" : "Log a trade";
  const r = pre.item != null ? trRow(pre.item) : null;
  TR.formItem = pre.item ?? null; TR.formName = pre.name || r?.name || "";
  trF("tf-item").value = r ? `${r.name} #${r.id}` : pre.item != null ? `${TR.formName} #${pre.item}` : "";
  trF("tf-icon").innerHTML = r ? itemCell(r) : "";
  trF("tf-house").value = String(pre.house ?? state.houses[0]?.id ?? state.allHouses[0].id);
  trF("tf-qty").value = pre.qty ?? 1;
  trF("tf-price").value = pre.price != null ? moneyText(Math.round(pre.price)) : "";
  trF("tf-dep").value = pre.dep ? moneyText(pre.dep) : "";
  trF("tf-strat").value = pre.strat || "other";
  trF("tf-note").value = pre.note || "";
  trF("tf-when").value = trToLocal(pre.t || Date.now());
  TR.cutTouched = pre.cut != null;
  trF("tf-cut").value = pre.cut != null ? moneyText(pre.cut) : "";
  trF("tf-err").textContent = "";
  trF("tf-again").hidden = !!editId;
  trSetType(pre.type || "buy");
  if (!dlg.open) dlg.showModal();
  (TR.formItem == null ? trF("tf-item") : trF(pre.price != null ? "tf-qty" : "tf-price")).focus();
}
function trSubmit(again) {
  const err = trF("tf-err");
  trPickItem(trF("tf-item").value);
  const type = TR.type, qty = Math.round(+trF("tf-qty").value), price = parseMoney(trF("tf-price").value);
  const dep = parseMoney(trF("tf-dep").value) || 0, cut = type === "sell" ? (parseMoney(trF("tf-cut").value) ?? 0) : 0;
  const t = Date.parse(trF("tf-when").value) || Date.now();
  if (TR.formItem == null && !TR.formName) return err.textContent = "Pick an item.";
  if (TR.formItem == null) return err.textContent = "Pick an item from the list, so prices can be looked up.";
  if (type !== "fee" && !(qty > 0)) return err.textContent = "Quantity must be 1 or more.";
  if (type !== "fee" && type !== "use" && (price == null || price < 0)) return err.textContent = "Enter a price, like 1g 50s, 75s or 2.5 (gold).";
  if (type === "fee" && !dep) return err.textContent = "Enter the deposit you lost.";
  const rec = {
    id: TR.editing || trNewId(), t, type, item: TR.formItem, name: TR.formName, house: +trF("tf-house").value,
    qty: type === "fee" ? 0 : qty, price: type === "fee" ? 0 : (price ?? 0), cut: type === "sell" ? cut : 0,
    dep: type === "sell" || type === "fee" ? dep : 0, strat: trF("tf-strat").value, note: trF("tf-note").value.trim(),
  };
  // "Used in craft" has no price: it moves the cost of units you bought onto the strategy you pick.
  if (type === "use") rec.price = 0;
  if (TR.editing) TR.list = TR.list.map(x => x.id === TR.editing ? rec : x); else TR.list.push(rec);
  trSave(); TR.undo = null;
  renderTrades();
  if (again) {
    TR.editing = null;
    trF("tf-item").value = ""; TR.formItem = null; trF("tf-icon").innerHTML = ""; trF("tf-price").value = ""; trF("tf-note").value = "";
    TR.cutTouched = false; trAutoCut(); trHint(); err.textContent = `Saved ${TR_TYPE_NAME[type].toLowerCase()} of ${rec.name}.`;
    trF("tf-item").focus();
  } else trDialog().close();
}

// ---------- CSV ----------
const TR_CSV = ["id", "date", "type", "item_id", "item", "house", "qty", "price_each_g", "ah_cut_g", "deposit_g", "strategy", "note"];
const trGold = c => (c / 10000).toFixed(4).replace(/\.?0+$/, "");
function trCsvCell(v) { const s = String(v ?? ""); return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s; }
function trExport() {
  const lines = [TR_CSV.join(",")].concat(TR.list.slice().sort((a, b) => a.t - b.t).map(t => [
    t.id, new Date(t.t).toISOString(), t.type, t.item, t.name, trHouseName(t.house), t.qty, trGold(t.price), trGold(t.cut || 0), trGold(t.dep || 0), t.strat, t.note,
  ].map(trCsvCell).join(",")));
  const blob = new Blob([lines.join("\n") + "\n"], { type: "text/csv" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `wf-ah-trades-${new Date().toISOString().slice(0, 10)}.csv`;
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
function trParseCsv(text) {
  const rows = []; let row = [], cell = "", q = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (q) { if (ch === '"') { if (text[i + 1] === '"') { cell += '"'; i++; } else q = false; } else cell += ch; }
    else if (ch === '"') q = true;
    else if (ch === ",") { row.push(cell); cell = ""; }
    else if (ch === "\n" || ch === "\r") { if (ch === "\r" && text[i + 1] === "\n") i++; row.push(cell); rows.push(row); row = []; cell = ""; }
    else cell += ch;
  }
  if (cell || row.length) { row.push(cell); rows.push(row); }
  return rows.filter(r => r.some(c => c.trim()));
}
// Imported trades are added to what's here; a row whose id is already logged replaces it.
function trImport(text) {
  const rows = trParseCsv(text);
  if (!rows.length) return "That file is empty.";
  const head = rows[0].map(h => h.trim().toLowerCase()), col = k => head.indexOf(k);
  if (col("item_id") < 0 || col("type") < 0) return "Not a trades CSV: it needs at least type and item_id columns.";
  const cop = v => { const s = String(v ?? "").trim(); return s ? parseMoney(s) ?? 0 : 0; };
  const typeOf = v => { const s = String(v).trim().toLowerCase(); return TR_TYPES.find(([k, n]) => k === s || n.toLowerCase() === s)?.[0]; };
  const stratOf = v => { const s = String(v).trim().toLowerCase(); return STRATS.find(([k, n]) => k === s || n.toLowerCase() === s)?.[0] || "other"; };
  const houseOf = v => { const s = String(v).trim().toLowerCase(); return state.allHouses.find(h => String(h.id) === s || h.name.toLowerCase() === s)?.id ?? null; };
  let added = 0, replaced = 0, bad = 0;
  const byId = new Map(TR.list.map(t => [t.id, t]));
  for (const r of rows.slice(1)) {
    const get = k => col(k) >= 0 ? r[col(k)] ?? "" : "";
    const type = typeOf(get("type")), idRaw = get("item_id").trim();
    if (!type || !/^\d+(:\d+)?$/.test(idRaw)) { bad++; continue; }
    const t = Date.parse(get("date")) || Date.now();
    const rec = {
      id: get("id").trim() || trNewId(), t, type, item: trItemId(idRaw), name: get("item") || trRow(idRaw)?.name || `Item ${idRaw}`,
      house: houseOf(get("house")) ?? state.allHouses[0].id, qty: Math.max(0, Math.round(+get("qty") || 0)),
      price: cop(get("price_each_g")), cut: cop(get("ah_cut_g")), dep: cop(get("deposit_g")), strat: stratOf(get("strategy")), note: get("note"),
    };
    if (type !== "fee" && !rec.qty) { bad++; continue; }
    byId.has(rec.id) ? replaced++ : added++;
    byId.set(rec.id, rec);
  }
  TR.list = [...byId.values()];
  trSave(); renderTrades();
  return `Imported ${added} new trade${added === 1 ? "" : "s"}${replaced ? `, updated ${replaced}` : ""}${bad ? `, skipped ${bad} row${bad === 1 ? "" : "s"} that couldn't be read` : ""}.`;
}

// ---------- wiring ----------
// Capture phase, so a button on a table row doesn't also open the item window.
window.addEventListener("click", e => {
  const log = e.target.closest("[data-log]");
  if (log) {
    e.preventDefault(); e.stopPropagation();
    let pre = {};
    try { pre = JSON.parse(log.dataset.log); } catch {}
    // From the item window: sell if you hold it, otherwise buy at the cheapest lowest buyout shown.
    if (pre.auto) {
      const held = trLedger().held.find(x => String(x.item) === String(pre.item)), r = trRow(pre.item);
      const opts = r ? state.houses.filter(h => r.per[h.idx]) : [];
      const sellAt = held && trValue(held)?.mkt.o;  // a house you can sell it in, where it's worth most
      if (sellAt) {
        pre = { type: "sell", item: pre.item, house: sellAt.h.id, qty: held.qty, price: Math.max(1, sellAt.lowRaw - 1), strat: held.lots[0].strat };
      } else {
        const best = opts.slice().sort((a, b) => r.per[a.idx][0] - r.per[b.idx][0])[0];
        pre = { type: "buy", item: pre.item, house: best?.id, qty: 1, price: best ? r.per[best.idx][0] : null, strat: "other" };
      }
    }
    openTradeForm(pre);
    return;
  }
  const sell = e.target.closest("[data-tr-sell]");
  if (sell) {
    e.preventDefault(); e.stopPropagation();
    const id = trItemId(sell.dataset.trSell), held = trLedger().held.find(x => String(x.item) === String(id)), v = held && trValue(held);
    const o = v ? v.mkt.o : null;  // where it's worth most at market value among houses you can sell in, listed 1c under its cheapest
    openTradeForm({ type: "sell", item: id, name: held?.name, house: o?.h.id, qty: held?.qty || 1, price: o ? Math.max(1, o.lowRaw - 1) : null, strat: held?.lots[0].strat });
    return;
  }
  const ed = e.target.closest("[data-tr-edit]");
  if (ed) {
    e.preventDefault(); e.stopPropagation();
    const t = TR.list.find(x => x.id === ed.dataset.trEdit);
    if (t) openTradeForm(t, t.id);
    return;
  }
  const del = e.target.closest("[data-tr-del]");
  if (del) {
    e.preventDefault(); e.stopPropagation();
    const i = TR.list.findIndex(x => x.id === del.dataset.trDel);
    if (i >= 0) { TR.undo = TR.list[i]; TR.list.splice(i, 1); trSave(); renderTrades(); }
    return;
  }
  if (e.target.closest("[data-tr-undo]")) {
    e.stopPropagation();
    if (TR.undo) { TR.list.push(TR.undo); TR.undo = null; trSave(); renderTrades(); }
    return;
  }
  const st = e.target.closest("tr[data-tr-strat]");
  if (st) {
    e.stopPropagation();
    TR.strat = TR.strat === st.dataset.trStrat ? "" : st.dataset.trStrat;
    trF("tr-strat").value = TR.strat;
    renderTrades();
    return;
  }
  const tp = e.target.closest("[data-tf-type]");
  if (tp) { trSetType(tp.dataset.tfType); return; }
  const pp = e.target.closest("[data-tf-price]");
  if (pp) {
    const c = +pp.dataset.tfPrice;
    trF("tf-price").value = moneyText(TR.type === "sell" ? Math.max(1, c - 1) : c);
    trAutoCut(); trHint();
  }
}, true);

{
  const dlg = trDialog();
  dlg.addEventListener("click", e => { if (e.target === dlg) dlg.close(); });  // backdrop closes it
  trF("tf-item").addEventListener("input", e => { trItemOptions(e.target.value); trPickItem(e.target.value); });
  trF("tf-item").addEventListener("change", e => trPickItem(e.target.value));
  for (const id of ["tf-house", "tf-qty", "tf-price"]) trF(id).addEventListener("input", () => { trAutoCut(); trHint(); });
  trF("tf-house").addEventListener("change", () => { trAutoCut(); trHint(); });
  trF("tf-cut").addEventListener("input", () => { TR.cutTouched = trF("tf-cut").value.trim() !== ""; trHint(); });
  trF("tf-dep").addEventListener("input", trHint);
  trF("trade-form").addEventListener("submit", e => { e.preventDefault(); trSubmit(false); });
  trF("tf-again").addEventListener("click", () => trSubmit(true));
  trF("tr-add").addEventListener("click", () => openTradeForm({}));
  trF("tr-export").addEventListener("click", trExport);
  trF("tr-import").addEventListener("click", () => trF("tr-file").click());
  trF("tr-file").addEventListener("change", async e => {
    const f = e.target.files[0];
    if (!f) return;
    trF("tr-msg").textContent = trImport(await f.text());
    e.target.value = "";
  });
  trF("tr-strat").innerHTML = `<option value="">All strategies</option>` + STRATS.map(([k, n]) => `<option value="${k}">${n}</option>`).join("");
  trF("tf-strat").innerHTML = STRATS.map(([k, n]) => `<option value="${k}">${n}</option>`).join("");
  trF("tr-strat").addEventListener("change", e => { TR.strat = e.target.value; renderTrades(); });
  trF("tr-period").value = TR.period;
  trF("tr-period").addEventListener("change", e => { TR.period = e.target.value; localStorage.setItem("trPeriod", TR.period); renderTrades(); });
  // (No app.js helpers up here: this runs before app.js loads.)
  // Another tab of this site logged or deleted a trade: pick it up.
  window.addEventListener("storage", e => { if (e.key === TR_KEY) { trLoad(); renderTrades(); } });
}

// ---------- characters and net worth ----------
// localStorage "chars": { chars: [{ id, name, house }], hist: [{ t, char, wallet, bids, listed }] (every update,
// copper), nw: [{ t, wallet, bids, listed, items }] (net worth points for the chart) }. Per browser only.
const CH_KEY = "chars";
const CH = { chars: [], hist: [], nw: [], editing: null };
function chLoad() {
  try { const o = JSON.parse(localStorage.getItem(CH_KEY) || "{}"); CH.chars = o.chars || []; CH.hist = o.hist || []; CH.nw = o.nw || []; }
  catch { CH.chars = []; CH.hist = []; CH.nw = []; }
}
function chSave() { localStorage.setItem(CH_KEY, JSON.stringify({ v: 1, chars: CH.chars, hist: CH.hist, nw: CH.nw })); }
chLoad();
const chLatest = id => CH.hist.filter(h => h.char === id).sort((a, b) => b.t - a.t);
function chListedNet(c, h) { const hs = trHouse(c.house); return (h?.listed || 0) * (1 - (hs ? hs.cut : 0.05)); }
// Net worth now: each character's latest update, plus items held from the trade log at today's prices.
function nwNow() {
  let wallet = 0, bids = 0, listed = 0;
  for (const c of CH.chars) { const h = chLatest(c.id)[0]; if (!h) continue; wallet += h.wallet; bids += h.bids; listed += chListedNet(c, h); }
  const items = trLedger().held.reduce((a, h) => { const v = trValue(h); return a + (v ? v.mkt.value : 0); }, 0);
  return { t: Date.now(), wallet, bids, listed: Math.round(listed), items: Math.round(items) };
}
const nwTotal = p => p.wallet + p.bids + p.listed + p.items;
function nwSnap() { if (!CH.chars.length) return; CH.nw.push(nwNow()); chSave(); }
// One point every 6 hours at most when the tab is opened, so the chart moves with prices too.
function nwAutoSnap() { const last = CH.nw[CH.nw.length - 1]; if (CH.chars.length && state.allHouses?.length && (!last || Date.now() - last.t > 6 * 3600e3)) nwSnap(); }

function renderNetWorth() {
  const now = nwNow(), total = nwTotal(now);
  const prev = CH.nw.filter(p => p.t < Date.now() - 86400e3).pop();
  document.getElementById("nw-strip").innerHTML = `
    <div class="tr-kpi"><span class="dim">Net worth</span><b>${money(total)}</b><span class="dim">${prev ? `${trSigned(total - nwTotal(prev))} vs ${esc(trWhen(prev.t))}` : `${CH.chars.length} character${CH.chars.length === 1 ? "" : "s"}`}</span></div>
    <div class="tr-kpi"><span class="dim">Wallet gold</span><b>${money(now.wallet)}</b><span class="dim">bags, latest update each</span></div>
    <div class="tr-kpi"><span class="dim">In bids</span><b>${money(now.bids)}</b><span class="dim">locked in your bids</span></div>
    <div class="tr-kpi"><span class="dim">Listed + items held</span><b>${money(now.listed + now.items)}</b><span class="dim">listed ${money(now.listed)} · held ${money(now.items)}</span></div>`;
  document.querySelector("#ch-table tbody").innerHTML = CH.chars.map(c => {
    const [h, before] = chLatest(c.id), hs = trHouse(c.house);
    return `<tr data-ch="${esc(c.id)}"><td>${esc(c.name)}</td><td>${hs ? swatch(hs) : ""}${esc(trHouseName(c.house))}</td>
      <td class="num">${h ? money(h.wallet) : "–"}</td><td class="num">${h?.bids ? money(h.bids) : `<span class="dim">–</span>`}</td>
      <td class="num">${h?.listed ? money(Math.round(chListedNet(c, h))) : `<span class="dim">–</span>`}</td>
      <td class="num">${h ? money(Math.round(h.wallet + h.bids + chListedNet(c, h))) : "–"}</td>
      <td class="num">${h && before ? trSigned(h.wallet - before.wallet) : `<span class="dim">–</span>`}</td>
      <td class="num dim" data-v="${h?.t || ""}">${h ? esc(trWhen(h.t)) : "–"}</td>
      <td class="tr-act"><button type="button" class="fk tr-mini" data-ch-edit="${esc(c.id)}" title="Enter today's gold">Update</button></td></tr>`;
  }).join("") || `<tr><td colspan="9" class="dim">Add your characters to track wallet gold and net worth.</td></tr>`;
  const pts = CH.nw.slice().sort((a, b) => a.t - b.t);
  document.getElementById("nw-chart").innerHTML = pts.length >= 2 ? nwChartSvg(pts) :
    `<p class="note">${CH.chars.length ? "The chart starts once there are two net worth points: each character update, Snapshot now, and a point every 6 hours you open this tab add one." : ""}</p>`;
  document.getElementById("nw-table").innerHTML = pts.length ? `<table class="grid"><thead><tr><th>When</th><th class="num">Wallet</th><th class="num">Bids</th><th class="num">Listed</th><th class="num">Items held</th><th class="num">Net worth</th></tr></thead><tbody>${
    pts.slice().reverse().map(p => `<tr><td data-v="${p.t}">${esc(trWhen(p.t))}</td><td class="num">${money(p.wallet)}</td><td class="num">${money(p.bids)}</td><td class="num">${money(p.listed)}</td><td class="num">${money(p.items)}</td><td class="num">${money(nwTotal(p))}</td></tr>`).join("")}</tbody></table>` : "";
}
// One line: total net worth over time. Hover for the breakdown at each point.
function nwChartSvg(pts) {
  const W = 900, H = 200, L = 70, R = 12, T = 12, B = 24;
  const t0 = pts[0].t, t1 = pts[pts.length - 1].t, vals = pts.map(nwTotal);
  let lo = Math.min(...vals), hi = Math.max(...vals);
  if (hi === lo) { hi += 10000; lo = Math.max(0, lo - 10000); }
  const step = niceStep((hi - lo) / 4); lo = Math.floor(lo / step) * step; hi = Math.ceil(hi / step) * step;
  const x = t => L + (t1 === t0 ? 0 : (t - t0) / (t1 - t0)) * (W - L - R), y = v => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  const ticks = []; for (let v = lo; v <= hi + 1; v += step) ticks.push(v);
  const path = pts.map((p, i) => `${i ? "L" : "M"}${x(p.t).toFixed(1)},${y(nwTotal(p)).toFixed(1)}`).join("");
  const span = t1 - t0;
  return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Net worth over time">
    <g class="axis">${ticks.map(v => `<line class="gridline" x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/><text x="${L - 6}" y="${y(v) + 3.5}" text-anchor="end">${esc(moneyShort(v))}</text>`).join("")}
      <text x="${L}" y="${H - 6}">${esc(fmtTime(t0 / 1000, span / 1000))}</text><text x="${W - R}" y="${H - 6}" text-anchor="end">${esc(fmtTime(t1 / 1000, span / 1000))}</text></g>
    <path d="${path}" fill="none" stroke="var(--amber)" stroke-width="2" stroke-linejoin="round"/>
    ${pts.map(p => `<circle cx="${x(p.t).toFixed(1)}" cy="${y(nwTotal(p)).toFixed(1)}" r="3" fill="var(--amber)" stroke="var(--surface-1)" stroke-width="2"/>`).join("")}
    ${pts.map((p, i) => { const a = i ? (x(pts[i - 1].t) + x(p.t)) / 2 : L, b = i < pts.length - 1 ? (x(p.t) + x(pts[i + 1].t)) / 2 : W - R;
      return `<rect class="nw-hit" x="${a}" y="${T}" width="${Math.max(1, b - a)}" height="${H - T - B}" fill="transparent"><title>${esc(`${trWhen(p.t)}\nNet worth ${moneyText(nwTotal(p))}\nWallet ${moneyText(p.wallet)} · bids ${moneyText(p.bids)}\nListed ${moneyText(p.listed)} · items held ${moneyText(p.items)}`)}</title></rect>`; }).join("")}
  </svg>`;
}
function openCharForm(id) {
  const c = CH.chars.find(x => x.id === id), h = c ? chLatest(c.id)[0] : null;
  CH.editing = c ? c.id : null;
  document.getElementById("cf-house").innerHTML = state.allHouses.map(x => `<option value="${x.id}">${esc(x.name)}</option>`).join("");
  document.getElementById("char-title").textContent = c ? `Update ${c.name}` : "Add a character";
  document.getElementById("cf-name").value = c?.name || "";
  document.getElementById("cf-house").value = String(c?.house ?? state.houses[0]?.id ?? state.allHouses[0].id);
  document.getElementById("cf-wallet").value = h ? moneyText(h.wallet) : "";
  document.getElementById("cf-bids").value = h?.bids ? moneyText(h.bids) : "";
  document.getElementById("cf-listed").value = h?.listed ? moneyText(h.listed) : "";
  document.getElementById("cf-when").value = trToLocal(Date.now());
  document.getElementById("cf-err").textContent = "";
  document.getElementById("cf-del").hidden = !c;
  document.getElementById("char-dlg").showModal();
  document.getElementById(c ? "cf-wallet" : "cf-name").focus();
}
function chSubmit() {
  const name = document.getElementById("cf-name").value.trim(), err = document.getElementById("cf-err");
  const wallet = parseMoney(document.getElementById("cf-wallet").value);
  if (!name) return err.textContent = "Enter the character's name.";
  if (wallet == null) return err.textContent = "Enter wallet gold, like 1250g 30s or 1250.3 (gold).";
  const house = +document.getElementById("cf-house").value, t = Date.parse(document.getElementById("cf-when").value) || Date.now();
  let c = CH.chars.find(x => x.id === CH.editing);
  if (c) Object.assign(c, { name, house }); else CH.chars.push(c = { id: trNewId(), name, house });
  CH.hist.push({ t, char: c.id, wallet, bids: parseMoney(document.getElementById("cf-bids").value) || 0, listed: parseMoney(document.getElementById("cf-listed").value) || 0 });
  CH.nw.push(nwNow());
  chSave(); renderNetWorth();
  document.getElementById("char-dlg").close();
}
// Everything in one file: trades, characters, gold updates and net worth points. Restore merges by id and time.
function trBackup() {
  const blob = new Blob([JSON.stringify({ app: "wf-ah", v: 1, trades: TR.list, chars: CH.chars, hist: CH.hist, nw: CH.nw }, null, 1)], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob); a.download = `wf-ah-backup-${new Date().toISOString().slice(0, 10)}.json`;
  document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
function trRestore(text) {
  let o; try { o = JSON.parse(text); } catch { return "That isn't a backup file."; }
  if (o?.app !== "wf-ah") return "That isn't a backup made here.";
  const merge = (a, b, key) => { const m = new Map(a.map(x => [key(x), x])); for (const x of b || []) m.set(key(x), x); return [...m.values()]; };
  TR.list = merge(TR.list, o.trades, x => x.id);
  CH.chars = merge(CH.chars, o.chars, x => x.id);
  CH.hist = merge(CH.hist, o.hist, x => `${x.char}|${x.t}`);
  CH.nw = merge(CH.nw, o.nw, x => x.t).sort((a, b) => a.t - b.t);
  trSave(); chSave(); renderTrades();
  return `Restored ${(o.trades || []).length} trades and ${(o.chars || []).length} characters.`;
}
{
  const $ = id => document.getElementById(id);
  $("ch-add").addEventListener("click", () => openCharForm(null));
  $("nw-snap").addEventListener("click", () => { if (!CH.chars.length) return openCharForm(null); nwSnap(); renderNetWorth(); });
  $("char-form").addEventListener("submit", e => { e.preventDefault(); chSubmit(); });
  $("char-dlg").addEventListener("click", e => { if (e.target === $("char-dlg")) $("char-dlg").close(); });
  $("cf-del").addEventListener("click", () => {
    const id = CH.editing;
    if ($("cf-del").dataset.armed !== id) { $("cf-del").dataset.armed = id; $("cf-del").textContent = "Click again to delete"; return; }
    CH.chars = CH.chars.filter(c => c.id !== id); CH.hist = CH.hist.filter(h => h.char !== id);
    $("cf-del").dataset.armed = ""; $("cf-del").textContent = "Delete character";
    chSave(); renderNetWorth(); $("char-dlg").close();
  });
  $("char-dlg").addEventListener("close", () => { $("cf-del").dataset.armed = ""; $("cf-del").textContent = "Delete character"; });
  document.getElementById("ch-table").addEventListener("click", e => {
    const b = e.target.closest("[data-ch-edit], tr[data-ch]");
    if (b) openCharForm(b.dataset.chEdit || b.dataset.ch);
  });
  $("tr-backup").addEventListener("click", trBackup);
  $("tr-restore").addEventListener("click", () => $("tr-bfile").click());
  $("tr-bfile").addEventListener("change", async e => { const f = e.target.files[0]; if (!f) return; $("tr-msg").textContent = trRestore(await f.text()); e.target.value = ""; });
  window.addEventListener("storage", e => { if (e.key === CH_KEY) { chLoad(); if (state.allHouses?.length) renderNetWorth(); } });
}
