"""Temporary diagnostic: what share of each house's listed value the sector map can categorise.

Reads the live site's data, prints per house the share of market value (mkt x units) and of
items by class, the biggest uncategorised and Junk items, then tries Blizzard Classic data and
Wowhead for the uncategorised ones and prints the shares again.
"""
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(__file__))
import classify  # noqa: E402
from collect import Blizzard, HTTPError, http_get  # noqa: E402

BASE = os.environ["PAGES_URL"].rstrip("/") + "/data/"
NAMES = {114: "Horde", 111: "Alliance", 117: "Blackwater"}


def fetch(name):
    body, _ = http_get(BASE + name + f"?t={int(time.time())}", timeout=60)
    return json.loads(body)


latest, items, variants = fetch("latest.json"), fetch("items.json"), fetch("variants.json")
houses = latest["houses"]
vh = variants.get("houses") or []
rows = []  # (key, base id, per-house list)
bases_with_variants = set()
for k, per in (variants.get("items") or {}).items():
    b = k.split(":")[0]
    bases_with_variants.add(b)
    rows.append((k, b, [per[vh.index(h)] if h in vh else None for h in houses]))
for k, per in latest["items"].items():
    rows.append((k, k, per))


def report(label, cats, skip_combined, guard=False):
    print(f"\n===== {label} =====")
    for hi, hid in enumerate(houses):
        tot = 0.0
        n = 0
        by_cls, by_sub, by_item = {}, {}, {}
        for k, b, per in rows:
            if skip_combined and k == b and b in bases_with_variants:
                continue
            if not skip_combined and k != b:
                continue
            p = per[hi] if hi < len(per) else None
            if not p or not p[3]:
                continue
            x = p[1] or 0
            if guard:
                if len(p) > 6 and p[6]:
                    x = min(x, 3 * p[6])
                oth = [q[1] for j, q in enumerate(per) if j != hi and q and q[1]]
                if oth:
                    x = min(x, 3 * min(oth))
            v = x * p[3]
            info = items.get(b)
            cls, sub = cats(b, info)
            tot += v
            n += 1
            by_cls[cls] = by_cls.get(cls, [0, 0])
            by_cls[cls][0] += v
            by_cls[cls][1] += 1
            by_sub[(cls, sub)] = by_sub.get((cls, sub), 0) + v
            if cls in ("Unclassified",) or sub in ("Junk", "Other"):
                name = info[0] if info else f"Item {b}"
                by_item[(cls, sub, name)] = by_item.get((cls, sub, name), 0) + v
        print(f"\n-- {NAMES.get(hid, hid)}: {n} entries, {tot / 1e4:,.0f}g listed value")
        for c, (v, m) in sorted(by_cls.items(), key=lambda x: -x[1][0])[:9]:
            print(f"   {c:<18} {v / tot * 100:5.1f}% of value  {m / n * 100:5.1f}% of entries")
        print("   top subclasses:", "; ".join(f"{c} > {s or '-'} {v / tot * 100:.1f}%"
                                              for (c, s), v in sorted(by_sub.items(), key=lambda x: -x[1])[:8]))
        print("   biggest Unclassified / Junk / Other entries:")
        for (c, s, nm), v in sorted(by_item.items(), key=lambda x: -x[1])[:12]:
            print(f"      {v / tot * 100:5.1f}%  {nm}  [{c} > {s}]")


def live(b, info):
    if not info or not info[2]:
        return "Unclassified", "Unclassified"
    return info[2], info[3] or info[2]


report("BEFORE, live site (base rows only, as the map runs now)", live, False)
liq = fetch("liquidity.json")
print("liquidity keys:", list(liq)[:6])
for hi, hid in enumerate(houses):
    top = sorted(((p[hi][1] * p[hi][3], k, p[hi]) for k, b, p in rows if k == b and hi < len(p) and p[hi]), reverse=True)[:8]
    print(NAMES[hid], "top entries [min, mkt, median, units, listings]:")
    for v, k, p in top:
        other = [x[1] if x else None for x in latest["items"][k]]
        print(f"   {v / 1e4:>14,.0f}g  {(items.get(k) or ['?'])[0]} {p}  mkt per house {other}")
report("BEFORE, suffix gear counted by its variants", live, True)

todo = sorted({b for k, b, per in rows if not (items.get(b) or [0, 0, ""])[2]}, key=int)
print(f"\nUncategorised listed items: {len(todo)}. Looking them up...")
api = None
if os.environ.get("BLIZZARD_CLIENT_ID"):
    api = Blizzard(os.environ["BLIZZARD_CLIENT_ID"], os.environ["BLIZZARD_CLIENT_SECRET"], "us")


def classic_item(i):
    if not api:
        return None
    try:
        return api.get(f"/data/wow/item/{i}", "static-classic1x")[0]
    except HTTPError as e:
        if e.status == 404:
            return None
        raise


with ThreadPoolExecutor(8) as pool:
    got = dict(pool.map(lambda i: (i, classify.lookup(int(i), classic_item, http_get)), todo))
src = {"b": 0, "w": 0, "": 0}
for i, (cs, s) in got.items():
    src[s] += 1
print(f"Found {src['b']} in Blizzard Classic data, {src['w']} on Wowhead, {src['']} in neither.")
missing_names = [(items.get(i) or [f"Item {i}"])[0] for i, (cs, s) in got.items() if not cs][:40]
print("Not found anywhere (first 40):", "; ".join(missing_names))


def after(b, info):
    cs = got.get(b, (None, ""))[0]
    if cs:
        return cs[0], cs[1] or cs[0]
    return live(b, info)


miss = [i for i, (cs, s_) in got.items() if not cs]
for ns in ("static-classic", "static", "static-forever"):
    def one(i, ns=ns):
        try:
            return i, classify.from_blizzard(api.get(f"/data/wow/item/{i}", ns)[0])
        except Exception as e:
            return i, None
    with ThreadPoolExecutor(8) as pool:
        res = dict(pool.map(one, miss))
    hit = {i: c for i, c in res.items() if c}
    for i, c in hit.items():
        got[i] = (c, 'f')
    print(f"namespace {ns}: {len(hit)} of {len(miss)} unfound items found", list(hit.items())[:6])
for i in miss[:3]:
    try:
        body, _ = http_get(classify.WOWHEAD_XML.format(i), timeout=30, retries=0)
        print("wowhead", i, body[:300])
    except Exception as e:
        print("wowhead", i, "error", repr(e))
report("AFTER: lookups + price guard, combined suffix rows", after, False, True)
