"use strict";
// ---------- Sync between devices ----------
// Your watchlist, trades, characters and net worth, price alerts and a few settings live in this browser's
// localStorage. Sync keeps a copy in a secret GitHub Gist that only you can write to, so a phone and a desktop
// see the same data. Nothing goes to this repo or the public site.
//
// Privacy: the copy is encrypted here before upload (AES-GCM, a random 256-bit key made on the first device),
// so the gist only ever holds unreadable text. The key, the gist id and your GitHub token travel together as
// the "sync code" (or the QR link, whose #fragment never leaves the browser) and are kept in this browser's
// localStorage under "syncCfg". The token needs only the gist scope.
//
// Merging: each device remembers what the data looked like at its last sync ("syncBase"). A sync is a
// three-way merge per record (a trade, a character, a watchlist item...): whatever changed on only one side
// wins, so trades logged on two devices both survive and a delete on one device carries over. If the same
// record was changed differently on both sides, this device's version wins.
//
// When: on opening the page, on coming back to the tab, a few seconds after a synced key changes, and every
// few minutes while the tab is open. Loaded first, so it sees every localStorage write the other files make.

const SY_CFG = "syncCfg", SY_BASE = "syncBase", SY_FILE = "wf-ah-sync.json";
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
};
const SY = { cfg: null, busy: null, again: false, timer: 0, pending: false, last: 0, err: "", applying: false, dev: "" };
try { SY.cfg = JSON.parse(localStorage.getItem(SY_CFG) || "null"); } catch { SY.cfg = null; }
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
const syB64u = s => btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const syUnB64u = s => atob(s.replace(/-/g, "+").replace(/_/g, "/"));
async function syPipe(u8, Stream) { return new Uint8Array(await new Response(new Blob([u8]).stream().pipeThrough(new Stream("gzip"))).arrayBuffer()); }
const syKey = k => crypto.subtle.importKey("raw", syUnB64(k), "AES-GCM", false, ["encrypt", "decrypt"]);
async function syEncrypt(obj, k) {
  let u8 = new TextEncoder().encode(syJ(obj)), z = 0;
  if (typeof CompressionStream === "function") { u8 = await syPipe(u8, CompressionStream); z = 1; }
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv }, await syKey(k), u8));
  return syJ({ app: "wf-ah-sync", v: 1, z, iv: syB64(iv), data: syB64(ct) });
}
async function syDecrypt(text, k) {
  const o = JSON.parse(text);
  if (o?.app !== "wf-ah-sync") throw new Error("The gist doesn't hold dashboard sync data.");
  let u8;
  try { u8 = new Uint8Array(await crypto.subtle.decrypt({ name: "AES-GCM", iv: syUnB64(o.iv) }, await syKey(k), syUnB64(o.data))); }
  catch { throw new Error("Couldn't unlock the synced data: the sync code's key doesn't match. Paste the code again from a linked device."); }
  if (o.z) {
    if (typeof DecompressionStream !== "function") throw new Error("This browser is too old to read the synced data.");
    u8 = await syPipe(u8, DecompressionStream);
  }
  return JSON.parse(new TextDecoder().decode(u8));
}

