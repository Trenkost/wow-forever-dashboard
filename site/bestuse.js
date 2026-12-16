// F5 Crafting → Best Use view. The solver and how it scores crafts are in bestuse-solver.js.
const BU_KEY = "bestUse";
const BU_DEF = { mat: null, qty: 20, days: 3, band: 0.05, share: 0.5, minSold: 0, minThr: 0, unsold: 0, deposits: true, maxSpend: null, raw: true, untick: [], locks: {}, rawLock: null };
state.bu = { ...BU_DEF, ...JSON.parse(localStorage.getItem(BU_KEY) || "{}") };
state.craftMode = localStorage.getItem("craftMode") === "best" ? "best" : "profit";
const buSave = () => localStorage.setItem(BU_KEY, JSON.stringify(state.bu));
let buBooks = null, buBooksP = null;
function loadBooks() {
  buBooksP ||= getJSON("data/crafting-books.json").catch(() => ({ missing: true })).then(b => buBooks = b);
  return buBooksP;
}

function setCraftMode(mode) {
  state.craftMode = mode;
  localStorage.setItem("craftMode", mode);
  document.querySelectorAll("#craft-mode [data-craft-mode]").forEach(b => b.setAttribute("aria-selected", b.dataset.craftMode === mode));
  document.getElementById("craft-profit").hidden = mode !== "profit";
  document.getElementById("craft-best").hidden = mode !== "best";
  document.getElementById("craft-title").textContent = mode === "best" ? "Best use of a material" : "Crafting for profit";
  if (state.view === "craft") renderCraft();
}

// Materials that some recipe uses, by name, for the picker.
function buMaterials(c) {
  const ids = new Set();
  for (const r of Object.values(c.recipes)) for (const [m] of r[4]) ids.add(m);
  return [...ids].map(id => [id, craftName(id)]).sort((a, b) => a[1].localeCompare(b[1]));
}

