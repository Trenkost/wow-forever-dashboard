"use strict";
// ---------- Sync between devices ----------
// Your watchlist, trades, characters and net worth, price alerts and a few settings live in this browser's
// localStorage. Sync keeps a copy on a small server (sync-worker/, a free Cloudflare Worker) under a permanent
// 6-digit sync code, so a phone and a desktop with the same code see the same data. Nothing goes to this repo
// or the public site.
//
// Privacy, basic by design: the copy is encrypted here before upload (AES-GCM with a key made from the code),
// so the server only stores scrambled text. Anyone who knows your code can use it; the server allows each
// visitor only a few wrong codes per 10 minutes, so codes can't be found by trying them all.
//
// Merging: each device remembers what the data looked like at its last sync ("syncBase"). A sync is a
// three-way merge per record (a trade, a character, a watchlist item...): whatever changed on only one side
// wins, so trades logged on two devices both survive and a delete on one device carries over. If the same
// record was changed differently on both sides, this device's version wins. The server only accepts a save
// made on top of the latest version, so two devices saving at once merge instead of overwriting each other.
//
// When: on opening the page, on coming back to the tab, a few seconds after a synced key changes, and every
// few minutes while the tab is open. Loaded first, so it sees every localStorage write the other files make.
// The server address comes from sync.json, written at deploy time (no file: Sync says it isn't available).

const SY_CFG = "syncCfg", SY_BASE = "syncBase";
// What syncs. Screen layout (open panels, chart ranges, filters) stays per device.
//  list: an array of ids, rec: an array of records with .id, map: an object of values, val: one value.
const SY_KEYS = {
  watch: { kind: "list" },
  profs: { kind: "list" },
  trades: { kind: "rec", wrap: a => ({ v: 1, trades: a }), unwrap: o => Array.isArray(o) ? o : o?.trades || [] },
  alerts: { kind: "rec" },
  chars: { kind: "chars" },
  profLevels: { kind: "map" },
  houses: { kind: "val" },
  portBasis: { kind: "val" },
  sellIn: { kind: "val" },
};
const SY = { api: undefined, keys: {}, cfg: null, busy: null, again: false, timer: 0, pending: false, last: 0, err: "", applying: false, dev: "" };
try { SY.cfg = JSON.parse(localStorage.getItem(SY_CFG) || "null"); } catch { SY.cfg = null; }
if (!/^\d{6}$/.test(SY.cfg?.code || "")) SY.cfg = null;
SY.dev = localStorage.getItem("syncDevice") || (() => { const d = Math.random().toString(36).slice(2, 10); localStorage.setItem("syncDevice", d); return d; })();

// ---------- records: localStorage text <-> { recordKey: canonical JSON } ----------
const syJ = v => JSON.stringify(v);
function syParse(raw) { try { return raw == null ? null : JSON.parse(raw); } catch { return null; } }
function syToMap(key, raw) {
  const spec = SY_KEYS[key], o = syParse(raw), m = new Map();
  if (o == null) return m;
  if (spec.kind === "list") for (const x of Array.isArray(o) ? o : []) m.set(String(x), syJ(x));
  else if (spec.kind === "rec") for (const x of spec.unwrap ? spec.unwrap(o) : Array.isArray(o) ? o : []) { if (x?.id != null) m.set(String(x.id), syJ(x)); }
  else if (spec.kind === "map") for (const [k, v] of Object.entries(o || {})) m.set(k, syJ(v));
  else if (spec.kind === "chars") {
    for (const c of o.chars || []) m.set(`c|${c.id}`, syJ(c));
    for (const h of o.hist || []) m.set(`h|${h.char}|${h.t}`, syJ(h));
    for (const p of o.nw || []) m.set(`n|${p.t}`, syJ(p));
  } else m.set("_", raw);
  return m;
}
// Back to localStorage text. Lists keep their order: this device's records first, then new ones from the other
// (trades logged at the same minute are matched first in, first out in list order).
function syFromMap(key, m) {
  const spec = SY_KEYS[key], all = [...m.values()].map(v => JSON.parse(v));
  if (spec.kind === "val") return m.get("_") ?? null;
  if (!m.size) return null;
  if (spec.kind === "list") return syJ(all);
  if (spec.kind === "map") return syJ(Object.fromEntries([...m].map(([k, v]) => [k, JSON.parse(v)])));
  if (spec.kind === "chars") {
    const part = p => [...m].filter(([k]) => k.startsWith(p)).map(([, v]) => JSON.parse(v)), byT = (a, b) => a.t - b.t;
    return syJ({ v: 1, chars: part("c|"), hist: part("h|").sort(byT), nw: part("n|").sort(byT) });
  }
  return syJ(spec.wrap ? spec.wrap(all) : all);
}
// Three-way merge of one key's records. Returns the merged map.
function syMerge3(base, local, remote) {
  const out = new Map();
  for (const k of new Set([...local.keys(), ...remote.keys(), ...base.keys()])) {
    const b = base.get(k), l = local.get(k), r = remote.get(k);
    const v = l === r ? l : l === b ? r : r === b ? l : l;  // both changed: this device wins
    if (v !== undefined) out.set(k, v);
  }
  return out;
}
const sySame = (a, b) => a.size === b.size && [...a].every(([k, v]) => b.get(k) === v);

