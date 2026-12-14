// Owner-only visitor stats (README "Visitor stats"). Open the site at …/#admin. Nothing links here. With the right
// passcode the sync server (sync-worker/worker.js /v1/admin) hands back the Umami share link, which this window
// shows. The link is never in the page source, since anyone holding it can read the stats. The passcode is kept in
// this browser until Lock is pressed. Unlocking also stops Umami counting this browser's own visits
// ("umami.disabled"), so the owner's clicking around doesn't skew the stats.
//
// Below the stats, "Population calibration" shows the daily population file's correction (collector/population.py,
// read from the population branch) and a form for aotc.gg's level numbers, saved on the sync server
// (/v1/population-refs). The next daily run fits its per-level weights to the newest one.

const AD = { busy: false };
const AD_KEY = "wfah.adminPass";
const adEsc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const adPass = () => { try { return localStorage.getItem(AD_KEY) || ""; } catch { return ""; } };
const adForget = () => { try { localStorage.removeItem(AD_KEY); } catch {} };

async function adApi() {
  try { const r = await fetch("sync.json", { cache: "no-store" }); return r.ok ? ((await r.json()).api || "").replace(/\/$/, "") || null : null; }
  catch { return null; }
}

function adLocked(msg = "") {
  document.getElementById("admin-dlg").classList.remove("ad-open");
  document.getElementById("admin-body").innerHTML = `
    <form class="ad-lock" id="ad-lock" autocomplete="off">
      <p class="note">Visitor stats for this dashboard, for the site owner only. Enter the admin passcode you set in the repo's <code>ADMIN_PASSCODE</code> secret.</p>
      <label>Passcode <input id="ad-pass" type="password" autocomplete="current-password" required></label>
      <button type="submit" class="fk"><b>↵</b>Unlock</button>
      <p class="note ad-err" role="status">${adEsc(msg)}</p>
    </form>`;
  document.getElementById("ad-lock").onsubmit = e => {
    e.preventDefault();
    const v = document.getElementById("ad-pass").value.trim();
    if (!v) return;
    try { localStorage.setItem(AD_KEY, v); } catch {}
    adLoad();
  };
  setTimeout(() => document.getElementById("ad-pass")?.focus(), 0);
}

function adShowError(msg) {
  document.getElementById("admin-body").innerHTML = `<p class="note ad-err">${adEsc(msg)}</p><p><button type="button" class="fk" id="ad-retry">Try again</button></p>`;
  document.getElementById("ad-retry").onclick = adLoad;
}

