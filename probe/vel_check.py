import json, urllib.request, collections
B = "https://trenkost.github.io/wow-forever-dashboard/data/"
g = lambda p: json.loads(urllib.request.urlopen(B + p, timeout=60).read())
meta = g("meta.json"); S = meta.get("shards", 64)
print("coverage", meta.get("velocity"))
items = g("items.json")
salt = [k for k, v in items.items() if "Deeprock Salt" in v[0]]
print("salt ids", salt, [items[k][0] for k in salt])
for iid in salt + ["2589", "14047"]:
    e = g(f"history/{int(iid) % S}.json").get(iid, {})
    for hid, x in e.items():
        print(iid, hid, "v", x.get("v"), "sd", x.get("sd"))
# how many items have identical sd across 114 and 117
same = tot = 0; srcs = collections.Counter()
for i in range(S):
    for iid, e in g(f"history/{i}.json").items():
        a, b = (e.get("114") or {}).get("sd"), (e.get("117") or {}).get("sd")
        if a and b:
            tot += 1; srcs[(a[5], b[5])] += 1
            if a[1] == b[1]: same += 1
print("items with seeds in both", tot, "identical sold/day", same, srcs.most_common())
