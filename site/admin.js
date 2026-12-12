// Owner-only visitor stats (README "Visitor stats"). Open the site at …/#admin. Nothing links here. With the right
// passcode the sync server (sync-worker/worker.js /v1/admin) hands back the Umami share link, which this window
// shows. The link is never in the page source, since anyone holding it can read the stats. The passcode is kept in
// this browser until Lock is pressed. Unlocking also stops Umami counting this browser's own visits
// ("umami.disabled"), so the owner's clicking around doesn't skew the stats.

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
    if (!r.ok || !/^https:\/\//.test(o.share || "")) return adShowError(o.error || `The sync server answered ${r.status}.`);
    try { localStorage.setItem("umami.disabled", "1"); } catch {}
    adShow(o.share);
  } finally { AD.busy = false; }
}

function adShow(url) {
  document.getElementById("admin-dlg").classList.add("ad-open");
  document.getElementById("admin-body").innerHTML = `
    <div class="ad-top">
      <span class="dim ad-status">Your visits from this browser aren't counted while it's unlocked.</span>
      <a class="fk" href="${adEsc(url)}" target="_blank" rel="noopener noreferrer">Open full page ↗</a>
      <button type="button" class="fk" id="ad-lockbtn" title="Forget the passcode in this browser">Lock</button>
    </div>
    <iframe class="ad-frame" title="Umami visitor stats" src="${adEsc(url)}" referrerpolicy="no-referrer"></iframe>
    <p class="note">If the stats don't show above, use Open full page.</p>`;
  document.getElementById("ad-lockbtn").onclick = () => { adForget(); adLocked("Locked. Your visits from this browser still aren't counted."); };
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
