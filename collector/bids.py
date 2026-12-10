"""Current bids on gear auctions, per item and house.

In Blizzard's auction data a non-commodity listing (weapons, armor and other gear) can carry
"bid": the current bid on that seller's auction, or its starting bid if nobody has bid yet (the
API doesn't say which). Commodities (herbs, cloth, potions...) are buyout-only, and there are no
standing buy orders. So a "bid" here is always a bid on one auction, alongside its buyout.

Stored in each history entry (per house):
  "b":  current bids, highest first: [[bid each, qty, buyout each or 0, time-left bucket], ...]
  "bh": hourly bid history: [[hour, highest bid each, median bid each, auctions with a bid, units], ...]
Time-left buckets: 0 SHORT (<30 min), 1 MEDIUM (30 min-2 h), 2 LONG (2-12 h), 3 VERY_LONG (12-48 h).
"""

BUCKETS = {"SHORT": 0, "MEDIUM": 1, "LONG": 2, "VERY_LONG": 3}
KEEP = 25                 # current bids kept per item and house
KEEP_HOURS = 14 * 24      # hourly bid points kept


def house(auctions: list[dict], key_of=None) -> dict:
    """{item key: [[bid each, qty, buyout each or 0, bucket], ...]} highest bid first.

    key_of(auction) gives the item key (default: the base item id); returning None skips the auction.
    """
    out: dict = {}
    for a in auctions:
        if a.get("unit_price") or not a.get("bid"):
            continue
        if key_of is not None:
            key = key_of(a)
        else:
            iid = (a.get("item") or {}).get("id")
            key = None if iid is None else (iid if isinstance(iid, str) else int(iid))
        if key is None:
            continue
        qty = max(int(a.get("quantity") or 1), 1)
        buyout = int(round(a["buyout"] / qty)) if a.get("buyout") else 0
        out.setdefault(key, []).append([int(round(a["bid"] / qty)), qty, buyout, BUCKETS.get(a.get("time_left"), 2)])
    for rows in out.values():
        rows.sort(key=lambda r: (-r[0], r[3]))
    return out


def point(hour: int, rows: list[list[int]]) -> list[int]:
    """One hourly history point from an item's current bids."""
    bids = sorted(r[0] for r in rows)
    n = len(bids)
    median = bids[n // 2] if n % 2 else (bids[n // 2 - 1] + bids[n // 2]) // 2
    return [hour, bids[-1], median, n, sum(r[1] for r in rows)]


def store(history: dict, by_house: dict, hour: int, shard_of, keep_hours: int = KEEP_HOURS) -> None:
    """Replace every entry's current bids for the scanned houses and add this hour's bid point."""
    houses = {str(h) for h in by_house}
    for shard in history.values():
        for entry in shard.values():
            for hid in houses:
                e = entry.get(hid)
                if e:
                    e.pop("b", None)
                    if e.get("bh"):
                        e["bh"] = [p for p in e["bh"] if p[0] > hour - keep_hours]
                        if not e["bh"]:
                            del e["bh"]
    for hid, items in by_house.items():
        for key, rows in (items or {}).items():
            e = history[shard_of(key)].setdefault(str(key), {}).setdefault(str(hid), {})
            e["b"] = rows[:KEEP]
            bh = e.setdefault("bh", [])
            p = point(hour, rows)
            if bh and bh[-1][0] == hour:
                bh[-1] = p
            elif not bh or bh[-1][0] < hour:
                bh.append(p)