// ---------- storage: a secret GitHub Gist ----------
async function syGH(path, { method = "GET", body, token } = {}) {
  const r = await fetch(`https://api.github.com${path}`, {
    method, cache: "no-store",
    headers: { Accept: "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", ...(token ? { Authorization: `Bearer ${token}` } : {}), ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body ? syJ(body) : undefined,
  });
  if (r.status === 401) throw new Error("GitHub turned the token down. It may have expired or been deleted: set sync up again with a new token.");
  if (r.status === 403 || r.status === 429) throw new Error(r.headers.get("x-ratelimit-remaining") === "0" ? "GitHub's rate limit is used up for now. Sync will try again later." : "GitHub refused: the token needs the gist scope.");
  if (r.status === 404) throw new Error("The sync gist wasn't found. It may have been deleted, or the token can't see it.");
  if (!r.ok) throw new Error(`GitHub answered ${r.status}. Sync will try again later.`);
  return r.json();
}
const SY_STORE = {
  async create(token, text) { return (await syGH("/gists", { method: "POST", token, body: { public: false, description: "WF·AH dashboard sync (encrypted)", files: { [SY_FILE]: { content: text } } } })).id; },
  async get(cfg) {
    const f = (await syGH(`/gists/${cfg.g}`, { token: cfg.t })).files?.[SY_FILE];
    if (!f) return null;
    if (!f.truncated) return f.content;
    const r = await fetch(f.raw_url, { cache: "no-store" });
    if (!r.ok) throw new Error(`GitHub answered ${r.status} for the synced file.`);
    return r.text();
  },
  async put(cfg, text) { await syGH(`/gists/${cfg.g}`, { method: "PATCH", token: cfg.t, body: { files: { [SY_FILE]: { content: text } } } }); },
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
  for (let attempt = 0; attempt < 4; attempt++) {
    const cfg = SY.cfg, text = await SY_STORE.get(cfg);
    const remote = text ? await syDecrypt(text, cfg.k) : null;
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
    // Something was written here while we were talking to GitHub: start over with it.
    const now = syLocal();
    if (Object.keys(SY_KEYS).some(k => now[k] !== local[k])) continue;
    let nonce = "";
    if (pushNeeded) {
      nonce = Math.random().toString(36).slice(2);
      await SY_STORE.put(cfg, await syEncrypt({ v: 1, t: Date.now(), dev: SY.dev, nonce, keys: merged }, cfg.k));
      // GitHub has no compare-and-swap for gists: read back, and merge again if another device wrote in between.
      const check = await SY_STORE.get(cfg).then(t => syDecrypt(t, cfg.k)).catch(() => null);
      if (check?.nonce !== nonce) { if (attempt < 3) continue; }
    }
    syApply(merged, changedLocal);
    localStorage.setItem(SY_BASE, syJ(merged));
    SY.last = Date.now();
    localStorage.setItem("syncLast", String(SY.last));
    return;
  }
  throw new Error("Another device kept writing at the same moment. Sync will try again shortly.");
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
  if (!ready) return;  // app.js renders everything once its data has loaded
  try {
    if (has("houses") && Array.isArray(state.allHouses)) {
      const ids = syParse(merged.houses);
      setHouses(Array.isArray(ids) && ids.length ? ids.filter(id => state.allHouses.some(h => h.id === id)) : state.allHouses.map(h => h.id));
      if (typeof renderHouseFilters === "function") renderHouseFilters();
    } else if (has("watch") || has("portBasis") || has("trades")) { renderWatch(); renderPrices(); renderTrades(); }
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
const syCode = cfg => `wfs1-${syB64u(syJ({ g: cfg.g, t: cfg.t, k: cfg.k }))}`;
function syReadCode(s) {
  s = String(s || "").trim();
  const m = s.match(/wfs1-[A-Za-z0-9_-]+/);
  if (!m) return null;
  try { const o = JSON.parse(syUnB64u(m[0].slice(5))); return o.g && o.t && o.k ? { g: o.g, t: o.t, k: o.k } : null; } catch { return null; }
}
const syLink = cfg => `${location.origin}${location.pathname}#sync=${syCode(cfg)}`;
function sySave(cfg) {
  SY.cfg = cfg;
  if (cfg) localStorage.setItem(SY_CFG, syJ(cfg)); else { localStorage.removeItem(SY_CFG); localStorage.removeItem(SY_BASE); localStorage.removeItem("syncLast"); }
}
async function sySetup(token) {
  token = token.trim();
  if (!token) throw new Error("Paste the token first.");
  const k = syB64(crypto.getRandomValues(new Uint8Array(32)));
  const g = await SY_STORE.create(token, await syEncrypt({ v: 1, t: Date.now(), dev: SY.dev, nonce: "", keys: {} }, k));
  localStorage.removeItem(SY_BASE);
  sySave({ g, t: token, k });
  await syNow();
  if (SY.err) throw new Error(SY.err);
}
async function syLinkCode(code) {
  const cfg = syReadCode(code);
  if (!cfg) throw new Error("That isn't a sync code. It starts with wfs1-.");
  const text = await SY_STORE.get(cfg);
  if (text) await syDecrypt(text, cfg.k);  // check the key before keeping anything
  localStorage.removeItem(SY_BASE);        // first sync here: everything on both sides is kept
  sySave(cfg);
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
const SY_TOKEN_URL = "https://github.com/settings/tokens/new?scopes=gist&description=WF%C2%B7AH%20dashboard%20sync";
function syRender(linkForm = false) {
  const body = syEl("sync-body"), cfg = linkForm ? null : SY.cfg, last = SY.last || +localStorage.getItem("syncLast") || 0;
  const what = `<p class="note">Syncs your watchlist, trades, characters and net worth, price alerts, chosen houses, professions and the Portfolio value setting. Panel layout, filters and chart settings stay per device.</p>`;
  if (!cfg) {
    body.innerHTML = `
      <p>Keep this dashboard's watchlist and portfolio the same on your phone and computer. Your data is encrypted in this browser and kept in a secret gist on your own GitHub account. Nobody else using the dashboard can see it.</p>
      ${what}
      <h3>Already set up on another device?</h3>
      <p class="note">On that device open Sync, then copy the sync code or scan the QR code.</p>
      <div class="sy-row"><input id="sy-code" placeholder="Paste the sync code (wfs1-…)" autocomplete="off" spellcheck="false"><button type="button" class="fk" id="sy-link">Link this device</button></div>
      <h3>First device: set up sync</h3>
      <ol class="note sy-steps">
        <li><a href="${SY_TOKEN_URL}" target="_blank" rel="noopener">Create a GitHub token</a> (sign in or create a free account). The link ticks only the <b>gist</b> scope, which is all it needs. Pick <b>No expiration</b>, or you'll need a new one when it runs out. Click <b>Generate token</b> and copy it.</li>
        <li>Paste it here. It's kept in this browser only and goes nowhere except GitHub.</li>
      </ol>
      <div class="sy-row"><input id="sy-token" type="password" placeholder="ghp_…" autocomplete="off" spellcheck="false"><button type="button" class="fk" id="sy-setup">Set up sync</button></div>
      <p class="note tf-err" id="sy-msg" role="status">${esc0(SY.err)}</p>`;
    return;
  }
  body.innerHTML = `
    <div class="sy-row"><b class="sy-state" data-state="${SY.busy ? "busy" : SY.err ? "err" : "ok"}">${SY.busy ? "Syncing…" : SY.err ? "Sync error" : `Synced${last ? ` ${syAgo(last)}` : ""}`}</b>
      <span class="spacer"></span><button type="button" class="fk" id="sy-now">Sync now</button></div>
    <p class="note tf-err" id="sy-msg" role="status">${esc0(SY.err)}</p>
    ${what}
    <h3>Add another device</h3>
    <p class="note">Scan this with your phone's camera, or copy the sync code and paste it into Sync on the other device. Treat it like a password: it unlocks your synced data.</p>
    <div class="sy-link-box"><div class="sy-qr" id="sy-qr" aria-label="QR code with this device's sync link"></div>
      <div class="sy-code-col"><textarea id="sy-code-out" readonly rows="4" spellcheck="false">${esc0(syCode(cfg))}</textarea>
        <div class="sy-row"><button type="button" class="fk" id="sy-copy">Copy sync code</button><button type="button" class="fk" id="sy-copy-link">Copy link</button></div></div></div>
    <h3>Stop syncing</h3>
    <p class="note">Unlinking keeps everything in this browser and on your other devices; this device just stops syncing. To delete the synced copy for good, delete the gist “WF·AH dashboard sync” on <a href="https://gist.github.com/" target="_blank" rel="noopener">gist.github.com</a> and the token on <a href="https://github.com/settings/tokens" target="_blank" rel="noopener">GitHub</a>.</p>
    <div class="sy-row"><button type="button" class="fk" id="sy-unlink">Unlink this device</button></div>`;
  syQR(syLink(cfg));
}
const esc0 = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
function syQR(text) {
  const draw = () => {
    const el = syEl("sy-qr"); if (!el) return;
    const q = qrcode(0, "L"); q.addData(text); q.make();
    el.innerHTML = q.createSvgTag({ cellSize: 4, margin: 3, scalable: true });
  };
  if (typeof qrcode === "function") return draw();
  const s = document.createElement("script"); s.src = "vendor/qrcode.js"; s.onload = draw; document.head.append(s);
}
function syOpen() { syRender(); syEl("sync-dlg").showModal(); }
async function syCopy(text, btn) {
  try { await navigator.clipboard.writeText(text); } catch { const t = syEl("sy-code-out"); t.select(); document.execCommand("copy"); }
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
    else if (b.id === "sy-copy") syCopy(syCode(SY.cfg), b);
    else if (b.id === "sy-copy-link") syCopy(syLink(SY.cfg), b);
    else if (b.id === "sy-unlink") {
      if (b.dataset.armed !== "1") { b.dataset.armed = "1"; b.textContent = "Click again to unlink"; return; }
      sySave(null); SY.err = ""; syStatus(); syRender();
    } else if (b.id === "sy-setup" || b.id === "sy-link") {
      b.disabled = true; msg(b.id === "sy-setup" ? "Creating your sync gist…" : "Linking…");
      try { b.id === "sy-setup" ? await sySetup(syEl("sy-token").value) : await syLinkCode(syEl("sy-code").value); syRender(); }
      catch (err) { sySave(null); SY.err = ""; msg(err.message || String(err)); b.disabled = false; syStatus(); }
    }
  });
  // A sync link (#sync=wfs1-…) opened this page: offer to link this device, then drop it from the address bar.
  const m = location.hash.match(/[#&]sync=(wfs1-[A-Za-z0-9_-]+)/);
  if (m) {
    history.replaceState(null, "", location.pathname + location.search);
    if (!SY.cfg || syCode(SY.cfg) !== m[1]) {
      syRender(true); dlg.showModal();
      syEl("sy-code").value = m[1];
      syEl("sy-msg").textContent = SY.cfg ? "This device already syncs with a different code. Link this device to switch to the one in the link." : "Sync link opened. Click Link this device to sync with it.";
    }
  }
  syStatus();
  document.addEventListener("visibilitychange", () => {
    if (!SY.cfg) return;
    if (document.visibilityState === "visible" && Date.now() - (SY.last || 0) > 30e3) syNow();
    if (document.visibilityState === "hidden" && SY.pending) syNow();  // leaving with a change not yet sent
  });
  setInterval(() => { if (SY.cfg && document.visibilityState === "visible") syNow(); }, 5 * 60e3);
  if (SY.cfg) setTimeout(syNow, 300);
}
