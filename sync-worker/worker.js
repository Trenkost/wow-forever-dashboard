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

const MAX_DATA = 1_500_000, TRIES = 20, TRY_WINDOW = 10 * 60e3, NEW_PER_IP = 20;

function cors(req, env) {
  const o = req.headers.get("Origin"), ok = (env.ALLOWED_ORIGINS || "").split(",").map(s => s.trim()).includes(o);
  return ok ? { "Access-Control-Allow-Origin": o, "Access-Control-Allow-Methods": "GET,PUT,POST,DELETE,OPTIONS", "Access-Control-Allow-Headers": "Content-Type", "Access-Control-Max-Age": "86400", Vary: "Origin" } : { Vary: "Origin" };
}
const json = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json", "Cache-Control": "no-store" } });

export default {
  async fetch(req, env) {
    const h = cors(req, env);
    if (req.method === "OPTIONS") return new Response(null, { status: 204, headers: h });
    const p = new URL(req.url).pathname;
    let res;
    if (p === "/" || p === "/v1") res = json({ ok: true, app: "wf-ah-sync" });
    else if (p === "/v1/new" || /^\/v1\/s\/\d{6}$/.test(p)) {
      const fwd = new Request(req.url, { method: req.method, headers: { "Content-Type": "application/json", "X-IP": req.headers.get("CF-Connecting-IP") || "?" }, body: ["PUT", "POST"].includes(req.method) ? await req.text() : undefined });
      try { res = await env.STORE.get(env.STORE.idFromName("store")).fetch(fwd); } catch { res = json({ error: "server error" }, 500); }
    } else res = json({ error: "not found" }, 404);
    const out = new Response(res.body, res);
    for (const [k, v] of Object.entries(h)) out.headers.set(k, v);
    return out;
  },
};

export class Store {
  constructor(state) { this.st = state.storage; }
  async limit(ip, kind, max) {
    const now = Date.now(), k = `ip:${kind}:${ip}`, v = await this.st.get(k);
    const cur = v && v.until > now ? v : { n: 0, until: now + TRY_WINDOW };
    return { over: cur.n >= max, hit: async () => { cur.n++; await this.st.put(k, cur); } };
  }
  async fetch(req) {
    const ip = req.headers.get("X-IP") || "?", p = new URL(req.url).pathname, m = req.method;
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
