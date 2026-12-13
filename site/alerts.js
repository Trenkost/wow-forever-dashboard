"use strict";
// ---------- Price alerts (Watchlist and Portfolio) ----------
// Rules per item, saved in this browser (localStorage "alerts"): lowest buyout or market value at or
// below / at or above a price, a 24h change of at least some %, or for items you hold, the position's
// gain or loss in % (take profit, stop loss). Rules are checked every time prices load: on opening the
// page and on each live update (app.js `live`), which keeps polling in a background tab while any rule is
// on. A rule fires once when its condition becomes true, then waits until the condition is false again
// before it can fire again, so the same alert doesn't repeat every update. Firing marks the row and the
// panel header, and (if turned on) shows a browser notification and plays a short sound.
// A static site has no server: nothing is checked while no dashboard tab is open.
// Loaded after trades.js and before app.js; app.js helpers are only used inside functions.

const AL_KEY = "alerts", AL_PREF_KEY = "alertPrefs";
const AL = { list: [], prefs: { notify: false, sound: true }, item: null, audio: null, msg: "" };
const AL_KINDS = {
  low: { name: "Lowest buyout", pct: false },
  mkt: { name: "Market value", pct: false },
  chg: { name: "24h change", pct: true },
  pl: { name: "Position P/L", pct: true },
};
function alLoad() {
  try { const r = JSON.parse(localStorage.getItem(AL_KEY) || "[]"); AL.list = Array.isArray(r) ? r : []; } catch { AL.list = []; }
  try { Object.assign(AL.prefs, JSON.parse(localStorage.getItem(AL_PREF_KEY) || "{}")); } catch {}
}
function alSave() {
  localStorage.setItem(AL_KEY, JSON.stringify(AL.list)); localStorage.setItem(AL_PREF_KEY, JSON.stringify(AL.prefs));
  if (typeof refreshBuyCheck === "function") refreshBuyCheck();  // the item window lists this item's alerts
}
alLoad();
// Other tabs of the dashboard share the rules: pick up their changes.
window.addEventListener("storage", e => { if (e.key === AL_KEY || e.key === AL_PREF_KEY) { alLoad(); alMarks(); if (alDlg().open) renderAlertDlg(); } });

const alSame = (a, b) => String(a) === String(b);
const alOf = id => AL.list.filter(a => alSame(a.item, id));
const alActive = () => AL.list.some(a => !a.off);
const alDlg = () => document.getElementById("alert-dlg");
const alFmt = (kind, v) => v == null ? "–" : AL_KINDS[kind].pct ? `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v).toFixed(1)}%` : moneyText(v);
const alOpText = op => op === "le" ? "at or below" : "at or above";
function alHouseText(a) {
  if (a.kind === "pl") return `at ${TR_BASIS_NAME[TR.basis]}, after cut, sold in: ${trSellName()}`;
  if (!a.house) return "any house shown";
  return trHouseName(a.house);
}
function alRuleText(a) {
  return `${AL_KINDS[a.kind].name} (${alHouseText(a)}) ${alOpText(a.op)} ${alFmt(a.kind, a.v)}`;
}

// The value a rule looks at now, per house it covers: [{ h, v }], only houses where it's known.
function alReadings(a, ledger) {
  if (a.kind === "pl") {
    const held = ledger.held.find(x => alSame(x.item, a.item));
    const val = held && trValue(held);
    const e = trEach(val);  // same basis as the Portfolio toggle
    return e ? [{ h: e.h, v: (e.value / e.cost - 1) * 100 }] : [];
  }
  const r = trRow(a.item);
  if (!r) return [];
  const hs = a.house ? state.allHouses.filter(h => alSame(h.id, a.house)) : state.houses;
  return hs.map(h => {
    const p = r.per[h.idx];
    return { h, v: !p ? null : a.kind === "low" ? p[0] : a.kind === "mkt" ? p[1] : r.chg[h.idx] };
  }).filter(x => x.v != null);
}
// The house reading that meets the rule (the most extreme one), or null.
function alHit(a, rd) {
  const ok = rd.filter(x => a.op === "le" ? x.v <= a.v : x.v >= a.v);
  if (!ok.length) return null;
  return ok.sort((x, y) => a.op === "le" ? x.v - y.v : y.v - x.v)[0];
}
// Evaluate one rule. Returns true when it fires now.
function alEval(a, ledger) {
  const rd = alReadings(a, ledger);
  a.now = rd.length ? (a.op === "le" ? Math.min(...rd.map(x => x.v)) : Math.max(...rd.map(x => x.v))) : null;
  if (a.off || !rd.length) return false;  // not listed now: keep the rule as it was
  const hit = alHit(a, rd);
  if (!hit) { a.armed = true; return false; }
  if (a.armed === false) return false;
  a.armed = false; a.ring = true; a.firedAt = Date.now(); a.hit = { house: hit.h.name, v: hit.v };
  return true;
}