// ---------- encryption (AES-GCM, gzip first where the browser can) ----------
const syB64 = u8 => { let s = ""; for (let i = 0; i < u8.length; i += 0x8000) s += String.fromCharCode(...u8.subarray(i, i + 0x8000)); return btoa(s); };
const syUnB64 = s => Uint8Array.from(atob(s), c => c.charCodeAt(0));
async function syPipe(u8, Stream) { return new Uint8Array(await new Response(new Blob([u8]).stream().pipeThrough(new Stream("gzip"))).arrayBuffer()); }
// The key comes from the code itself (PBKDF2), so typing the code is all another device needs.
function syKey(code) {
  return SY.keys[code] ||= crypto.subtle.importKey("raw", new TextEncoder().encode(code), "PBKDF2", false, ["deriveKey"])
    .then(base => crypto.subtle.deriveKey({ name: "PBKDF2", salt: new TextEncoder().encode("wf-ah-sync-v1"), iterations: 100000, hash: "SHA-256" }, base, { name: "AES-GCM", length: 256 }, false, ["encrypt", "decrypt"]));
}
async function syEncrypt(obj, key) {
  let u8 = new TextEncoder().encode(syJ(obj)), z = 0;
  if (typeof CompressionStream === "function") { u8 = await syPipe(u8, CompressionStream); z = 1; }
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv }, key, u8));
  return syJ({ app: "wf-ah-sync", v: 1, z, iv: syB64(iv), data: syB64(ct) });
}
async function syDecrypt(text, key) {
  const o = JSON.parse(text);
  if (o?.app !== "wf-ah-sync") throw new Error("The synced data isn't from this dashboard.");
  let u8;
  try { u8 = new Uint8Array(await crypto.subtle.decrypt({ name: "AES-GCM", iv: syUnB64(o.iv) }, key, syUnB64(o.data))); }
  catch { throw new Error("Couldn't unlock the synced data for this code."); }
  if (o.z) {
    if (typeof DecompressionStream !== "function") throw new Error("This browser is too old to read the synced data.");
    u8 = await syPipe(u8, DecompressionStream);
  }
  return JSON.parse(new TextDecoder().decode(u8));
}

// ---------- storage: the sync server (sync-worker/worker.js) ----------
async function syApi() {
  if (SY.api === undefined) {
    try { const r = await fetch("sync.json", { cache: "no-store" }); SY.api = r.ok ? ((await r.json()).api || "").replace(/\/$/, "") || null : null; }
    catch { SY.api = null; }
  }
  if (!SY.api) throw new Error("Sync isn't switched on for this site yet.");
  return SY.api;
}
async function syCall(path, { method = "GET", body } = {}) {
  let r;
  try { r = await fetch(`${await syApi()}${path}`, { method, cache: "no-store", headers: body ? { "Content-Type": "application/json" } : {}, body: body ? syJ(body) : undefined }); }
  catch (e) { if (/switched on/.test(e.message)) throw e; throw new Error("Couldn't reach the sync server. Sync will try again later."); }
  const o = await r.json().catch(() => ({}));
  if (r.status === 404) throw new Error("No sync data for that code. Check the 6 digits.");
  if (r.status === 429) throw new Error("Too many wrong codes from here. Try again in a few minutes.");
  if (r.status === 409) return { conflict: true, ...o };
  if (!r.ok) throw new Error(`The sync server answered ${r.status}. Sync will try again later.`);
  return o;
}
const SY_STORE = {
  async create() { return (await syCall("/v1/new", { method: "POST" })).code; },
  get: cfg => syCall(`/v1/s/${cfg.code}`),                                                 // { rev, data }
  put: (cfg, rev, data) => syCall(`/v1/s/${cfg.code}`, { method: "PUT", body: { rev, data } }), // { rev } or { conflict }
  forget: cfg => syCall(`/v1/s/${cfg.code}`, { method: "DELETE" }),
};

