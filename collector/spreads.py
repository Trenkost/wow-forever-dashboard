"""Same-house flips: buy under market in one auction house and resell in that same house.

Two kinds, per house:

under: listings priced at least MIN_GAP under the item's market value (commodities, or gear
       with a buyout). We buy the cheap layer and relist just under the next listing above it
       (the "wall"), never above market value. Profit each = relist price after the house cut
       minus the average cost of the layer.
bids:  gear auctions with a bid and little time left (SHORT under 30 min, MEDIUM 30 min to
       2 h). The next bid is taken as the current bid plus BID_STEP. Kept when that is at least
       MIN_BID_GAP under market value; profit each = market value after the cut minus that bid.

Market value is the sales-weighted value from latest.json (collect.blend_market), and an item
needs sales in the last week to count, so a lone overpriced listing can't make a fake flip.
dips:  items whose lowest buyout is 25%+ under its usual level (dips.py); buy the dip layer
       and relist at 0.90x the usual lowest buyout (the page sets the relist price).
snipes: the lowest buyout 15%+ under its 24h median low (signals.py).

Deposits are charged on the page: with sell-through t, (1 - t) / t listings expire or are
pulled before one sells, each losing its deposit, a share of the vendor price (vendor.json):
DEPOSIT_FACTION for a 24-hour listing in Horde and Alliance, DEPOSIT_NEUTRAL in Blackwater.
Suffix gear ("of the Bear") is priced per variant key "<item>:<bonus>" where we have one.
"""

import math

MIN_GAP = 0.15        # listings this far under market value make a layer worth buying
MIN_MARGIN = 0.05     # each bought level must still clear 5% profit over its price
MIN_BID_GAP = 0.20    # next bid must be this far under market value
BID_STEP = 0.05       # assumed minimum raise over the current bid
BID_BUCKETS = {"SHORT": 0, "MEDIUM": 1}   # time left worth bidding on (LONG = 2, VERY_LONG = 3)
MAX_LEVELS = 40       # price levels considered per item
KEEP = 300            # rows kept per house and kind
# 24-hour deposit as a share of the vendor sell price: 60% in faction houses (2.5% an hour,
# Wowhead's Classic auction house guide); 300% in neutral houses per the same guide, not
# confirmed in Forever.
DEPOSIT_FACTION = 0.60
DEPOSIT_NEUTRAL = 3.00


def _key(a: dict):
    item = a.get("item") or {}
    iid = item.get("id")
    if iid is None:
        return None, None
    bonus = item.get("bonus_lists") or []
    base = int(iid)
    return (f"{base}:{int(bonus[0])}" if len(bonus) == 1 else base), base


def _ref(stats: dict, vstats: dict, key, base):
    """Market value with sales behind it, or None."""
    s = (vstats or {}).get(key) if isinstance(key, str) else None
    if s is None:
        s = stats.get(base)
        key = base
    if not s or len(s) < 8 or not s[7] or s[1] <= 0:
        return None, key
    return s[1], key


def best_layer(levels: list[list[int]], ref: int, cut: float):
    """Pick the cheap layer to buy from price levels [[price, units, listings], ...] (cheapest first).

    Returns [units, avg_cost, relist, profit_each, listings] or None. Tries every prefix of the
    levels under market by MIN_GAP: the relist price is just under the first level not bought,
    capped at market value, and the prefix with the most total profit wins.
    """
    under = [lv for lv in levels[:MAX_LEVELS] if lv[0] <= ref * (1 - MIN_GAP)]
    best = None
    units = cost = listings = 0
    for k, (price, u, n) in enumerate(under):
        units += u
        cost += price * u
        listings += n
        wall = levels[k + 1][0] if k + 1 < len(levels) else None
        relist = min(ref, wall - 1) if wall else ref
        net = relist * (1 - cut)
        if price * (1 + MIN_MARGIN) > net:
            continue
        avg = cost / units
        profit = net - avg
        if profit > 0 and (best is None or profit * units > best[3] * best[0]):
            best = [units, int(round(avg)), int(relist), int(round(profit)), listings]
    return best


def house(auctions: list[dict], stats: dict, vstats: dict | None, cut: float) -> dict:
    """{"under": [[key, units, avg_cost, relist, profit_each, listings, commodity], ...],
        "bids":  [[key, next_bid, buyout_or_0, market, profit_each, bucket, qty], ...]}"""
    levels: dict = {}
    commodity: dict = {}
    bids = []
    for a in auctions:
        key, base = _key(a)
        if key is None:
            continue
        qty = max(int(a.get("quantity") or 1), 1)
        if a.get("unit_price"):
            price = int(a["unit_price"])
            ckey = base  # commodities never carry a suffix
            commodity[ckey] = 1
        else:
            ckey = key
            price = int(round(a["buyout"] / qty)) if a.get("buyout") else None
            bid = a.get("bid")
            bucket = BID_BUCKETS.get(a.get("time_left"))
            if bid and bucket is not None:
                ref, rkey = _ref(stats, vstats, key, base)
                nxt = int(math.ceil(int(bid) * (1 + BID_STEP) / qty))
                if ref and rkey == key and nxt <= ref * (1 - MIN_BID_GAP) and (price is None or price > nxt):
                    profit = int(round(ref * (1 - cut) - nxt))
                    if profit > 0:
                        bids.append([rkey, nxt, price or 0, int(ref), profit, bucket, qty])
        if price:
            lv = levels.setdefault(ckey, {}).setdefault(price, [0, 0])
            lv[0] += qty
            lv[1] += 1
    under = []
    for key, by_price in levels.items():
        base = int(str(key).split(":")[0])
        ref, rkey = _ref(stats, vstats, key, base)
        if not ref or rkey != key:   # a suffix item without its own market value: skip
            continue
        lad = [[p, u, n] for p, (u, n) in sorted(by_price.items())]
        got = best_layer(lad, ref, cut)
        if got:
            under.append([key, *got, commodity.get(key, 0)])
    under.sort(key=lambda r: -r[1] * r[4])
    bids.sort(key=lambda r: -r[4] * r[6])
    return {"under": under[:KEEP], "bids": bids[:KEEP]}


def build(by_house: dict, house_ids: list[int], hour: int, dips: dict | None = None,
          snipes: dict | None = None) -> dict:
    items = {}
    for h in house_ids:
        d = by_house.get(h)
        if d is not None and dips:
            d = {**d, "dips": dips.get(h) or []}
        if d is not None and snipes:
            d = {**d, "snipes": snipes.get(h) or []}   # signals.py: lone snipes and whole-book dips
        items[str(h)] = d
    return {"houses": house_ids, "hour": hour, "min_gap": MIN_GAP, "min_bid_gap": MIN_BID_GAP,
            "bid_step": BID_STEP, "deposit": {"faction": DEPOSIT_FACTION, "neutral": DEPOSIT_NEUTRAL},
            "items": items}
