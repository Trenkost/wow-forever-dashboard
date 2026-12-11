import json, re, urllib.request
def get(u):
    return urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "wow-forever-dashboard/1.0"}), timeout=60).read().decode("utf-8", "replace")
d = json.loads(get("https://umbralmarket.com/api/forever/v1/item/7191?region=us"))
print("tsm block:", json.dumps(d.get("tsm"))[:1500])
print("credit/attr:", d.get("credit"), d.get("url"))
print("prices 114:", [p for p in d.get("prices", []) if p.get("house") == 114][:3])
h = json.loads(get("https://umbralmarket.com/api/forever/v1/houses?region=us"))
print("houses meta keys", list(h.keys()), json.dumps(h)[:1200])
it = json.loads(get("https://umbralmarket.com/api/forever/v1/items?region=us&set=" + str(h.get("default_set") or "B") + "&faction=horde"))
print("items fields", it.get("fields"), {k: v for k, v in it.items() if k not in ("rows", "items", "data", "fields")})
for page in ["https://umbralmarket.com/forever/developers", "https://umbralmarket.com/forever"]:
    try:
        t = re.sub(r"<[^>]+>", " ", get(page))
        for m in re.finditer(r"[^.]{0,300}\b(TSM|TradeSkillMaster)\b[^.]{0,300}", t):
            print("PAGE", page, "::", " ".join(m.group(0).split())[:600])
    except Exception as e:
        print("PAGE", page, "ERR", e)