async function renderBestUse() {
  const el = document.getElementById("craft-best");
  const c = state.craft, H = state.houses, o = state.bu;
  await loadBooks();
  if (state.craftMode !== "best") return;
  const hsel = document.getElementById("craft-house");
  const cur = H.find(h => String(h.id) === hsel.value) || H[0];
  const mats = buMaterials(c);
  if (o.mat == null || !mats.some(([id]) => id === o.mat)) o.mat = null;
  const M = o.mat, Q = Math.max(0, Math.floor(o.qty || 0));
  const R = Math.round, pct = v => `${Math.round(v * 100)}%`;
  const sgn = v => v < 0 ? "−" + money(-v) : money(v);
  const nm = craftName, vend = new Set(c.vendor || []);
  const icon = id => { const i = state.items[id]; return itemCell({ id, name: nm(id), quality: i?.[1] || "COMMON", icon: i?.[4] || "" }); };
  const hasBooks = buBooks && !buBooks.missing;
  const bookOf = (id, hid) => {
    if (!hasBooks) return null;
    const i = buBooks.houses.indexOf(+hid), b = buBooks.items[String(id)]?.[i];
    return b ? b.map(x => [...x]) : null;
  };
  const liq = (id, hid) => { const i = state.liq?.houses?.indexOf(+hid) ?? -1, x = i < 0 ? null : state.liq.items[String(id)]?.[i]; return x && x[0] != null ? x : null; };
  const vendorOf = id => state.vendor?.[String(id)] ?? 0;
  const sel = (key, label, tip, opts) => `<label title="${esc(tip)}">${label} <select data-bu="${key}">${opts.map(([v, t]) =>
    `<option value="${v}"${String(o[key] ?? "") === String(v) ? " selected" : ""}>${t}</option>`).join("")}</select></label>`;

  function solveFor(h) {
    const hid = String(h.id), calc = c.calc[hid] || {}, keep = craftFilter(hid), dr = depositRate(h), P = c.reagents[hid] || {};
    // Without published order books (before the first hourly run that writes them), each material is bought at
    // today's unit price with no depth, and each product's competition is unknown (0 near the low).
    const market = (id, fallbackUnit) => {
      // Price: the pricing engine's fair price (where it settles over the next day), else the cheapest listing.
      const L = liq(id, hid), b = bookOf(id, hid), fair = typeof engineRec === "function" ? engineRec(id, hid)?.[0] : null;
      const p0 = fair ?? b?.[0]?.[0] ?? fallbackUnit;
      const C = b ? b.filter(([p]) => p <= p0 * (1 + o.band)).reduce((s, x) => s + x[1], 0) : 0;
      return { p0, net: p0 ? R((fair ? p0 : p0 - 1) * (1 - h.cut)) : null, C, V: L?.[0] ?? 0, t: Math.min(Math.max(L?.[1] ?? 0.5, 0.01), 1), dep: dr * vendorOf(id) };
    };
    const untick = new Set(o.untick), locks = o.locks || {};
    const rows = Object.entries(c.recipes).filter(([, r]) => r[4].some(([m]) => m === M))
      .map(([rid, rec]) => ({ rid, rec, x: calc[rid] }))
      .filter(r => r.x && (!state.profs.size || state.profs.has(r.rec[1]))).filter(keep)
      .map(r => {
        const makes = r.rec[3], x = r.x;
        const unit = x[1] != null ? R(x[1] / makes / (1 - h.cut)) + 1 : null;
        return { ...r, n: r.rec[4].find(([m]) => m === M)[1], makes, reagents: r.rec[4], mk: market(r.rec[2], unit),
          on: !untick.has(r.rid), lock: h === cur && locks[r.rid] != null ? locks[r.rid] : null };
      })
      .filter(r => r.mk.net && r.mk.V >= (o.minSold || 0) && r.mk.t >= (o.minThr || 0));
    const rawMk = market(M, P[M] ?? null);
    const res = buSolve({ M, Q, rows, raw: { mk: rawMk, on: o.raw && rawMk.net != null, lock: h === cur ? o.rawLock : null },
      book: id => bookOf(id, hid) || (P[id] != null ? [[P[id], Infinity]] : []),
      vendor: id => vend.has(id) && P[id] != null ? P[id] : null,  // F5 prices vendor reagents at the vendor
      D: o.days, share: o.share, unsold: o.unsold, deposits: o.deposits, maxSpend: o.maxSpend ? o.maxSpend * 10000 : Infinity });
    for (const r of rows) { r.each = r.k ? r.profit / r.k : r.first?.pi ?? 0; r.per = r.each / r.n; }
    const made = rows.filter(r => r.k);
    const profit = made.reduce((s, r) => s + r.profit, 0) + res.raw.value;
    const all = buSolve({ M, Q, rows: [], raw: { mk: rawMk, on: rawMk.net != null, lock: null }, book: () => [], vendor: () => null,
      D: o.days, share: o.share, unsold: o.unsold, deposits: o.deposits });
    return { h, rows, made, res, rawMk, profit, allRaw: all.raw.value,
      sold: made.reduce((s, r) => s + r.sold, 0), units: made.reduce((s, r) => s + r.k * r.makes, 0),
      best: [...made].sort((a, b) => b.profit - a.profit)[0] };
  }

  const matOpts = mats.map(([id, n]) => `<option value="${esc(n)}"></option>`).join("");
  const head = `<div class="controls bu-inputs">
      <label>Material <span class="bu-mat">${M != null ? `<span class="bu-mat-icon">${icon(M)}</span>` : ""}<input list="bu-mats" id="bu-mat" placeholder="Type a material" value="${M != null ? esc(nm(M)) : ""}" autocomplete="off"></span><datalist id="bu-mats">${matOpts}</datalist></label>
      <label>I have <input type="number" min="1" step="1" data-bu="qty" value="${Q || ""}" style="width:6em"></label>
      <label>House <select id="bu-house">${H.map(h => `<option value="${h.id}"${h === cur ? " selected" : ""}>${esc(h.name)}</option>`).join("")}</select></label>
      ${[["skill", "Only recipes I can craft", "Uses the skill typed next to each profession"], ["complete", "Hide recipes missing a price", ""], ["selling", "Only items that sell", "Hides products selling under 1 a day"]]
        .map(([k, l, t]) => `<label class="check"${t ? ` title="${esc(t)}"` : ""}><input type="checkbox" data-ck-opt="${k}"${craftOpt(k) ? " checked" : ""}> ${l}</label>`).join("")}
    </div>
    <details class="bu-mkt" id="bu-mkt"${state.buMktOpen ?? !matchMedia("(max-width: 700px)").matches ? " open" : ""}><summary>Market filters <span class="dim">${o.days} day${o.days === 1 ? "" : "s"} · within ${pct(o.band)} · max ${pct(o.share)} of sales · deposits ${o.deposits ? "on" : "off"}</span></summary>
      <div class="controls bu-inputs bu-market">
      ${sel("days", "Sell over", "Days of 24-hour listings you'll relist for", [[1, "1 day"], [3, "3 days"], [7, "7 days"]])}
      ${sel("band", "Competing within", "Listings this close above the lowest buyout compete with yours for the same buyers", [[0.01, "1%"], [0.05, "5%"], [0.1, "10%"], [0.25, "25%"]])}
      ${sel("share", "Max share of sales", "The most of a product's sales over those days you expect to win", [[0.25, "25%"], [0.5, "50%"], [0.75, "75%"], [1, "100%"]])}
      ${sel("minSold", "Min sold/day", "Leave out products that sell fewer a day in this house", [[0, "any"], [10, "10"], [50, "50"], [100, "100"]])}
      ${sel("minThr", "Min sell-through", "Leave out products where fewer of the listings leaving the AH were bought", [[0, "any"], [0.25, "25%"], [0.5, "50%"], [0.75, "75%"]])}
      ${sel("unsold", "Unsold crafts worth", "What a craft still unsold after the last listing counts for", [[0, "0%"], [0.5, "50%"], [1, "100%"]])}
      <label class="check" title="Deposits lost on listings that expire unsold, from each product's sell-through"><input type="checkbox" data-bu="deposits"${o.deposits ? " checked" : ""}> Count deposits</label>
      <label title="Stop buying other materials past this much gold">Max spend <input type="number" min="0" step="1" data-bu="maxSpend" value="${o.maxSpend ?? ""}" placeholder="no limit" style="width:6em"> g</label>
      </div></details>`;
  if (M == null || !Q) {
    el.innerHTML = head + `<p class="note">Pick a material you have and how many. Best Use looks through every recipe that takes it${state.profs.size ? " in your professions" : ""}, and splits it across the ones that earn the most per unit, with selling it as is as the bar to beat.</p>`;
    return;
  }

  const S = H.map(solveFor), s = S[H.indexOf(cur)];
  const hc = h => `var(--${h.name.toLowerCase()})`;
  const cards = S.map(x => `<button class="stat bu-house${x.h === cur ? " on" : ""}" data-bu-house="${x.h.id}" style="--hc:${hc(x.h)}">
      <div class="label"><span><i class="sw" style="background:${hc(x.h)}"></i>${esc(x.h.name)}</span>${x.h === cur ? `<span class="dim">shown</span>` : ""}</div>
      <div class="value ${x.profit > 0 ? "good" : ""}">${sgn(R(x.profit))}</div>
      <dl><dt>Selling all ${Q} as is</dt><dd>${sgn(R(x.allRaw))}</dd><dt>Best use</dt><dd>${x.best ? esc(nm(x.best.rec[2])) : "sell as is"}</dd><dt>Expected to sell in ${o.days}d</dt><dd>${x.units ? `${R(x.sold)} of ${x.units}` : "–"}</dd></dl></button>`).join("");

  // Shopping list: the other materials of the crafts made, bought up fresh books (vendor ones at the vendor price).
  const P = c.reagents[String(cur.id)] || {}, shop = {};
  for (const r of s.made) for (const [m, q] of r.reagents) if (m !== M) { shop[m] ||= { m, q: 0 }; shop[m].q += q * r.k; }
  for (const x of Object.values(shop)) {
    if (vend.has(x.m) && P[x.m] != null) { x.cost = P[x.m] * x.q; x.vendor = true; continue; }
    const b = bookOf(x.m, cur.id) || (P[x.m] != null ? [[P[x.m], Infinity]] : []);
    let cost = 0, left = x.q; for (const [p, u] of b) { const n = Math.min(u, left); cost += n * p; left -= n; if (!left) break; }
    x.cost = left ? null : cost;
  }
  const shopL = Object.values(shop).sort((a, b) => (b.cost ?? 0) - (a.cost ?? 0));
  const shopping = `<section class="panel bu-shop-top"><h3 class="panel-head">Shopping list <span>${esc(cur.name)} · ${shopL.length} material${shopL.length === 1 ? "" : "s"} · ${moneyText(R(s.res.spend))}</span></h3>
      ${shopL.length ? `<div class="bu-shop-grid">${shopL.map(x => `<div class="bu-si" data-bu-open="${x.m}">${icon(x.m)}<span class="bu-si-q">×${x.q}</span><span class="dim">${x.vendor ? "vendor" : "AH"}</span><span class="bu-si-c">${x.cost == null ? `<span class="bad">not enough listed</span>` : money(R(x.cost))}</span></div>`).join("")}</div>`
        : `<p class="note">Nothing to buy: ${s.made.length ? "the crafts need only this material and vendor items" : "no craft beats selling it as is right now"}.</p>`}</section>`;

  const rawEach1 = R(s.res.raw.one), rk = s.rawMk, useRaw = o.raw && rk.net != null;
  const onRows = s.rows.filter(r => r.on).sort((a, b) => b.per - a.per), offRows = s.rows.filter(r => !r.on);
  const bar = useRaw ? rawEach1 : 0;
  const above = onRows.filter(r => r.per >= bar), below = onRows.filter(r => r.per < bar);
  const LIM = state.buShowAll ? Infinity : 12;
  const thin = mk => mk.V < 100 ? `<span class="tag thin" title="Sells under 100 a day: the backtests found these risky">thin</span>` : "";
  const slow = mk => mk.t < 0.5 ? `<span class="tag slow" title="Under half of the listings leaving the AH were bought">slow</span>` : "";
  const mktCell = mk => `${mk.V ? num1(mk.V) : "0"}/day · ${pct(mk.t)}<div class="dim bu-sub" title="Units listed within ${pct(o.band)} of the lowest buyout: they compete with yours">${hasBooks ? `${mk.C.toLocaleString()} near ` : ""}${mk.p0 ? moneyText(mk.p0) : "not listed"}</div>`;
  const row = r => {
    const mats = r.reagents.map(([m, q]) => `${q}× ${m === M ? `<b class="ck-this">${esc(nm(m))}</b>` : esc(nm(m))}${vend.has(m) ? ` <span class="dim">vendor</span>` : ""}`).join(" · ");
    const u = r.k * r.makes, vs = R(r.per - bar), locked = r.lock != null;
    return `<tr data-bu-open="${r.rec[2]}" class="${r.on ? "" : "bu-off"}${r.k ? " bu-pick" : ""}${r.on && useRaw && r.per < bar ? " bu-below" : ""}">
      <td class="bu-ck"><input type="checkbox" data-bu-tick="${r.rid}"${r.on ? " checked" : ""} aria-label="Include ${esc(nm(r.rec[2]))}"></td>
      <td><div>${icon(r.rec[2])}${r.makes !== 1 ? ` <span class="dim">×${r.makes}</span>` : ""}</div><div class="mats"><span class="dim">${esc(r.rec[1])} ·</span> ${craftSkillCell(r.rid, r.rec[1])} <span class="dim">·</span> ${mats}</div></td>
      <td class="num"><input class="bu-make${locked ? " locked" : ""}" type="number" min="0" step="1" data-bu-lock="${r.rid}" value="${r.k}" aria-label="Crafts of ${esc(nm(r.rec[2]))}" title="${locked ? "Locked: clear the box to let the split decide" : "Type a number to lock it"}"><div class="dim bu-sub">${r.k ? `${r.k * r.n} used` : `${r.n} each`}${locked ? " · locked" : ""}</div></td>
      <td class="num">${mktCell(r.mk)}<div class="bu-sub">${thin(r.mk)}${slow(r.mk)}</div></td>
      <td class="num ${r.each > 0 ? "good" : "bad"}">${r.first === null && !r.k ? `<span class="dim" title="Not enough of another material listed">–</span>` : sgn(R(r.each))}${r.k && r.dep > 0 ? `<div class="dim bu-sub" title="Deposits expected lost">−${moneyText(R(r.dep / r.k))} dep.</div>` : ""}</td>
      <td class="num ${r.per > bar ? "good" : "bad"}">${sgn(R(r.per))}${useRaw ? `<div class="bu-sub ${vs >= 0 ? "dim" : "bad"}">${vs >= 0 ? "+" + moneyText(vs) : "−" + moneyText(-vs)}<span class="vsr"> vs as is</span></div>` : ""}</td>
      <td class="num ${r.profit > 0 ? "good" : ""}">${r.k ? sgn(R(r.profit)) : `<span class="dim">–</span>`}${u ? `<div class="dim bu-sub" title="Expected to sell in ${o.days} days">${R(r.sold)} of ${u} sell</div>` : ""}</td></tr>`;
  };
  const rr = s.res.raw;
  const rawRow = rk.net == null ? "" : `<tr class="bu-raw" data-bu-open="${M}"><td class="bu-ck"><input type="checkbox" data-bu="raw"${o.raw ? " checked" : ""} aria-label="Sell ${esc(nm(M))} as is"></td>
      <td><div>${icon(M)} <span class="tag rawtag">sell as is</span></div><div class="mats">${o.raw ? `the bar to beat · rows below earn less per unit` : `unticked: leftover ${esc(nm(M))} is kept, and any craft that earns something can use it`}</div></td>
      <td class="num"><input class="bu-make${o.rawLock != null ? " locked" : ""}" type="number" min="0" step="1" data-bu-lock="raw" value="${rr.units}" aria-label="Units to sell as is"><div class="dim bu-sub">units${o.rawLock != null ? " · locked" : ""}</div></td>
      <td class="num">${mktCell(rk)}</td><td class="num">${sgn(rawEach1)}</td><td class="num">${sgn(rawEach1)}<div class="dim bu-sub">each</div></td>
      <td class="num ${rr.value > 0 ? "good" : ""}">${rr.units ? sgn(R(rr.value)) : `<span class="dim">–</span>`}${rr.units ? `<div class="dim bu-sub">${R(rr.sold)} of ${rr.units} sell</div>` : ""}</td></tr>`;
  const used = s.made.reduce((t, r) => t + r.k * r.n, 0), kept = Q - used - rr.units;
  const tot = `<tr class="bu-tot"><td></td><td>Total · ${used + rr.units} of ${Q} ${esc(nm(M))}${kept ? ` · ${kept} kept` : ""}</td><td class="num">${used + rr.units}</td><td></td><td></td><td class="num">${sgn(R(s.profit / Q))}</td><td class="num ${s.profit > 0 ? "good" : ""}">${sgn(R(s.profit))}</td></tr>`;
  const body = above.map(row).join("") + rawRow + below.slice(0, Math.max(3, LIM - above.length)).map(row).join("") + offRows.map(row).join("");
  const hidden = below.length - Math.max(3, LIM - above.length);

  const madeL = [...s.made].sort((a, b) => b.profit - a.profit);
  const back = s.made.reduce((t, r) => t + r.sold * r.mk.net, 0) + rr.sold * (rk.net || 0);
  const deps = s.made.reduce((t, r) => t + r.dep, 0) + rr.dep;
  const putUp = s.made.reduce((t, r) => t + R(r.mk.dep * r.makes * r.k), 0) + R(rk.dep * rr.units);
  const summary = `<section class="panel bu-sum"><h3 class="panel-head">What to make <span>${esc(cur.name)}</span></h3>
      <ul class="bu-list">${madeL.map(r => `<li data-bu-open="${r.rec[2]}"><span class="bu-q">${r.k}×</span>${icon(r.rec[2])}<span class="dim bu-li-sub">${r.k * r.n} ${esc(nm(M))} · ${sgn(R(r.profit))}</span></li>`).join("")}
        ${rk.net != null ? `<li data-bu-open="${M}"><span class="bu-q">${rr.units}×</span>${icon(M)}<span class="dim bu-li-sub">sell as is · ${rr.units ? sgn(R(rr.value)) : "none left"}</span></li>` : ""}
        ${kept ? `<li><span class="bu-q">${kept}×</span><span>${esc(nm(M))}</span><span class="dim bu-li-sub">kept</span></li>` : ""}</ul>
      <dl class="bu-totals">
        <dt>Materials to buy</dt><dd>${money(R(s.res.spend))}</dd>
        <dt title="First listings; each comes back when it sells">Deposits to put up</dt><dd>${money(putUp)}</dd>
        <dt>Sell in ${o.days} day${o.days === 1 ? "" : "s"}</dt><dd>${R(s.sold + rr.sold)} of ${s.units + rr.units}</dd>
        <dt>Back after ${Math.round(cur.cut * 100)}% cut</dt><dd>${money(R(back))}</dd>
        <dt>Deposits lost</dt><dd>${deps ? "−" + money(R(deps)) : "0"}</dd>
        <dt class="bu-big">Expected profit</dt><dd class="bu-big ${s.profit > 0 ? "good" : ""}">${sgn(R(s.profit))}</dd>
        <dt>Per ${esc(nm(M))}</dt><dd>${sgn(R(s.profit / Q))}</dd>
        <dt>vs all as is</dt><dd class="${s.profit >= s.allRaw ? "good" : "bad"}">${s.profit >= s.allRaw ? "+" : "−"}${money(Math.abs(R(s.profit - s.allRaw)))}</dd></dl></section>`;

  el.innerHTML = head + `<div class="stat-row bu-houses">${cards}</div>${shopping}
    <div class="bu-grid">
      <section class="panel bu-plan"><h3 class="panel-head">Plan <span>${esc(cur.name)} · ${onRows.length} of ${s.rows.length} recipes ticked · ${Q} ${esc(nm(M))}</span></h3>
        ${s.rows.length ? `<div class="scroll"><table class="grid bu-table"><thead><tr><th></th><th>Recipe</th>
          <th class="num" title="Crafts the split gives this recipe, and the ${esc(nm(M))} they use. Type a number to lock it">Make</th>
          <th class="num" title="Sold a day (7 days) · sell-through, and the units listed within ${pct(o.band)} of the lowest buyout: the competition your listings share buyers with">Market</th>
          <th class="num" title="Per craft: expected sales after the cut, minus the other materials bought up the order book and the deposits expected lost">Profit each</th>
          <th class="num" title="Profit each ÷ the ${esc(nm(M))} one craft takes, and how far above or below selling it as is">Per mat</th>
          <th class="num" title="Total for the crafts made, and how many are expected to sell in ${o.days} days">Profit</th></tr></thead>
          <tbody>${body}${tot}</tbody></table></div>` : `<p class="note">No recipe that takes ${esc(nm(M))} matches${state.profs.size ? " your professions and" : ""} these filters.</p>`}
        <p class="note">Each craft goes to the ticked recipe whose next one earns the most per ${esc(nm(M))}, while that beats selling it as is. Each extra craft earns less: its materials cost more up the order book, and more of your own units share the same buyers, so fewer sell in ${o.days} days. Untick a recipe to hand its share to the next best, or type in Make to lock a number.${hasBooks ? "" : " Order books appear after the next hourly update; until then materials are priced at today's cheapest listing and competition isn't counted."}${hidden > 0 ? ` <a href="#" data-bu-all>Show all ${s.rows.length} ›</a>` : ""}</p></section>
      <aside class="bu-side">${summary}</aside>
    </div>`;
}

