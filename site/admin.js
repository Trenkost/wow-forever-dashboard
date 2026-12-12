// Owner-only visitor stats (README "Visitor stats"). Open the site at …/#admin. Nothing links here and the numbers
// come from the sync server (sync-worker/worker.js /v1/admin/stats), which holds the Umami API key and only answers
// with the right passcode. The passcode is kept in this browser until Lock is pressed. Unlocking also stops Umami
// counting this browser's own visits ("umami.disabled"), so the owner's clicking around doesn't skew the stats.

const AD = { range: "7d", busy: false };
const AD_KEY = "wfah.adminPass";
const adEsc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const adNum = v => (v && typeof v === "object" ? v.value : v) ?? 0;   // Umami answers 5 or { value: 5, prev: 3 } by version
const adPrev = (stats, k) => stats?.comparison ? stats.comparison[k] : (stats?.[k] && typeof stats[k] === "object" ? stats[k].prev : null);
const adPass = () => { try { return localStorage.getItem(AD_KEY) || ""; } catch { return ""; } };

async function adApi() {
  try { const r = await fetch("sync.json", { cache: "no-store" }); return r.ok ? ((await r.json()).api || "").replace(/\/$/, "") || null : null; }
  catch { return null; }
}

function adDur(sec) {
  sec = Math.round(sec);
  if (!isFinite(sec) || sec <= 0) return "0s";
  const m = Math.floor(sec / 60), s = sec % 60;
  return m ? `${m}m ${String(s).padStart(2, "0")}s` : `${s}s`;
}

function adDelta(now, prev) {
  if (prev == null || !isFinite(prev)) return "";
  if (!prev) return now ? `<span class="ad-up">new</span>` : "";
  const pct = Math.round((now - prev) / prev * 100);
  return `<span class="${pct >= 0 ? "ad-up" : "ad-down"}">${pct >= 0 ? "+" : ""}${pct}%</span>`;
}

// "/wow-forever-dashboard/invest" -> "F6 Invest", from the tab buttons, so new tabs name themselves.
function adPage(path) {
  const view = String(path || "").replace(/\/+$/, "").split("/").pop();
  const btn = document.querySelector(`.tabs [data-view="${CSS.escape(view)}"]`);
  if (btn) return `${btn.querySelector("b")?.textContent || ""} ${btn.textContent.replace(/^F\d+/, "").trim()}`.trim();
  return /^\/?[^/]*\/?$/.test(path || "/") || view === "wow-forever-dashboard" ? "Front page (before tab tracking)" : path;
}

let adRegion;
function adCountry(code) {
  try { adRegion ||= new Intl.DisplayNames(["en"], { type: "region" }); return adRegion.of(code) || code; } catch { return code; }
}

function adList(title, rows, label = x => x, note = "") {
  rows = (rows || []).filter(r => r && r.n > 0).sort((a, b) => b.n - a.n);
  const max = Math.max(1, ...rows.map(r => r.n));
  return `<section class="ad-list"><h3>${adEsc(title)}</h3>${rows.length ? `<table>${rows.map(r =>
    `<tr><td>${adEsc(label(r.k))}</td><td class="ad-bar"><span style="width:${(r.n / max * 100).toFixed(1)}%"></span></td><td class="num">${r.n.toLocaleString()}</td></tr>`).join("")}</table>`
    : `<p class="note">Nothing yet${note ? `. ${adEsc(note)}` : ""}.</p>`}</section>`;
}
const adXY = a => Array.isArray(a) ? a.map(r => ({ k: r.x ?? r.value ?? "", n: +(r.y ?? r.total ?? 0) })) : [];

function adLocked(msg = "") {
  document.getElementById("admin-body").innerHTML = `
    <form class="ad-lock" id="ad-lock" autocomplete="off">
      <p class="note">Visitor stats for this dashboard, for the site owner only. Enter the admin passcode you set in the repo's <code>ADMIN_PASSCODE</code> secret.</p>
      <label>Passcode <input id="ad-pass" type="password" autocomplete="current-password" required></label>
      <button type="submit" class="fk"><b>↵</b>Unlock</button>
      <p class="note ad-err" role="status">${adEsc(msg)}</p>
    </form>`;
  const f = document.getElementById("ad-lock");
  f.onsubmit = e => {
    e.preventDefault();
    const v = document.getElementById("ad-pass").value.trim();
    if (!v) return;
    try { localStorage.setItem(AD_KEY, v); } catch {}
    adLoad();
  };
  setTimeout(() => document.getElementById("ad-pass")?.focus(), 0);
}

