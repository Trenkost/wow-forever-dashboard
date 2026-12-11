import json, urllib.request, collections, time
B = "https://trenkost.github.io/wow-forever-dashboard/data/"
g = lambda p: json.loads(urllib.request.urlopen(B + p + f"?t={int(time.time())}", timeout=60).read())
meta = g("meta.json"); S = meta.get("shards", 64); latest = g("latest.json"); items = g("items.json")
today = int(time.time()) // 86400
print("coverage", meta.get("velocity"))
houses = latest["houses"]
cnt = {h: collections.Counter() for h in houses}
sold_n = {h: collections.Counter() for h in houses}
hist = {}
for i in range(S):
    hist.update(g(f"history/{i}.json"))
for iid, per in latest["items"].items():
    e = hist.get(iid, {})
    for idx, h in enumerate(houses):
        if not per[idx]:
            continue
        x = e.get(str(h)) or {}
        sd = x.get("sd")
        v = sum(r[1] for r in x.get("v") or [] if r[0] > today - 7)
        src = "wa" if sd and sd[5] == "wa" else ("own" if v else "none")
        cnt[h][src] += 1
        b = "0" if not v else "1-2" if v < 3 else "3-9" if v < 10 else "10+"
        sold_n[h][b] += 1
for h in houses:
    print("house", h, dict(cnt[h]), "own sales buckets", dict(sold_n[h]))
names = {v[0]: k for k, v in items.items()}
for nm in ["Fused Wiring", "Essence of Water", "Refined Deeprock Salt", "Linen Cloth", "Thorium Ore", "Arcane Crystal"]:
    iid = names.get(nm); per = latest["items"].get(iid)
    e = hist.get(iid, {})
    print(nm, iid)
    for idx, h in enumerate(houses):
        x = e.get(str(h)) or {}
        v = [r for r in x.get("v") or [] if r[0] > today - 7]
        print("  ", h, "latest", per[idx] if per else None, "own sold", sum(r[1] for r in v), "value", sum(r[2] for r in v), "sd", x.get("sd"))
