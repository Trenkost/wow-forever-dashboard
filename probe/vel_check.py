import json, urllib.request, time
B = "https://trenkost.github.io/wow-forever-dashboard/data/"
def get(u):
    return urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "wow-forever-dashboard/1.0"}), timeout=60).read()
g = lambda p: json.loads(get(B + p + f"?t={int(time.time())}"))
items = g("items.json"); meta = g("meta.json"); S = meta.get("shards", 64)
ids = [k for k, v in items.items() if v[0] == "Battlesmasher"]
print("ids", ids, [items[k] for k in ids])
var = g("variants.json"); print("houses", var["houses"], "tiger name", var["names"].get("12727"))
iid = ids[0]
keys = [k for k in var["items"] if k.startswith(iid + ":")]
print("variant keys", keys)
key = f"{iid}:12727"
print("variant latest", var["items"].get(key))
vh = g(f"vhistory/{int(iid) % S}.json").get(key, {})
for h, e in vh.items():
    print("house", h, "h", e.get("h"), "d", e.get("d"), "v", e.get("v"), "l", e.get("l"), "sd", e.get("sd"), "other keys", [k for k in e if k not in "hdvl"])
tips = g("tooltips.json").get(iid); print("tooltip", tips)
u = json.loads(get(f"https://umbralmarket.com/api/forever/v1/item/{iid}?region=us"))
print("umbral forever item", u.get("item"))
for p in u.get("prices", []):
    if p.get("bkey") == "12727" and p.get("set") == "B":
        print("umbral Forever B tiger", p)
