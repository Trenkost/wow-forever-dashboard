import json, os, sys, time, urllib.request, collections
sys.path.insert(0, "collector")
from collect import Blizzard, http_get
B = "https://trenkost.github.io/wow-forever-dashboard/data/"
g = lambda p: json.loads(http_get(B + p + f"?t={int(time.time())}")[0])
items = g("items.json"); var = g("variants.json"); latest = g("latest.json")
ids = [k for k, v in items.items() if "Aboriginal" in v[0]]
print("ids", [(k, items[k]) for k in ids])
for k in ids:
    print(k, "in latest", k in latest["items"], "variants", [x for x in var["items"] if x.startswith(k + ":")])
print("names 12757", var["names"].get("12757"))
api = Blizzard(os.environ["BLIZZARD_CLIENT_ID"], os.environ["BLIZZARD_CLIENT_SECRET"], "us")
want = {int(k) for k in ids}
allbonus = collections.Counter(); unnamed = collections.Counter(); multi = 0
for h in (114, 111, 117):
    d, _ = api.get(f"/data/wow/ruleset/2/auctions/{h}", "dynamic-forever")
    A = d["auctions"]
    for a in A:
        it = a["item"]; bl = it.get("bonus_lists") or []
        if it["id"] in want:
            print("house", h, it, a.get("buyout"), a.get("time_left"))
        if len(bl) > 1: multi += 1
        for b in bl:
            allbonus[b] += 1
            if str(b) not in var["names"]: unnamed[b] += 1
print("multi-bonus listings", multi, "unnamed bonus ids", unnamed.most_common(20))
# names in latest not in items? items without names in variants rows
missing_names = [k for k in latest["items"] if k not in items]
print("latest items without a name", len(missing_names), missing_names[:10])
vb = collections.Counter(x.split(":")[0] for x in var["items"])
print("variant bases without a name", sum(1 for b in vb if b not in items))
u = json.loads(http_get(f"https://umbralmarket.com/api/forever/v1/item/{ids[0] if ids else 5245}?region=us")[0])
print("umbral", u.get("item"), [p for p in u.get("prices", []) if p.get("set") == "B"])