// ---------- a sync ----------
function syLocal() { const o = {}; for (const k in SY_KEYS) o[k] = localStorage.getItem(k); return o; }
function syBase() { return syParse(localStorage.getItem(SY_BASE)) || {}; }
function syNow() {
  if (!SY.cfg) return Promise.resolve();
  if (SY.busy) { SY.again = true; return SY.busy; }
  clearTimeout(SY.timer); SY.pending = false;
  SY.busy = syRun().then(() => { SY.err = ""; }, e => { SY.err = e.message || String(e); console.warn("sync:", e); })
    .finally(() => { SY.busy = null; syStatus(); if (SY.again) { SY.again = false; syLater(500); } });
  syStatus();
  return SY.busy;
}
async function syRun() {
  for (let attempt = 0; attempt < 5; attempt++) {
    const cfg = SY.cfg, got = await SY_STORE.get(cfg);
    const remote = got.data ? await syDecrypt(got.data, await syKey(cfg.code)) : null;
    const rkeys = remote?.keys || {}, base = syBase(), local = syLocal();
    const merged = {}, changedLocal = [];
    let pushNeeded = !remote;
    for (const k in SY_KEYS) {
      const bm = syToMap(k, base[k]), lm = syToMap(k, local[k]), rm = syToMap(k, rkeys[k]);
      const m = syMerge3(bm, lm, rm);
      merged[k] = sySame(m, lm) ? local[k] : syFromMap(k, m);
      if (!sySame(m, lm)) changedLocal.push(k);
      if (!sySame(m, rm)) pushNeeded = true;
    }
    // Something was written here while we were talking to the server: start over with it.
    const now = syLocal();
    if (Object.keys(SY_KEYS).some(k => now[k] !== local[k])) continue;
    if (pushNeeded) {
      const r = await SY_STORE.put(cfg, got.rev, await syEncrypt({ v: 1, t: Date.now(), dev: SY.dev, keys: merged }, await syKey(cfg.code)));
      if (r.conflict) continue;  // another device saved first: merge with theirs and try again
    }
    syApply(merged, changedLocal);
    localStorage.setItem(SY_BASE, syJ(merged));
    SY.last = Date.now();
    localStorage.setItem("syncLast", String(SY.last));
    return;
  }
  throw new Error("Another device kept saving at the same moment. Sync will try again shortly.");
}
// Write merged data into this browser and refresh what's on screen.
function syApply(merged, keys) {
  if (!keys.length) return;
  SY.applying = true;
  try { for (const k of keys) merged[k] == null ? localStorage.removeItem(k) : localStorage.setItem(k, merged[k]); }
  finally { SY.applying = false; }
  const has = k => keys.includes(k), ready = typeof state === "object" && state.loaded;
  // trades.js and alerts.js already reload on "storage" events from other tabs: reuse that.
  for (const k of ["trades", "chars", "alerts"]) if (has(k)) window.dispatchEvent(new StorageEvent("storage", { key: k, newValue: merged[k] }));
  if (typeof state !== "object") return;
  if (has("watch")) state.watch = new Set(syParse(merged.watch) || []);
  if (has("profs")) state.profs = new Set(syParse(merged.profs) || []);
  if (has("profLevels")) state.levels = syParse(merged.profLevels) || {};
  if (has("portBasis") && typeof TR === "object") TR.basis = merged.portBasis === "low" ? "low" : "mkt";
  if (has("sellIn") && typeof TR === "object") TR.sellIn = merged.sellIn || "auto";
  if (!ready) return;  // app.js renders everything once its data has loaded
  try {
    if (has("houses") && Array.isArray(state.allHouses)) {
      const ids = syParse(merged.houses);
      setHouses(Array.isArray(ids) && ids.length ? ids.filter(id => state.allHouses.some(h => h.id === id)) : state.allHouses.map(h => h.id));
      if (typeof renderHouseFilters === "function") renderHouseFilters();
    } else if (has("watch") || has("portBasis") || has("sellIn") || has("trades")) { renderWatch(); renderPrices(); renderTrades(); }
    if (has("profs") || has("profLevels")) { renderProfChips(); renderCraft(); }
    if (typeof alCheck === "function") alCheck();
  } catch (e) { console.warn("sync: redraw", e); }
}
function syLater(ms = 4000) { if (!SY.cfg) return; clearTimeout(SY.timer); SY.pending = true; SY.timer = setTimeout(syNow, ms); }