// Run every rule against the prices just loaded (app.js calls this on load and on each live update).
function alCheck() {
  if (!state.rowsAll?.length || !AL.list.length) { alMarks(); return; }
  const ledger = trLedger(), fired = AL.list.filter(a => alEval(a, ledger));
  alSave(); alMarks();
  if (alDlg()?.open) renderAlertDlg();
  if (fired.length) alFire(fired);
}

// ---------- firing ----------
function alHitText(a) {
  const n = trRow(a.item)?.name || a.name || `Item ${a.item}`;
  const where = a.kind === "pl" ? "your position" : `${a.hit?.house || ""} ${AL_KINDS[a.kind].name.toLowerCase()}`;
  return { title: `${n}: ${a.kind === "pl" ? `P/L ${alFmt("pl", a.hit?.v)}` : `${alFmt(a.kind, a.hit?.v)}`}`,
    body: `${where.trim()} is ${alFmt(a.kind, a.hit?.v)}, ${alOpText(a.op)} your ${alFmt(a.kind, a.v)}.` };
}
function alFire(fired) {
  if (AL.prefs.sound) alBeep();
  if (!AL.prefs.notify || !("Notification" in window) || Notification.permission !== "granted") return;
  // One notification per item (tag replaces an older one for the same item), at most 4, then a summary.
  const byItem = new Map();
  for (const a of fired) { const k = String(a.item); if (!byItem.has(k)) byItem.set(k, []); byItem.get(k).push(a); }
  const items = [...byItem.values()];
  items.slice(0, items.length > 4 ? 3 : 4).forEach(as => {
    const t = alHitText(as[0]);
    alNotify(t.title, as.map(a => alHitText(a).body).join("\n"), `wfah-alert-${as[0].item}`, as[0].item);
  });
  if (items.length > 4) alNotify(`${items.length - 3} more price alerts`, "Open the dashboard to see them.", "wfah-alert-more", null);
}
function alNotify(title, body, tag, item) {
  try {
    const icon = trRow(item)?.icon || undefined;
    const n = new Notification(title, { body, tag, icon, renotify: true });
    n.onclick = () => { window.focus(); n.close(); if (item != null) openAlerts(item); };
  } catch {}
}
// A short two-note chime from Web Audio (no sound file). Browsers only allow audio after a click on the
// page, so the context is created or resumed on the first click (see the wiring below).
function alAudio() {
  if (!AL.audio) { try { AL.audio = new (window.AudioContext || window.webkitAudioContext)(); } catch { return null; } }
  if (AL.audio.state === "suspended") AL.audio.resume().catch(() => {});
  return AL.audio;
}
function alBeep() {
  const ctx = alAudio();
  if (!ctx) return;
  const t0 = ctx.currentTime + 0.02;
  [[880, 0], [1320, 0.16]].forEach(([f, dt]) => {
    const o = ctx.createOscillator(), g = ctx.createGain();
    o.type = "sine"; o.frequency.value = f;
    g.gain.setValueAtTime(0.0001, t0 + dt);
    g.gain.exponentialRampToValueAtTime(0.25, t0 + dt + 0.02);
    g.gain.exponentialRampToValueAtTime(0.0001, t0 + dt + 0.3);
    o.connect(g).connect(ctx.destination); o.start(t0 + dt); o.stop(t0 + dt + 0.32);
  });
}

