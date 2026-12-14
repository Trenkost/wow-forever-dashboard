// WF·AH sync server: a Cloudflare Worker with one Durable Object (free plan). See README "Sync between devices".
//
// Each user gets a permanent 6-digit sync code. The browser encrypts its data with a key made from the code
// before sending it, so this server only stores scrambled text. Basic protection, for data that isn't sensitive:
// anyone who knows a code can use it. To stop people trying codes until one works, each visitor (IP) gets at
// most 20 unknown codes per 10 minutes.
//
//   POST   /v1/new             -> { code }                          a fresh, unused code
//   GET    /v1/s/:code         -> { rev, data }                     404 if the code doesn't exist
//   PUT    /v1/s/:code {rev,data} -> { rev } or 409 { rev, data }   compare-and-swap on rev, so two devices
//                                                                   saving at once can't overwrite each other
//   DELETE /v1/s/:code         -> {}                                forget the code and its data
//
// One Durable Object holds every code, which keeps codes unique and writes ordered. It is tiny per user.
//
//   GET    /v1/admin          -> { share }  the Umami share link for the site owner's Admin window.
//          Needs "Authorization: Bearer <ADMIN_PASSCODE>". The link stays here (secret UMAMI_SHARE_URL), never
//          in the page, since anyone holding it can read the stats. 10 wrong passcodes per IP per 10 minutes, then 429.
//          Answers { share: null } when only the passcode is set up (the window still has the population form).
//
//   GET    /v1/population-refs -> { refs: [...] }  aotc.gg reference numbers for the population job's level calibration
//                                                  (collector/population.py). Public: they're numbers off a public page.
//   POST   /v1/population-refs {date, scope, all:{share_60, median}, active_7d:{share_60, median}} -> { refs }
//   DELETE /v1/population-refs?date=YYYY-MM-DD -> { refs }   Both need the admin passcode, like /v1/admin.

const MAX_DATA = 1_500_000, TRIES = 20, TRY_WINDOW = 10 * 60e3, NEW_PER_IP = 20, ADMIN_TRIES = 10;

function cors(req, env) {
  const o = req.headers.get("Origin"), ok = (env.ALLOWED_ORIGINS || "").split(",").map(s => s.trim()).includes(o);
  return ok ? { "Access-Control-Allow-Origin": o, "Access-Control-Allow-Methods": "GET,PUT,POST,DELETE,OPTIONS", "Access-Control-Allow-Headers": "Content-Type,Authorization", "Access-Control-Max-Age": "86400", Vary: "Origin" } : { Vary: "Origin" };
}
const json = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json", "Cache-Control": "no-store" } });

export default {
  async fetch(req, env) {
    const h = cors(req, env);
    if (req.method === "OPTIONS") return new Response(null, { status: 204, headers: h });
    const p = new URL(req.url).pathname;
    let res;
    if (p === "/" || p === "/v1") res = json({ ok: true, app: "wf-ah-sync" });
    else if (p === "/v1/admin") res = await admin(req, env);
    else if (p === "/v1/population-refs") res = await popRefs(req, env);
    else if (p === "/v1/new" || /^\/v1\/s\/\d{6}$/.test(p)) {
      const fwd = new Request(req.url, { method: req.method, headers: { "Content-Type": "application/json", "X-IP": req.headers.get("CF-Connecting-IP") || "?" }, body: ["PUT", "POST"].includes(req.method) ? await req.text() : undefined });
      try { res = await env.STORE.get(env.STORE.idFromName("store")).fetch(fwd); } catch { res = json({ error: "server error" }, 500); }
    } else res = json({ error: "not found" }, 404);
    const out = new Response(res.body, res);
    for (const [k, v] of Object.entries(h)) out.headers.set(k, v);
    return out;
  },
};

// ---------- owner stats (Umami share link) ----------
async function sameSecret(a, b) {   // compares hashes, so the time taken says nothing about the passcode
  const h = async s => new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s)));
  const [x, y] = await Promise.all([h(a), h(b)]);
  let d = 0;
  for (let i = 0; i < x.length; i++) d |= x[i] ^ y[i];
  return d === 0;
}

async function passGuard(req, env) {   // null when the passcode is right, else the error response
  if (!env.ADMIN_PASSCODE) return json({ error: "The admin passcode isn't set up on the server yet." }, 503);
  const given = (req.headers.get("Authorization") || "").replace(/^Bearer\s+/i, "");
  const ok = given.length > 0 && await sameSecret(given, env.ADMIN_PASSCODE);
  // The Durable Object counts wrong passcodes per IP, so they can't be guessed one after another.
  const guard = await env.STORE.get(env.STORE.idFromName("store")).fetch(new Request("https://store/admin-guard", {
    method: "POST", headers: { "X-IP": req.headers.get("CF-Connecting-IP") || "?", "X-OK": ok ? "1" : "0" } }));
  return guard.status === 200 ? null : guard;
}

