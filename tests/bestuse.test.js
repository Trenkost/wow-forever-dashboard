// Best Use solver (site/bestuse-solver.js). Run: node --test tests/*.test.js
const test = require("node:test");
const assert = require("node:assert");
const { buSolve } = require("../site/bestuse-solver.js");

const mk = (net, V, C = 0, t = 1, dep = 0) => ({ net, V, C, t, dep });
const recipe = (n, net, V, other = [], extra = {}) => ({ n, makes: 1, reagents: [[1, n], ...other], mk: mk(net, V), on: true, lock: null, ...extra });
const base = { M: 1, book: () => [], vendor: () => null, D: 1, share: 1, unsold: 0, deposits: false };

test("best per unit of material first, until its market is used up", () => {
  const a = recipe(4, 400, 3), b = recipe(10, 500, 100);
  const r = buSolve({ ...base, Q: 40, rows: [a, b], raw: { mk: mk(10, 1000), on: true, lock: null } });
  assert.equal(a.k, 3);          // 100 a unit, but only 3 sell a day
  assert.equal(b.k, 2);          // 50 a unit with the 28 left
  assert.equal(r.raw.units, 8);  // the rest sold as is
});

test("a craft that earns less per unit than selling as is gets nothing", () => {
  const a = recipe(5, 40, 100);  // 8 a unit
  const r = buSolve({ ...base, Q: 20, rows: [a], raw: { mk: mk(10, 1000), on: true, lock: null } });
  assert.equal(a.k, 0);
  assert.equal(r.raw.units, 20);
});

test("unticking selling as is lets lower crafts use the material", () => {
  const a = recipe(5, 40, 100);
  const r = buSolve({ ...base, Q: 20, rows: [a], raw: { mk: mk(10, 1000), on: false, lock: null } });
  assert.equal(a.k, 4);
  assert.equal(r.raw.units, 0);
});

test("shared order book: two recipes buying the same material push its price up", () => {
  const book = id => id === 2 ? [[10, 2], [1000, 50]] : [];
  const a = recipe(1, 100, 100, [[2, 1]]), b = recipe(1, 90, 100, [[2, 1]]);
  buSolve({ ...base, Q: 10, book, rows: [a, b], raw: { mk: mk(0, 0), on: false, lock: null } });
  assert.equal(a.k + b.k, 2);    // only two cheap units of material 2 listed; the rest cost more than a craft returns
});

test("competition near the low cuts expected sales", () => {
  const a = { ...recipe(1, 100, 10), mk: mk(100, 10, 30) };
  buSolve({ ...base, Q: 50, rows: [a], raw: { mk: mk(0, 0), on: false, lock: null } });
  // S(u) = 10u / (u + 30): the 10th unit adds 10*10/40 - 10*9/39 ≈ 0.19 of a sale ≈ 19 copper > 0
  assert.ok(a.k > 0 && a.sold < a.k);
});

test("locks are honoured and the rest splits around them", () => {
  const a = recipe(4, 400, 100, [], { lock: 1 }), b = recipe(4, 300, 100);
  buSolve({ ...base, Q: 12, rows: [a, b], raw: { mk: mk(0, 0), on: false, lock: null } });
  assert.equal(a.k, 1);
  assert.equal(b.k, 2);
});

test("deposits from sell-through lower profit", () => {
  const a = { ...recipe(1, 100, 100), mk: mk(100, 100, 0, 0.5, 20) };
  buSolve({ ...base, Q: 1, deposits: true, rows: [a], raw: { mk: mk(0, 0), on: false, lock: null } });
  assert.equal(a.profit, 80);    // one expected expiry before the sale
});

test("max spend stops buying", () => {
  const book = id => id === 2 ? [[50, 100]] : [];
  const a = recipe(1, 100, 100, [[2, 1]]);
  const r = buSolve({ ...base, Q: 10, book, maxSpend: 120, rows: [a], raw: { mk: mk(0, 0), on: false, lock: null } });
  assert.equal(a.k, 2);
  assert.equal(r.spend, 100);
});
