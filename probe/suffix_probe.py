"""One-off probe: what do Forever gear auctions carry for random suffixes, and where can names come from?"""
import collections, json, os, sys, urllib.request, urllib.parse
sys.path.insert(0, "collector")
from collect import Blizzard, http_get

api = Blizzard(os.environ["BLIZZARD_CLIENT_ID"], os.environ["BLIZZARD_CLIENT_SECRET"], "us")
data, _ = api.get("/data/wow/ruleset/2/auctions/114", "dynamic-forever")
auctions = data.get("auctions", [])
print("auctions", len(auctions))
keys = collections.Counter()
bl_len = collections.Counter()
mod_types = collections.Counter()
per_item = collections.defaultdict(collections.Counter)
samples = []
for a in auctions:
    it = a["item"]
    keys.update(it.keys())
    bl = tuple(it.get("bonus_lists") or ())
    bl_len[len(bl)] += 1
    for m in it.get("modifiers") or ():
        mod_types[m.get("type")] += 1
    if bl:
        per_item[it["id"]][bl] += 1
        if len(samples) < 15:
            samples.append(it)
print("item keys", keys.most_common())
print("bonus_lists lengths", bl_len.most_common())
print("modifier types", mod_types.most_common())
print("samples", json.dumps(samples))
allb = collections.Counter()
for c in per_item.values():
    for bl, n in c.items():
        allb.update({b: n for b in bl})
print("distinct bonus ids", len(allb), allb.most_common(60))
print("items with bonus", len(per_item))
multi = sorted(per_item.items(), key=lambda kv: -len(kv[1]))[:10]
for iid, c in multi:
    print("item", iid, "variants", len(c), c.most_common(8))
# modifier values distribution for type 28 and others
mv = collections.defaultdict(collections.Counter)
for a in auctions:
    for m in a["item"].get("modifiers") or ():
        mv[m.get("type")][m.get("value")] += 1
for t, c in mv.items():
    print("modifier", t, "distinct", len(c), c.most_common(10))

# Name sources
test_item, test_bl = (multi[0][0], multi[0][1].most_common(1)[0][0]) if multi else (6558, (12755,))
bid = test_bl[0]
UA = {}
for u in [f"https://umbralmarket.com/api/forever/v1/items/{test_item}", f"https://umbralmarket.com/api/forever/v1/item/{test_item}"]:
    try:
        body, h = http_get(u, UA, retries=1, timeout=30)
        print("==", u, len(body)); print(body[:1500].decode("utf-8", "replace"))
    except Exception as e:
        print("==", u, "ERR", e)
# Blizzard item endpoint variants
for path in [f"/data/wow/item/{test_item}"]:
    for ns in ["static-forever", "static-classic1x", "static-classic"]:
        try:
            d, _ = api.get(path, ns)
            print("==", ns, json.dumps(d)[:800])
        except Exception as e:
            print("==", ns, "ERR", e)