async function admin(req, env) {
  if (req.method !== "GET") return json({ error: "method" }, 405);
  const bad = await passGuard(req, env);
  if (bad) return bad;
  const share = (env.UMAMI_SHARE_URL || "").trim();
  return json({ share: /^https:\/\//.test(share) ? share : null });
}

// ---------- population calibration references (admin window form) ----------
function cleanRef(b) {
  const day = /^\d{4}-\d{2}-\d{2}$/.test(b?.date || "") ? b.date : null;
  const grp = g => {
    const s = Number(g?.share_60), m = Number(g?.median);
    return g && s > 0 && s < 1 && m >= 10 && m <= 60 ? { share_60: Math.round(s * 10000) / 10000, median: Math.round(m) } : null;
  };
  const ref = { date: day, scope: ["all", "us", "us/Normal"].includes(b?.scope) ? b.scope : "all",
                all: grp(b?.all), active_7d: grp(b?.active_7d), source: "aotc.gg", added: new Date().toISOString().slice(0, 16) + "Z" };
  return ref.date && (ref.all || ref.active_7d) ? ref : null;
}

async function popRefs(req, env) {
  const store = env.STORE.get(env.STORE.idFromName("store"));
  if (req.method === "GET") return store.fetch(new Request("https://store/poprefs"));
  if (!["POST", "DELETE"].includes(req.method)) return json({ error: "method" }, 405);
  const bad = await passGuard(req, env);
  if (bad) return bad;
  if (req.method === "DELETE") {
    const day = new URL(req.url).searchParams.get("date") || "";
    return store.fetch(new Request("https://store/poprefs?date=" + encodeURIComponent(day), { method: "DELETE" }));
  }
  let b; try { b = JSON.parse(await req.text()); } catch { return json({ error: "bad json" }, 400); }
  const ref = cleanRef(b);
  if (!ref) return json({ error: "Need a date and a share at 60 (0-1) with a median level (10-60) for all or active characters." }, 400);
  return store.fetch(new Request("https://store/poprefs", { method: "POST", body: JSON.stringify(ref) }));
}

export class Store {
  constructor(state) { this.st = state.storage; }
  async limit(ip, kind, max) {
    const now = Date.now(), k = `ip:${kind}:${ip}`, v = await this.st.get(k);
    const cur = v && v.until > now ? v : { n: 0, until: now + TRY_WINDOW };
    return { over: cur.n >= max, hit: async () => { cur.n++; await this.st.put(k, cur); } };
  }
  async fetch(req) {
    const ip = req.headers.get("X-IP") || "?", p = new URL(req.url).pathname, m = req.method;
    if (p === "/admin-guard") {
      const lim = await this.limit(ip, "admin", ADMIN_TRIES);
      if (lim.over) return json({ error: "Too many wrong passcodes from here. Try again in 10 minutes." }, 429);
      if (req.headers.get("X-OK") !== "1") { await lim.hit(); return json({ error: "Wrong passcode." }, 401); }
      return json({ ok: true });
    }
    if (p === "/poprefs") {   // only reached from popRefs above, after the passcode check for writes
      let refs = (await this.st.get("poprefs")) || [];
      if (m === "POST") {
        const ref = JSON.parse(await req.text());
        refs = refs.filter(r => r.date !== ref.date).concat([ref]).sort((a, b) => a.date.localeCompare(b.date)).slice(-36);
        await this.st.put("poprefs", refs);
      } else if (m === "DELETE") {
        refs = refs.filter(r => r.date !== new URL(req.url).searchParams.get("date"));
        await this.st.put("poprefs", refs);
      }
      return json({ refs });
    }
    if (Math.random() < 0.02) { const now = Date.now(); for (const [k, v] of await this.st.list({ prefix: "ip:" })) if (v.until < now) await this.st.delete(k); }
    if (p === "/v1/new") {
      if (m !== "POST") return json({ error: "method" }, 405);
      const lim = await this.limit(ip, "new", NEW_PER_IP);
      if (lim.over) return json({ error: "too many new codes, try later" }, 429);
      for (let i = 0; i < 50; i++) {
        const code = String(crypto.getRandomValues(new Uint32Array(1))[0] % 1e6).padStart(6, "0");
        if (await this.st.get(`s:${code}`)) continue;
        await this.st.put(`s:${code}`, { rev: 0, t: Date.now() });
        await lim.hit();
        return json({ code });
      }
      return json({ error: "no free code" }, 503);
    }
    const code = p.slice(-6), key = `s:${code}`;
    const lim = await this.limit(ip, "miss", TRIES);
    if (lim.over) return json({ error: "too many wrong codes, try again in a few minutes" }, 429);
    const meta = await this.st.get(key);
    if (!meta) { await lim.hit(); return json({ error: "no such code" }, 404); }
    if (m === "GET") return json({ rev: meta.rev, data: (await this.st.get(`d:${code}`)) ?? null });
    if (m === "DELETE") { await this.st.delete([key, `d:${code}`]); return json({}); }
    if (m !== "PUT") return json({ error: "method" }, 405);
    const text = await req.text();
    if (text.length > MAX_DATA) return json({ error: "too large" }, 413);
    let b; try { b = JSON.parse(text); } catch { return json({ error: "bad json" }, 400); }
    if (typeof b.data !== "string") return json({ error: "bad data" }, 400);
    if ((b.rev || 0) !== meta.rev) return json({ rev: meta.rev, data: (await this.st.get(`d:${code}`)) ?? null }, 409);
    await this.st.put({ [key]: { rev: meta.rev + 1, t: Date.now() }, [`d:${code}`]: b.data });
    return json({ rev: meta.rev + 1 });
  }
}