async function adLoad() {
  const body = document.getElementById("admin-body");
  const pass = adPass();
  if (!pass) return adLocked();
  if (AD.busy) return;
  AD.busy = true;
  body.innerHTML = `<p class="note">Loading…</p>`;
  try {
    const api = await adApi();
    if (!api) return adLocked("The sync server isn't deployed yet, so there's nowhere to read stats from. See README \"Visitor stats\".");
    let r;
    try { r = await fetch(`${api}/v1/admin`, { cache: "no-store", headers: { Authorization: `Bearer ${pass}` } }); }
    catch { return adShowError("Couldn't reach the sync server."); }
    const o = await r.json().catch(() => ({}));
    if (r.status === 401) { adForget(); return adLocked("Wrong passcode."); }
    if (r.status === 429) { adForget(); return adLocked(o.error || "Too many wrong passcodes. Try again in 10 minutes."); }
    if (!r.ok) return adShowError(o.error || `The sync server answered ${r.status}.`);
    try { localStorage.setItem("umami.disabled", "1"); } catch {}
    adShow(/^https:\/\//.test(o.share || "") ? o.share : null, api);
  } finally { AD.busy = false; }
}

function adShow(url, api) {
  document.getElementById("admin-dlg").classList.toggle("ad-open", !!url);
  document.getElementById("admin-body").innerHTML = `
    <div class="ad-top">
      <span class="dim ad-status">Your visits from this browser aren't counted while it's unlocked.</span>
      ${url ? `<a class="fk" href="${adEsc(url)}" target="_blank" rel="noopener noreferrer">Open full page ↗</a>` : ""}
      <button type="button" class="fk" id="ad-lockbtn" title="Forget the passcode in this browser">Lock</button>
    </div>
    ${url ? `<iframe class="ad-frame" title="Umami visitor stats" src="${adEsc(url)}" referrerpolicy="no-referrer"></iframe>
    <p class="note">If the stats don't show above, use Open full page.</p>` : `<p class="note">Visitor stats aren't set up (no UMAMI_SHARE_URL secret).</p>`}
    <section class="ad-pop" id="ad-pop"><p class="note">Loading population calibration…</p></section>`;
  document.getElementById("ad-lockbtn").onclick = () => { adForget(); adLocked("Locked. Your visits from this browser still aren't counted."); };
  adPop(api);
}

// ---------- population calibration (aotc.gg reference numbers) ----------
const AD_POP = "https://raw.githubusercontent.com/Trenkost/wow-forever-dashboard/population/population.json";
const adPct = x => x == null ? "–" : (x * 100).toFixed(1) + "%";

async function adPop(api) {
  const box = document.getElementById("ad-pop");
  if (!box) return;
  const [pop, refs] = await Promise.all([
    fetch(AD_POP, { cache: "no-store" }).then(r => r.ok ? r.json() : null).catch(() => null),
    fetch(`${api}/v1/population-refs`, { cache: "no-store" }).then(r => r.ok ? r.json() : { refs: [] }).catch(() => ({ refs: [] })),
  ]);
  const h = pop?.headline || {}, cal = pop?.calibration || {};
  const last = (refs.refs || []).slice(-1)[0] || cal.ref;
  const status = !pop ? `<p class="note">No population file yet (the daily job writes it to the population branch).</p>`
    : `<p class="note">Population file ${adEsc(pop.date)} · ${adEsc(h.sample_group || "")}: active 7 days <b>${adPct(h.share_60_active_7d)}</b> at 60, median <b>${adEsc(h.median_level_active_7d ?? "–")}</b>
       (raw ${adPct(h.share_60_active_7d_raw)}, ${adEsc(h.median_level_active_7d_raw ?? "–")}); all known ${adPct(h.share_60_known)}, median ${adEsc(h.median_level_known ?? "–")}.
       Correction: ${adEsc(cal.method || "none")}${cal.ref ? `, fitted to aotc.gg of ${adEsc(cal.ref.date)} (${adEsc(cal.age_days)} days old)` : ""}.</p>
       ${cal.stale ? `<p class="note ad-err">Time to paste new numbers: ${adEsc((cal.reasons || []).join(" "))}</p>` : ""}`;
  const rows = (refs.refs || []).slice().reverse().map(r => `<tr><td>${adEsc(r.date)}</td><td>${adEsc(r.scope)}</td>
      <td>${adPct(r.all?.share_60)} · ${adEsc(r.all?.median ?? "–")}</td><td>${adPct(r.active_7d?.share_60)} · ${adEsc(r.active_7d?.median ?? "–")}</td>
      <td><button type="button" class="fk ad-del" data-date="${adEsc(r.date)}">Remove</button></td></tr>`).join("");
  box.innerHTML = `
    <h3>Population calibration</h3>
    ${status}
    <p class="note">About once a month, open aotc.gg's level page (WoW: Forever, all characters) and copy the four numbers from its
      "Level distribution" and "Active level distribution" cards. The next daily run (09:10 UTC) refits its level weights to them.
      ${last ? `Newest saved: ${adEsc(last.date)}.` : ""}</p>
    <form class="ad-popform" id="ad-popform" autocomplete="off">
      <label>Date <input name="date" type="date" required value="${new Date().toISOString().slice(0, 10)}"></label>
      <label>All · at 60 % <input name="as" type="number" step="0.1" min="0.1" max="99" required placeholder="9.7"></label>
      <label>All · median <input name="am" type="number" step="1" min="10" max="60" required placeholder="25"></label>
      <label>Active 7d · at 60 % <input name="bs" type="number" step="0.1" min="0.1" max="99" required placeholder="14.3"></label>
      <label>Active 7d · median <input name="bm" type="number" step="1" min="10" max="60" required placeholder="32"></label>
      <button type="submit" class="fk"><b>↵</b>Save</button>
      <span class="note ad-err" role="status" id="ad-popmsg"></span>
    </form>
    ${rows ? `<table class="ad-reftable"><thead><tr><th>Date</th><th>Scope</th><th>All: at 60 · median</th><th>Active: at 60 · median</th><th></th></tr></thead><tbody>${rows}</tbody></table>` : ""}`;
  const send = async (method, path, body) => {
    const r = await fetch(`${api}/v1/population-refs${path}`, { method, cache: "no-store",
      headers: { Authorization: `Bearer ${adPass()}`, "Content-Type": "application/json" }, body: body && JSON.stringify(body) }).catch(() => null);
    const o = r ? await r.json().catch(() => ({})) : {};
    if (!r || !r.ok) { document.getElementById("ad-popmsg").textContent = o.error || "Couldn't reach the sync server."; return false; }
    return true;
  };
  document.getElementById("ad-popform").onsubmit = async e => {
    e.preventDefault();
    const f = e.target.elements, n = k => Number(f[k].value);
    if (await send("POST", "", { date: f.date.value, scope: "all", all: { share_60: n("as") / 100, median: n("am") },
                                 active_7d: { share_60: n("bs") / 100, median: n("bm") } })) adPop(api);
  };
  box.querySelectorAll(".ad-del").forEach(b => b.onclick = async () => {
    if (await send("DELETE", `?date=${encodeURIComponent(b.dataset.date)}`)) adPop(api);
  });
}

function adOpen() {
  const dlg = document.getElementById("admin-dlg");
  if (!dlg) return;
  if (!dlg.open) dlg.showModal();
  adLoad();
}
function adCheckHash() { if (location.hash === "#admin") adOpen(); }

document.getElementById("admin-dlg")?.addEventListener("close", () => {
  document.getElementById("admin-body").innerHTML = "";   // drops the share link from the page
  if (location.hash === "#admin") history.replaceState(null, "", location.pathname + location.search);
});
document.getElementById("admin-dlg")?.addEventListener("click", e => {   // click outside to close, like the other windows
  const d = e.currentTarget, r = d.getBoundingClientRect();
  if (e.target === d && (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom)) d.close();
});
window.addEventListener("hashchange", adCheckHash);
adCheckHash();
