import collections, json, os, sys
sys.path.insert(0, "collector")
from collect import Blizzard, http_get
api = Blizzard(os.environ["BLIZZARD_CLIENT_ID"], os.environ["BLIZZARD_CLIENT_SECRET"], "us")
data, _ = api.get("/data/wow/ruleset/2/auctions/114", "dynamic-forever")
A = data["auctions"]
m28 = collections.defaultdict(collections.Counter); ctx = collections.Counter(); price = collections.defaultdict(list)
both = collections.Counter()
for a in A:
    it = a["item"]; b = tuple(it.get("bonus_lists") or ())
    mods = {m["type"]: m["value"] for m in it.get("modifiers") or []}
    ctx[(it.get("context"), bool(b), 28 in mods)] += 1
    k = (it["id"], b)
    m28[k][mods.get(28)] += 1
    if a.get("buyout"): price[(k, mods.get(28))].append(a["buyout"])
print("context/bonus/mod28", ctx.most_common(20))
multi = [(k, c) for k, c in m28.items() if len(c) > 1]
print("item+bonus keys", len(m28), "with >1 mod28 value", len(multi))
for k, c in sorted(multi, key=lambda kc: -sum(kc[1].values()))[:12]:
    print(k, dict(c), {v: sorted(price[(k, v)])[:3] for v in c})
# no-bonus items with mod28
nb = [(k, c) for k, c in m28.items() if not k[1] and len(c) > 1]
print("unsuffixed keys with mixed mod28", len(nb), nb[:8])
U = "https://umbralmarket.com/api/forever/v1/item/{}/tooltip"
for q in ["8212", "8212?bonus=12722", "8212?bonus=12905", "8212?bonus=12745", "8212?bonus_id=12722", "8212?bonus=12722&mod28=5246"]:
    try:
        body, _ = http_get(U.format(q.split("?")[0]) + ("?" + q.split("?")[1] if "?" in q else ""), retries=1, timeout=30)
        print("==", q, body[:1200].decode("utf-8", "replace"))
    except Exception as e:
        print("==", q, "ERR", e)