async function adLoad() {
  const body = document.getElementById("admin-body");
  const pass = adPass();
  if (!pass) return adLocked();
  if (AD.busy) return;
  AD.busy = true;
  body.querySelector(".ad-status")?.replaceChildren("Loading…");
  if (!body.querySelector(".ad-status")) body.innerHTML = `<p class="note ad-status">Loading…</p>`;
  try {
    const api = await adApi();
    if (!api) return adLocked("The sync server isn't deployed yet, so there's nowhere to read stats from. See README \"Visitor stats\".");
    let r;
    try { r = await fetch(`${api}/v1/admin/stats?range=${AD.range}`, { cache: "no-store", headers: { Authorization: `Bearer ${pass}` } }); }
    catch { return adShowError("Couldn't reach the sync server."); }
    const o = await r.json().catch(() => ({}));
    if (r.status === 401) { try { localStorage.removeItem(AD_KEY); } catch {} return adLocked("Wrong passcode."); }
    if (r.status === 429) return adLocked(o.error || "Too many wrong passcodes. Try again in 10 minutes.");
    if (!r.ok) return adShowError(o.error || `The sync server answered ${r.status}.`);
    try { localStorage.setItem("umami.disabled", "1"); } catch {}
    adRender(o);
  } finally { AD.busy = false; }
}

function adShowError(msg) {
  document.getElementById("admin-body").innerHTML = `<p class="note ad-err">${adEsc(msg)}</p><p><button type="button" class="fk" id="ad-retry">Try again</button></p>`;
  document.getElementById("ad-retry").onclick = adLoad;
}

function adRender(o) {
  const s = o.stats || {};
  const visitors = adNum(s.visitors), visits = adNum(s.visits), views = adNum(s.pageviews), bounces = adNum(s.bounces), time = adNum(s.totaltime);
  const live = o.active == null ? null : adNum(Array.isArray(o.active) ? o.active[0]?.x : (o.active.visitors ?? o.active.x));
  const prevVisits = adPrev(s, "visits"), prevTime = adPrev(s, "totaltime");
  const tile = (label, value, delta = "", tip = "") => `<div class="stat"${tip ? ` title="${adEsc(tip)}"` : ""}><div class="label">${label}</div><div class="value">${value}</div><div class="dim ad-delta">${delta}</div></div>`;
  const fmtRange = { "24h": "last 24 hours", "7d": "last 7 days", "30d": "last 30 days" }[o.range] || o.range;
  document.getElementById("admin-body").innerHTML = `
    <div class="ad-top">
      <div class="seg" role="group" aria-label="Period">${["24h", "7d", "30d"].map(k => `<button type="button" class="fk" data-ad-range="${k}" aria-pressed="${k === o.range}">${k}</button>`).join("")}</div>
      <span class="dim ad-status">${adEsc(fmtRange)} · updated ${new Date(o.endAt || Date.now()).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</span>
      <button type="button" class="fk" id="ad-refresh">Refresh</button>
      <button type="button" class="fk" id="ad-lockbtn" title="Forget the passcode in this browser">Lock</button>
    </div>
    <div class="stat-row ad-kpis">
      ${tile("Unique visitors", visitors.toLocaleString(), adDelta(visitors, adPrev(s, "visitors")), "Changes compare with the period before")}
      ${tile("Visits", visits.toLocaleString(), adDelta(visits, prevVisits))}
      ${tile("Tab views", views.toLocaleString(), adDelta(views, adPrev(s, "pageviews")), "Each tab opened counts as a page view")}
      ${tile("Avg visit", adDur(visits ? time / visits : 0), prevVisits && prevTime != null ? adDelta(time / Math.max(1, visits), prevTime / prevVisits) : "", "Time from first to last action in a visit. One-tab visits count as 0s.")}
      ${tile("Bounce rate", visits ? `${Math.round(bounces / visits * 100)}%` : "–", "", "Visits that opened only one tab and nothing else")}
      ${tile("Here now", live == null ? "–" : live.toLocaleString(), "", "Visitors in the last 5 minutes")}
    </div>
    <div class="ad-grid">
      ${adList("Tabs viewed", adXY(o.pages), adPage)}
      ${adList("Items opened", adXY(o.items), x => x, "Counts each item window opened")}
      ${adList("Came from", adXY(o.referrers), x => x || "Direct / bookmark")}
      ${adList("Countries", adXY(o.countries), adCountry)}
      ${adList("Devices", adXY(o.devices), x => x ? x[0].toUpperCase() + x.slice(1) : "Unknown")}
    </div>
    <p class="note">Your own visits from this browser aren't counted while it's unlocked. Full reports: <a href="https://cloud.umami.is" target="_blank" rel="noopener">Umami ↗</a></p>`;
  document.querySelectorAll("[data-ad-range]").forEach(b => b.onclick = () => { AD.range = b.dataset.adRange; adLoad(); });
  document.getElementById("ad-refresh").onclick = adLoad;
  document.getElementById("ad-lockbtn").onclick = () => { try { localStorage.removeItem(AD_KEY); } catch {} adLocked("Locked. Your visits from this browser still aren't counted."); };
}

function adOpen() {
  const dlg = document.getElementById("admin-dlg");
  if (!dlg) return;
  if (!dlg.open) dlg.showModal();
  adLoad();
}
function adCheckHash() { if (location.hash === "#admin") adOpen(); }

document.getElementById("admin-dlg")?.addEventListener("close", () => {
  if (location.hash === "#admin") history.replaceState(null, "", location.pathname + location.search);
});
document.getElementById("admin-dlg")?.addEventListener("click", e => {   // click outside to close, like the other windows
  const d = e.currentTarget, r = d.getBoundingClientRect();
  if (e.target === d && (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom)) d.close();
});
window.addEventListener("hashchange", adCheckHash);
adCheckHash();