// Opens Best Use for a material (from the item window).
function openBestUse(id, qty) {
  state.bu.mat = id; state.bu.untick = []; state.bu.locks = {}; state.bu.rawLock = null;
  if (qty) state.bu.qty = qty;
  buSave();
  document.getElementById("detail").close?.();
  document.querySelector('.fk[data-view="craft"]')?.click();
  setCraftMode("best");
}

document.getElementById("craft-mode").addEventListener("click", e => {
  const b = e.target.closest("[data-craft-mode]");
  if (b) setCraftMode(b.dataset.craftMode);
});
const buEl = document.getElementById("craft-best");
buEl.addEventListener("change", e => {
  const t = e.target, o = state.bu;
  if (t.id === "bu-mat") {
    const n = t.value.trim().toLowerCase();
    const hit = buMaterials(state.craft).find(([, name]) => name.toLowerCase() === n);
    if (!hit) return;
    o.mat = hit[0]; o.untick = []; o.locks = {}; o.rawLock = null;
  } else if (t.id === "bu-house") {
    document.getElementById("craft-house").value = t.value; o.locks = {}; o.rawLock = null;
  } else if (t.dataset.ckOpt) {
    document.getElementById(`craft-${t.dataset.ckOpt}`).checked = t.checked;
  } else if (t.dataset.buTick) {
    const s = new Set(o.untick); t.checked ? s.delete(t.dataset.buTick) : s.add(t.dataset.buTick); o.untick = [...s];
    if (!t.checked) delete o.locks[t.dataset.buTick];
  } else if (t.dataset.buLock) {
    const v = t.value === "" ? null : Math.max(0, Math.floor(+t.value));
    if (t.dataset.buLock === "raw") o.rawLock = v; else if (v == null) delete o.locks[t.dataset.buLock]; else o.locks[t.dataset.buLock] = v;
  } else if (t.dataset.bu) {
    const k = t.dataset.bu;
    if (t.type === "checkbox") o[k] = t.checked;
    else if (k === "maxSpend") o[k] = t.value === "" ? null : Math.max(0, +t.value);
    else o[k] = +t.value;
    if (k === "qty") { o.locks = {}; o.rawLock = null; }
  } else return;
  buSave();
  renderCraft();
});
buEl.addEventListener("click", e => {
  if (e.target.closest("input, select, label, summary")) return;
  const h = e.target.closest("[data-bu-house]");
  if (h) { document.getElementById("craft-house").value = h.dataset.buHouse; state.bu.locks = {}; state.bu.rawLock = null; buSave(); renderCraft(); return; }
  if (e.target.closest("[data-bu-all]")) { e.preventDefault(); state.buShowAll = true; renderBestUse(); return; }
  const op = e.target.closest("[data-bu-open]");
  if (op) openDetail(+op.dataset.buOpen);
});
buEl.addEventListener("toggle", e => { if (e.target.id === "bu-mkt") state.buMktOpen = e.target.open; }, true);
setCraftMode(state.craftMode);