// ---------- marks in the panels ----------
const AL_BELL = `<svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true"><path d="M8 1.5a1 1 0 0 1 1 1v.6a4.5 4.5 0 0 1 3.5 4.4v2.8l1.3 1.6v.6H2.2v-.6l1.3-1.6V7.5A4.5 4.5 0 0 1 7 3.1v-.6a1 1 0 0 1 1-1zM6.3 13.5h3.4a1.7 1.7 0 0 1-3.4 0z"/></svg>`;
// The bell on a Watchlist or Portfolio row: dim with no rules, amber with rules, pulsing when one fired.
function alBell(id, name) {
  const as = alOf(id), on = as.filter(a => !a.off).length, ring = as.some(a => a.ring);
  const tip = ring ? "A price alert fired: click to see it" : as.length ? `${as.length} price alert${as.length === 1 ? "" : "s"}${on < as.length ? ` (${as.length - on} paused)` : ""}:\n${as.map(alRuleText).join("\n")}` : "Set a price alert";
  return `<button type="button" class="al-bell${as.length ? " on" : ""}${ring ? " ring" : ""}" data-alerts="${esc(String(id))}" aria-label="${esc(`Price alerts for ${name || "this item"}${ring ? ", one fired" : ""}`)}" title="${esc(tip)}">${AL_BELL}${on > 1 ? `<span class="al-n">${on}</span>` : ""}</button>`;
}
const alRingCls = id => alOf(id).some(a => a.ring) ? " al-ring" : "";
// Header badges (visible when a panel is folded) and the tab title, so a background tab shows it too.
function alMarks() {
  const ringing = AL.list.filter(a => a.ring);
  const held = typeof trLedger === "function" && TR.list.length ? trLedger().held : [];
  const inWatch = new Set(ringing.filter(a => state.watch?.has(typeof toId === "function" ? toId(a.item) : a.item)).map(a => String(a.item)));
  const inPort = new Set(ringing.filter(a => held.some(h => alSame(h.item, a.item))).map(a => String(a.item)));
  for (const [id, set] of [["watch-al", inWatch], ["port-al", inPort]]) {
    const el = document.getElementById(id);
    if (!el) continue;
    el.hidden = !set.size;
    el.innerHTML = set.size ? `${AL_BELL}${set.size}` : "";
    el.title = set.size ? `${set.size} item${set.size === 1 ? "" : "s"} with a price alert that fired` : "";
  }
  const n = new Set(ringing.map(a => String(a.item))).size;
  const base = document.title.replace(/^\(\d+\) /, "");
  document.title = n ? `(${n}) ${base}` : base;
  // Rows already drawn: refresh their bells without redrawing the tables.
  document.querySelectorAll("#watch-table [data-alerts], #port-table [data-alerts]").forEach(b => {
    const id = b.dataset.alerts, tr = b.closest("tr");
    b.outerHTML = alBell(id, trRow(id)?.name);
    tr?.classList.toggle("al-ring", alOf(id).some(a => a.ring));
  });
}

