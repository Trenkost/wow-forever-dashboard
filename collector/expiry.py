"""Expiries and price: what listings running out do to the lowest buyout, and which times
of the week a price at the floor goes unsold.

Two parts.

1. Expiring soon (this file, stored as "e" in each item's house entry, replaced every run).
   Blizzard gives each listing a time-left bucket: SHORT (under 30 min), MEDIUM (30 min to
   2 h), LONG (2 to 12 h), VERY_LONG (over 12 h). So from one snapshot we know which of the
   cheapest listings will be gone within 2 and 12 hours unless someone buys them, and what the
   cheapest listing left after that is. In the 3 days of hourly scans up to Dec 16 2026, about
   1 in 4 rises of 5%+ in an item's lowest buyout came in an hour when mostly expiries, not
   sales, removed the cheap listings, and those rises held about as well as sales-driven ones
   (72% still had half the rise 3 hours later, 57% after 12 hours).

   "e": [after_2h, units_2h, after_12h, units_12h]
     after_*: the lowest buyout once every listing expiring within that time is gone (0 if
              nothing would be left); units_*: units listed under that price that expire in time.
   Only kept when one of the two would lift the lowest buyout by LIFT_MIN or more.

2. Expiries at the floor (velocity.diff(floor_out=...), kept on the hourly "x" rows):
   [hour, expired, cancelled, floor_units, floor_avg_price, floor_hours_up]. A listing priced at
   or under the cheapest 15% of the item's units that still ran out says nobody wanted it at
   that price for the whole time it was up, so the site (site/app.js, "Expiry timing") spreads
   each such unit over the hours it was up and compares it with the units sold in those hours,
   by hour of the week. The hour a listing expires on its own mostly echoes when it was posted
   (expiries peak 4 PM to 1 AM Central, as posting does), which is why the whole stretch counts.
   Recorded from Dec 16 2026; the "s" rows also carry the copper paid from then on.
"""

from __future__ import annotations

LIFT_MIN = 0.05     # keep the forecast only when it lifts the lowest buyout 5%+
BUCKETS = {"SHORT": 0, "MEDIUM": 1, "LONG": 2, "VERY_LONG": 3}


def _price(a: dict) -> int | None:
    qty = max(int(a.get("quantity") or 1), 1)
    if a.get("unit_price"):
        return int(a["unit_price"])
    if a.get("buyout"):
        return int(round(a["buyout"] / qty))
    return None


def soon(auctions: list[dict], key=None) -> dict:
    """{item: [after_2h, units_2h, after_12h, units_12h]} for items whose lowest buyout would
    rise LIFT_MIN or more once the listings about to expire are gone.
    key: maps a listing to its item key (default: the item id), e.g. a suffix-variant key."""
    by: dict = {}
    for a in auctions:
        item = key(a) if key else (a.get("item") or {}).get("id")
        if item is None:
            continue
        price = _price(a)
        if price is None:
            continue
        qty = max(int(a.get("quantity") or 1), 1)
        b = BUCKETS.get(a.get("time_left"), 2)
        by.setdefault(item, []).append((price, qty, b))
    out = {}
    for item, rows in by.items():
        low = min(p for p, _, _ in rows)
        res = []
        for last in (1, 2):   # buckets gone within 2 h (SHORT, MEDIUM), within 12 h (+ LONG)
            left = [p for p, _, b in rows if b > last]
            after = min(left) if left else 0
            units = sum(q for p, q, b in rows if b <= last and (not after or p < after))
            res += [after, units]
        lifts = [a for a in (res[0], res[2]) if a == 0 or a >= low * (1 + LIFT_MIN)]
        if lifts and (res[1] or res[3]):
            out[item] = res
    return out


def store(history: dict, by_house: dict, shard_of) -> None:
    """Put each house's forecast in its items' entries as "e", dropping last run's."""
    for shard in history.values():
        for entry in shard.values():
            for hid in by_house:
                e = entry.get(str(hid))
                if e:
                    e.pop("e", None)
    for hid, items in by_house.items():
        for item, row in items.items():
            entry = history[shard_of(item)].get(str(item))
            if entry is None or str(hid) not in entry:
                continue   # only items the run already keeps
            entry[str(hid)]["e"] = row
