#!/usr/bin/env python3
"""One-off probe of the WoW: Forever Profile API with a client-credentials token.

Prints, per endpoint, the HTTP status and the shape of the answer (top-level keys,
list sizes, a few sample names). Never prints the token. Usage:
  BLIZZARD_CLIENT_ID=.. BLIZZARD_CLIENT_SECRET=.. python tools/probe_profile.py eu judgement-judy hellfire-geeks
"""
import base64, json, os, sys, urllib.request, urllib.error, urllib.parse

def token():
    cid, sec = os.environ["BLIZZARD_CLIENT_ID"], os.environ["BLIZZARD_CLIENT_SECRET"]
    req = urllib.request.Request("https://oauth.battle.net/token", data=b"grant_type=client_credentials",
        headers={"Authorization": "Basic " + base64.b64encode(f"{cid}:{sec}".encode()).decode()})
    return json.load(urllib.request.urlopen(req, timeout=30))["access_token"]

TOK = None
def get(region, path, ns, **q):
    q = {"namespace": f"{ns}-{region}", "locale": "en_US", **q}
    url = f"https://{region}.api.blizzard.com{path}?{urllib.parse.urlencode(q)}"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {TOK}"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, None

def shape(v, depth=0):
    if isinstance(v, dict):
        if depth >= 2: return "{" + ",".join(list(v)[:12]) + "}"
        return {k: shape(x, depth + 1) for k, x in v.items() if k not in ("_links",)}
    if isinstance(v, list):
        return [f"len={len(v)}", shape(v[0], depth + 1)] if v else "[]"
    if isinstance(v, str) and len(v) > 60: return v[:60] + "…"
    return v

def show(label, region, path, ns, **q):
    st, d = get(region, path, ns, **q)
    print(f"\n### {label}  [{st}]  {path}  ({ns})")
    if d is not None:
        print(json.dumps(shape(d), indent=1)[:2500])
    return d

def main():
    global TOK
    region, chars, guilds = sys.argv[1], sys.argv[2].split(","), sys.argv[3].split(",") if len(sys.argv) > 3 else []
    TOK = token()
    for g in guilds:
        show("guild", region, f"/data/wow/guild/{g}", "profile-forever")
        r = show("guild roster", region, f"/data/wow/guild/{g}/roster", "profile-forever")
        if r and r.get("members"):
            # add a couple of high-level members as extra samples
            ms = sorted(r["members"], key=lambda m: -m.get("character", {}).get("level", 0))
            chars += [m["character"].get("slug") for m in ms[:3] if m.get("character", {}).get("slug")]
    subs = ["", "/status", "/equipment", "/professions", "/reputations", "/achievements",
            "/achievements/statistics", "/statistics", "/quests", "/quests/completed", "/collections",
            "/collections/mounts", "/titles", "/specializations", "/appearance", "/character-media",
            "/encounters", "/pvp-summary", "/hunter-pets", "/mythic-keystone-profile", "/soulbinds", "/inventory", "/bank"]
    for c in dict.fromkeys(chars):
        print(f"\n\n======== character {c} ({region})")
        for s in subs:
            d = show(c + s, region, f"/profile/wow/character/{c}{s}", "profile-forever")
            if s == "/professions" and d:
                for grp in ("primaries", "secondaries"):
                    for p in d.get(grp) or []:
                        for t in p.get("tiers") or []:
                            kr = t.get("known_recipes") or []
                            print(f"  {grp} {p['profession'].get('name')} {t['tier'].get('name')} "
                                  f"{t.get('skill_points')}/{t.get('max_skill_points')} known_recipes={len(kr)} "
                                  f"e.g. {[(x.get('id'), x.get('name')) for x in kr[:4]]}")
            if s == "/statistics" and d:
                print("  stat keys:", list(d)[:40])
            if s == "/achievements/statistics" and d:
                for cat in d.get("categories") or []:
                    print("  cat", cat.get("name"), [x.get("name") for x in (cat.get("statistics") or [])][:15])
                    for sub in cat.get("sub_categories") or []:
                        print("    sub", sub.get("name"), [x.get("name") for x in (sub.get("statistics") or [])][:15])
    # user-token-only endpoints, to confirm they refuse a client token
    show("account (user token)", region, "/profile/user/wow", "profile-forever")
    # game data bits relevant to profession-aware crafting
    show("profession index", region, "/data/wow/profession/index", "static-forever")
    show("reputation index", region, "/data/wow/reputation-faction/index", "static-forever")

main()