// ---------- the alerts window ----------
// From the Portfolio the form starts on Position P/L (take profit, stop loss) when you hold the item.
function openAlerts(id, kind) {
  AL.item = typeof toId === "function" ? toId(id) : id;
  AL.msg = ""; AL.form = kind ? { kind, house: "", op: "ge" } : null;
  const ledger = trLedger();
  for (const a of alOf(AL.item)) { alEval(a, ledger); a.ring = false; }  // seen: stop the ringing
  alSave(); alMarks();
  renderAlertDlg();
  const dlg = alDlg();
  if (!dlg.open) dlg.showModal();
}
function alHeld(id) { return trLedger().held.find(x => alSame(x.item, id)); }
function renderAlertDlg() {
  const id = AL.item, r = trRow(id), held = alHeld(id), body = document.getElementById("alert-body");
  const name = r?.name || alOf(id)[0]?.name || `Item ${id}`;
  document.getElementById("alert-title").textContent = `Price alerts · ${name}`;
  const now = state.allHouses.filter(h => r?.per[h.idx]).map(h => {
    const p = r.per[h.idx];
    return `<span class="al-now">${swatch(h)}${esc(h.name)} <span class="dim">low</span> ${money(p[0])} <span class="dim">mkt</span> ${money(p[1])} ${chgText(r.chg[h.idx])}</span>`;
  }).join("") || `<span class="dim">Not listed in any house now.</span>`;
  let pos = "";
  if (held) {
    const e = trEach(trValue(held)), avg = held.cost / held.qty;
    pos = `<div class="al-pos">You hold ${held.qty.toLocaleString()} at ${money(Math.round(avg))} avg${e ? ` · worth ${money(Math.round(e.each))} each at ${TR_BASIS_NAME[TR.basis]} in ${esc(e.houses.map(x => x.name).join(" and "))} after cut · P/L ${trPct(e.value / e.cost - 1)}` : ""}</div>`;
  }
  const rules = alOf(id).map(a => {
    const st = a.off ? `<span class="dim">Paused</span>` : a.armed === false
      ? `<span class="amber">Fired ${esc(trWhen(a.firedAt))}${a.hit ? ` · ${esc(a.kind === "pl" ? "" : a.hit.house + " ")}${esc(alFmt(a.kind, a.hit.v))}` : ""}</span><span class="dim"> · fires again after it goes back</span>`
      : `<span class="good">Watching</span>`;
    return `<li class="${a.off ? "off" : ""}"><div><b>${esc(alRuleText(a))}</b><div class="al-st">${st}<span class="dim"> · now ${esc(alFmt(a.kind, a.now))}</span></div></div>
      <span class="al-act"><button type="button" class="fk tr-mini" data-al-pause="${esc(a.id)}">${a.off ? "Resume" : "Pause"}</button><button type="button" class="fk tr-mini" data-al-del="${esc(a.id)}" aria-label="Delete this alert" title="Delete">×</button></span></li>`;
  }).join("");
  const others = AL.list.filter(a => !alSame(a.item, id));
  const otherItems = [...new Map(others.map(a => [String(a.item), a])).values()];
  const perm = !("Notification" in window) ? "unsupported" : Notification.permission;
  const notifyLine = perm === "unsupported" ? `<span class="dim">This browser can't show notifications.</span>`
    : perm === "denied" ? `<span class="loss">Blocked for this site.</span> <span class="dim">In Firefox: click the icon at the left of the address bar, then clear or allow “Send notifications”, and reload.</span>`
    : perm === "granted" ? `<label class="check"><input type="checkbox" id="al-notify"${AL.prefs.notify ? " checked" : ""}> Browser notifications</label>`
    : `<button type="button" class="fk" id="al-perm">Turn on browser notifications</button>`;
  const isHeld = !!held;
  body.innerHTML = `
    <div class="al-head">${r ? itemCell(r) : esc(name)}<div class="al-nows">${now}</div>${pos}</div>
    <h3>Alerts on this item</h3>
    ${rules ? `<ul class="al-rules">${rules}</ul>` : `<p class="note">None yet. Add one below.</p>`}
    <form class="al-form" id="al-form" autocomplete="off">
      <label>When <select id="al-kind">${Object.entries(AL_KINDS).filter(([k]) => k !== "pl" || isHeld).map(([k, d]) => `<option value="${k}">${d.name}${k === "pl" ? " (you hold it)" : ""}</option>`).join("")}</select></label>
      <label id="al-house-l">In <select id="al-house"><option value="">Any house shown</option>${state.allHouses.map(h => `<option value="${h.id}">${esc(h.name)}</option>`).join("")}</select></label>
      <label>Is <select id="al-op"><option value="le">at or below</option><option value="ge">at or above</option></select></label>
      <label>Value <input id="al-v" placeholder="1g 50s"></label>
      <button type="submit" class="fk"><b>↵</b>Add alert</button>
      <div class="al-presets" id="al-presets"></div>
      <p class="note tf-err" id="al-err" role="status">${esc(AL.msg)}</p>
    </form>
    <div class="al-prefs">${notifyLine}
      <label class="check"><input type="checkbox" id="al-sound"${AL.prefs.sound ? " checked" : ""}> Sound</label>
      <button type="button" class="fk tr-mini" id="al-test">Test</button></div>
    ${otherItems.length ? `<details class="al-others"><summary>Alerts on other items (${otherItems.length})</summary><ul>${otherItems.map(a => {
      const n = alOf(a.item).length, rr = trRow(a.item);
      return `<li><button type="button" class="linkish" data-al-open="${esc(String(a.item))}">${esc(rr?.name || a.name || `Item ${a.item}`)}</button> <span class="dim">${n} rule${n === 1 ? "" : "s"}${alOf(a.item).some(x => x.ring) ? " · fired" : ""}</span></li>`;
    }).join("")}</ul></details>` : ""}
    <p class="note">Checked each time new prices load (about hourly, the page looks every 2 minutes), and only while a dashboard tab is open in this browser. A background tab keeps checking; a closed one can't. Each alert fires once when it becomes true, then again only after it has gone back. Saved in this browser.</p>`;
  // Keep what was picked in the form across redraws (adding a rule redraws the window).
  const f = AL.form;
  if (f) {
    const k = document.getElementById("al-kind");
    if ([...k.options].some(o => o.value === f.kind)) k.value = f.kind;
    document.getElementById("al-house").value = f.house; document.getElementById("al-op").value = f.op;
  }
  alFormKind();
}
// Fit the form to the kind picked: house picker, value placeholder and one-click presets from today's numbers.
function alFormKind() {
  const kind = document.getElementById("al-kind").value, r = trRow(AL.item);
  document.getElementById("al-house-l").hidden = kind === "pl";
  const v = document.getElementById("al-v");
  v.placeholder = AL_KINDS[kind].pct ? (kind === "pl" ? "20 or −15 (%)" : "10 or −10 (%)") : "1g 50s · 75s · 2.5";
  const ps = [];
  if (kind === "pl") {
    ps.push([`Take profit at +20%`, "ge", 20], [`Stop loss at −15%`, "le", -15]);
  } else if (kind === "chg") {
    ps.push([`Up 20%+ in 24h`, "ge", 20], [`Down 20%+ in 24h`, "le", -20]);
  } else if (r) {
    const hid = document.getElementById("al-house").value;
    const hs = hid ? state.allHouses.filter(h => alSame(h.id, hid)) : state.houses;
    const vals = hs.map(h => r.per[h.idx]?.[kind === "low" ? 0 : 1]).filter(x => x != null);
    if (vals.length) {
      const lo = Math.min(...vals), hi = Math.max(...vals), round = c => c >= 10000 ? Math.round(c / 100) * 100 : c;
      ps.push([`10% under now (${moneyText(round(lo * 0.9))})`, "le", round(lo * 0.9)], [`10% over now (${moneyText(round(hi * 1.1))})`, "ge", round(hi * 1.1)]);
    }
  }
  document.getElementById("al-presets").innerHTML = ps.map(([t, op, val]) =>
    `<button type="button" class="fk tr-mini" data-al-preset="${op}|${val}">${esc(t)}</button>`).join("");
}
function alAdd(kind, house, op, v) {
  AL.form = { kind, house, op: document.getElementById("al-op")?.value || op };
  const r = trRow(AL.item);
  const a = { id: `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`, item: AL.item, name: r?.name || alOf(AL.item)[0]?.name || "",
    kind, house: kind === "pl" ? "" : house, op, v, armed: true, created: Date.now() };
  AL.list.push(a);
  // Already true now: mark it in the page, but don't send a notification for something you just set.
  const fired = alEval(a, trLedger());
  if (fired) a.ring = false;
  AL.msg = fired ? `Already true now (${a.kind === "pl" ? "" : a.hit.house + " "}${alFmt(a.kind, a.hit.v)}). It fires again once it goes back and crosses your line.` : "";
  alSave(); alMarks(); renderAlertDlg();
  if (typeof live !== "undefined") live.schedule();  // keep checking in a background tab
}

