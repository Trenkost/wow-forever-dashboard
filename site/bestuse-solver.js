// F5 Crafting → Best Use: split a material you hold across the recipes that use it.
//
// Each recipe's next craft is scored by what it adds: its expected sales after the cut, unsold units at the
// "Unsold crafts worth" share, minus the other materials bought up the order book and the deposits expected
// lost. Sales come from the product's own market: you list 1c under the lowest buyout and share the next D days
// of sales (V a day) with the C units listed near the low, in proportion to how many you list, at most a share
// s of them:  S(u) = min(u, s·V·D, V·D·u ÷ (u + C)). A unit that sells is expected to expire (1 − t) ÷ t times
// first (t = sell-through), one that never sells loses a deposit every day. Selling the material as is is scored
// the same way and is the bar every craft must beat. A greedy pass gives the material one craft at a time to the
// ticked recipe whose next craft earns the most per unit of material. The plan, order books and settings are
// documented in the README (Crafting: Best Use).

// ---------- solver (pure: no DOM, no app state) ----------
// rows: [{ n, makes, reagents: [[id, qty]], mk, on, lock }]; raw: { mk, on, lock } where mk = { net, V, C, t, dep }.
// book(id): a fresh copy of that material's order book [[price, units], ...]; vendor(id): vendor price or null.
// Returns rows with k (crafts), sold, profit, dep, other, plus raw { units, sold, value, dep }, left and spend.
function buSolve({ M, Q, rows, raw, book, vendor, D = 3, share = 0.5, unsold = 0, deposits = true, maxSpend = Infinity }) {
  const books = new Map();
  const bk = id => { if (!books.has(id)) books.set(id, book(id) || []); return books.get(id); };
  const buy = (id, q, take) => {
    const v = vendor(id);
    if (v != null) return v * q;
    let cost = 0, left = q;
    for (const lv of bk(id)) { const n = Math.min(lv[1], left); cost += n * lv[0]; left -= n; if (take) lv[1] -= n; if (!left) break; }
    return left ? null : cost;
  };
  const sold = (u, mk) => mk.V > 0 && u > 0 ? Math.min(u, share * mk.V * D, mk.V * D * u / (u + mk.C)) : 0;
  const sell = (mk, u, add) => {
    const s = sold(u + add, mk) - sold(u, mk), un = add - s;
    const dep = deposits ? (s * (1 - mk.t) / mk.t + un * D) * mk.dep : 0;
    return { s, dep, v: s * mk.net + un * mk.net * unsold - dep };
  };
  const next = r => {
    const sv = sell(r.mk, r.k * r.makes, r.makes);
    let cost = 0;
    for (const [id, q] of r.reagents) { if (id === M) continue; const c = buy(id, q, false); if (c == null) return null; cost += c; }
    return { ...sv, cost, pi: sv.v - cost, per: (sv.v - cost) / r.n };
  };
  let left = Q, spend = 0;
  const take = (r, nx) => {
    for (const [id, q] of r.reagents) if (id !== M) buy(id, q, true);
    r.k++; r.sold += nx.s; r.profit += nx.pi; r.dep += nx.dep; r.other += nx.cost; left -= r.n; spend += nx.cost;
  };
  for (const r of rows) Object.assign(r, { k: 0, sold: 0, profit: 0, dep: 0, other: 0 });
  // Locked recipes first, in the order given, as far as the material and listings allow.
  for (const r of rows) {
    if (!r.on || r.lock == null) continue;
    while (r.k < r.lock && r.n <= left) { const nx = next(r); if (!nx) break; take(r, nx); }
  }
  const rawLock = raw.on && raw.lock != null ? Math.min(raw.lock, left) : 0;
  left -= rawLock;
  // The bar: what the material left would fetch sold as is, per unit (0 when you'd rather keep it).
  const floor = () => raw.on && raw.lock == null && left ? sell(raw.mk, rawLock, left).v / left : 0;
  for (;;) {
    let best = null, bn = null;
    const bar = floor();
    for (const r of rows) {
      if (!r.on || r.lock != null || r.n > left) continue;
      const nx = next(r);
      if (!nx || nx.pi <= 0 || nx.per <= bar || spend + nx.cost > maxSpend) continue;
      if (!best || nx.per > bn.per) { best = r; bn = nx; }
    }
    if (!best) break;
    take(best, bn);
  }
  const rawUnits = rawLock + (raw.on && raw.lock == null ? left : 0);
  const rs = sell(raw.mk, 0, rawUnits);
  const one = sell(raw.mk, 0, 1);
  // Score recipes that got no crafts, for the table: their first craft against fresh books.
  books.clear();
  for (const r of rows) if (!r.k) { const nx = next(r); r.first = nx; }
  return { rows, left: left - (rawUnits - rawLock), spend, raw: { units: rawUnits, sold: rs.s, value: rawUnits ? rs.v : 0, dep: rawUnits ? rs.dep : 0, one: one.v } };
}
if (typeof module !== "undefined") module.exports = { buSolve };
