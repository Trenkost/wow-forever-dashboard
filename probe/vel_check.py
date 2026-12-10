import json, urllib.request
B = "https://trenkost.github.io/wow-forever-dashboard/data/"
g = lambda p: json.loads(urllib.request.urlopen(B + p, timeout=60).read())
meta = g("meta.json")
print("coverage", meta.get("velocity"))
for iid in [2589, 2770, 2318, 4306, 12363, 2592, 2771, 4338, 14047, 3577]:
    e = g(f"history/{iid % meta.get('shards', 64)}.json").get(str(iid), {})
    for hid, x in e.items():
        print(iid, hid, "v", x.get("v"), "sd", x.get("sd"))