// ---------- wiring ----------
// Capture phase, so the bell on a row doesn't also open the item window.
window.addEventListener("click", e => {
  alUnlock();
  const b = e.target.closest("[data-alerts]");
  if (b) { e.preventDefault(); e.stopPropagation(); openAlerts(b.dataset.alerts, b.closest("#port-table") ? "pl" : null); return; }
  const op = e.target.closest("[data-al-open]");
  if (op) { e.stopPropagation(); openAlerts(op.dataset.alOpen); return; }
  const pz = e.target.closest("[data-al-pause]");
  if (pz) {
    const a = AL.list.find(x => x.id === pz.dataset.alPause);
    if (a) {
      a.off = !a.off; a.armed = true; a.ring = false; AL.msg = "";
      if (!a.off && alEval(a, trLedger())) a.ring = false;  // resumed while already true: wait for the next crossing
      alSave(); alMarks(); renderAlertDlg();
    }
    return;
  }
  const dl = e.target.closest("[data-al-del]");
  if (dl) { AL.list = AL.list.filter(x => x.id !== dl.dataset.alDel); AL.msg = ""; alSave(); alMarks(); renderAlertDlg(); return; }
  const pr = e.target.closest("[data-al-preset]");
  if (pr) {
    const [o, val] = pr.dataset.alPreset.split("|"), kind = document.getElementById("al-kind").value;
    alAdd(kind, document.getElementById("al-house").value, o, +val);
    return;
  }
}, true);
// Browsers start audio only from a click: open (or wake) the audio context on the first one.
let alUnlocked = false;
function alUnlock() { if (alUnlocked || !AL.prefs.sound) return; alUnlocked = true; alAudio(); }
{
  const dlg = alDlg();
  dlg.addEventListener("click", e => { if (e.target === dlg) dlg.close(); });  // backdrop closes it
  dlg.addEventListener("change", e => {
    if (e.target.id === "al-kind" || e.target.id === "al-house") alFormKind();
    if (e.target.id === "al-sound") { AL.prefs.sound = e.target.checked; alSave(); if (AL.prefs.sound) alAudio(); }
    if (e.target.id === "al-notify") { AL.prefs.notify = e.target.checked; alSave(); }
  });
  dlg.addEventListener("click", async e => {
    if (e.target.id === "al-perm") {
      // Firefox only shows the permission prompt when asked straight from a click, as here.
      try { const p = await Notification.requestPermission(); AL.prefs.notify = p === "granted"; alSave(); } catch {}
      renderAlertDlg();
    }
    if (e.target.id === "al-test") {
      if (AL.prefs.sound) alBeep();
      const r = trRow(AL.item);
      if (AL.prefs.notify && "Notification" in window && Notification.permission === "granted") alNotify(`Test: ${r?.name || "price alert"}`, "Price alerts will look like this.", "wfah-alert-test", null);
      const err = document.getElementById("al-err");
      err.textContent = AL.prefs.notify && "Notification" in window && Notification.permission === "granted" ? "Sent a test notification." : AL.prefs.sound ? "Played the sound. Browser notifications are off." : "Sound and browser notifications are both off: alerts will only show here in the page.";
    }
  });
  dlg.addEventListener("submit", e => {
    if (e.target.id !== "al-form") return;
    e.preventDefault();
    const kind = document.getElementById("al-kind").value, raw = document.getElementById("al-v").value.trim();
    const err = document.getElementById("al-err");
    let v;
    if (AL_KINDS[kind].pct) {
      v = parseFloat(raw.replace(/[−–]/g, "-").replace(/[%+\s]/g, ""));
      if (!isFinite(v)) { err.textContent = "Type a percent, like 20 or −15."; return; }
    } else {
      v = parseMoney(raw);
      if (v == null || v <= 0) { err.textContent = "Type a price, like 1g 50s, 75s or 2.5 (gold)."; return; }
    }
    alAdd(kind, document.getElementById("al-house").value, document.getElementById("al-op").value, v);
  });
}