// Every localStorage write to a synced key schedules a sync.
{
  const set = Storage.prototype.setItem, rm = Storage.prototype.removeItem;
  Storage.prototype.setItem = function (k, v) { set.call(this, k, v); if (this === localStorage && !SY.applying && Object.hasOwn(SY_KEYS, k)) syLater(); };
  Storage.prototype.removeItem = function (k) { rm.call(this, k); if (this === localStorage && !SY.applying && Object.hasOwn(SY_KEYS, k)) syLater(); };
}

// ---------- sync code ----------
const syShow = code => `${code.slice(0, 3)} ${code.slice(3)}`;
function sySave(cfg) {
  SY.cfg = cfg;
  if (cfg) localStorage.setItem(SY_CFG, syJ(cfg)); else { localStorage.removeItem(SY_CFG); localStorage.removeItem(SY_BASE); localStorage.removeItem("syncLast"); }
}
async function sySetup() {
  const code = await SY_STORE.create();
  localStorage.removeItem(SY_BASE);
  sySave({ code });
  await syNow();
  if (SY.err) throw new Error(SY.err);
}
async function syLinkCode(input) {
  const code = String(input || "").replace(/\D/g, "");
  if (code.length !== 6) throw new Error("Enter the 6-digit code from your other device.");
  const got = await SY_STORE.get({ code });
  if (got.data) await syDecrypt(got.data, await syKey(code));
  localStorage.removeItem(SY_BASE);  // first sync here: everything on both sides is kept
  sySave({ code });
  await syNow();
  if (SY.err) throw new Error(SY.err);
}

