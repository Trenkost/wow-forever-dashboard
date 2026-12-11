import json, urllib.request
B = "https://trenkost.github.io/wow-forever-dashboard/data/"
g = lambda p: json.loads(urllib.request.urlopen(B + p, timeout=60).read())
meta = g("meta.json"); S = meta.get("shards", 64)
items = g("items.json"); latest = g("latest.json")
ids = [k for k, v in items.items() if v[0] == "Fused Wiring"]
print("ids", ids, "houses", latest["houses"], "coverage", meta.get("velocity"))
for iid in ids:
    print("latest", latest["items"].get(iid))
    e = g(f"history/{int(iid) % S}.json").get(iid, {})
    for hid, x in e.items():
        print(hid, "v", x.get("v"), "sd", x.get("sd"), "l", x.get("l"), "h-last", (x.get("h") or [])[-3:])