// ---------- UI: header button and the Sync dialog ----------
const syEl = id => document.getElementById(id);
function syAgo(t) {
  const s = (Date.now() - t) / 1000;
  return s < 60 ? "just now" : s < 3600 ? `${Math.round(s / 60)} min ago` : s < 86400 ? `${Math.round(s / 3600)} h ago` : new Date(t).toLocaleDateString();
}
function syStatus() {
  const b = syEl("sync-btn"); if (!b) return;
  const last = SY.last || +localStorage.getItem("syncLast") || 0;
  b.dataset.state = !SY.cfg ? "off" : SY.busy ? "busy" : SY.err ? "err" : "ok";
  b.querySelector(".sy-label").textContent = !SY.cfg ? "Sync" : SY.busy ? "Syncing…" : SY.err ? "Sync error" : "Synced";
  b.title = !SY.cfg ? "Sync your watchlist, trades and alerts with your other devices" : SY.err ? SY.err : `Synced with your other devices${last ? `, ${syAgo(last)}` : ""}. Click for options.`;
  if (syEl("sync-dlg")?.open && syEl("sy-now")) syRender();  // the linked view; never wipe a half-typed form
}
function syRender() {
  const body = syEl("sync-body"), cfg = SY.cfg, last = SY.last || +localStorage.getItem("syncLast") || 0;
  const what = `<p class="note">Syncs your watchlist, trades, characters and net worth, price alerts, chosen houses, professions and the Portfolio settings (value at, sell in). Panel layout, filters and chart settings stay per device.</p>`;
  if (!cfg) {
    body.innerHTML = `
      <p>Keep your watchlist and portfolio the same on your phone and computer: turn on sync here to get a 6-digit code, then type that code into Sync on your other devices. No account needed.</p>
      ${what}
      <h3>Have a code from another device?</h3>
      <div class="sy-row"><input id="sy-code" inputmode="numeric" autocomplete="off" maxlength="7" placeholder="123 456" aria-label="6-digit sync code"><button type="button" class="fk" id="sy-link">Link this device</button></div>
      <h3>First device</h3>
      <div class="sy-row"><button type="button" class="fk" id="sy-setup">Turn on sync</button></div>
      <p class="note tf-err" id="sy-msg" role="status">${esc0(SY.err)}</p>
      <p class="note">Your data is encrypted with the code before it leaves this browser. Anyone with the code can see and change it, so share it only with your own devices.</p>`;
    return;
  }
  body.innerHTML = `
    <div class="sy-row"><b class="sy-state" data-state="${SY.busy ? "busy" : SY.err ? "err" : "ok"}">${SY.busy ? "Syncing…" : SY.err ? "Sync error" : `Synced${last ? ` ${syAgo(last)}` : ""}`}</b>
      <span class="spacer"></span><button type="button" class="fk" id="sy-now">Sync now</button></div>
    <p class="note tf-err" id="sy-msg" role="status">${esc0(SY.err)}</p>
    <h3>Your sync code</h3>
    <div class="sy-row"><span class="sy-code" id="sy-code-out">${syShow(cfg.code)}</span><button type="button" class="fk" id="sy-copy">Copy</button></div>
    <p class="note">On your phone or another browser, open this dashboard, click Sync and enter this code. Keep it to yourself: anyone with it can see and change your synced data.</p>
    ${what}
    <h3>Stop syncing</h3>
    <p class="note">Unlinking keeps everything in this browser and on your other devices; this device just stops syncing. Delete removes the synced copy from the server too (your devices keep their own data), and the code stops working.</p>
    <div class="sy-row"><button type="button" class="fk" id="sy-unlink">Unlink this device</button><button type="button" class="fk" id="sy-forget">Delete synced copy</button></div>`;
}
const esc0 = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
function syOpen() { syRender(); syEl("sync-dlg").showModal(); }
async function syCopy(text, btn) {
  try { await navigator.clipboard.writeText(text); } catch { return; }
  const was = btn.textContent; btn.textContent = "Copied"; setTimeout(() => btn.textContent = was, 1500);
}
{
  syEl("sync-btn")?.addEventListener("click", syOpen);
  syEl("tr-sync")?.addEventListener("click", syOpen);
  const dlg = syEl("sync-dlg");
  dlg.addEventListener("click", async e => {
    if (e.target === dlg) return dlg.close();
    const b = e.target.closest("button"); if (!b) return;
    const msg = t => { const m = syEl("sy-msg"); if (m) m.textContent = t; };
    if (b.id === "sy-now") syNow();
    else if (b.id === "sy-copy") syCopy(SY.cfg.code, b);
    else if (b.id === "sy-unlink" || b.id === "sy-forget") {
      if (b.dataset.armed !== "1") { b.dataset.armed = "1"; b.textContent = b.id === "sy-unlink" ? "Click again to unlink" : "Click again to delete"; return; }
      if (b.id === "sy-forget") { try { await SY_STORE.forget(SY.cfg); } catch (err) { b.dataset.armed = ""; b.textContent = "Delete synced copy"; return msg(err.message); } }
      sySave(null); SY.err = ""; syStatus(); syRender();
    } else if (b.id === "sy-setup" || b.id === "sy-link") {
      b.disabled = true; msg(b.id === "sy-setup" ? "Getting your code…" : "Linking…");
      try { b.id === "sy-setup" ? await sySetup() : await syLinkCode(syEl("sy-code").value); syRender(); }
      catch (err) { sySave(null); SY.err = ""; msg(err.message || String(err)); b.disabled = false; syStatus(); }
    }
  });
  dlg.addEventListener("input", e => { if (e.target.id === "sy-code") { const m = syEl("sy-msg"); if (m) m.textContent = ""; } });
  dlg.addEventListener("keydown", e => { if (e.key === "Enter" && e.target.id === "sy-code") syEl("sy-link").click(); });
  syStatus();
  // No sync server deployed for this site (no sync.json): hide the buttons.
  syApi().catch(() => { for (const id of ["sync-btn", "tr-sync"]) { const el = syEl(id); if (el) el.hidden = true; } });
  document.addEventListener("visibilitychange", () => {
    if (!SY.cfg) return;
    if (document.visibilityState === "visible" && Date.now() - (SY.last || 0) > 30e3) syNow();
    if (document.visibilityState === "hidden" && SY.pending) syNow();  // leaving with a change not yet sent
  });
  setInterval(() => { if (SY.cfg && document.visibilityState === "visible") syNow(); }, 5 * 60e3);
  if (SY.cfg) setTimeout(syNow, 300);
}
