"""How liquid each item is in each house: units sold per day and sell-through.

Used by the site to weight flips by how fast the sell side moves (F3 Faction gaps,
Top flips, the flip calculator), with the same formula as the Invest strategy:

  units per day         = min(SHARE x sell-house sold per day, units listed at the buy house)
  expected profit / day = profit per unit after cut x units per day x sell-house sell-through
  illiquid              = sell-through < MIN_THROUGH or sell house sells < MIN_SOLD_DAY a day

liquidity.json: {"houses": [ids], "share", "min_through", "min_sold_day",
                 "items": {item: [[sold_per_day, sell_through | null, src] | null per house]}}
"own_hours": [hours of our own tracking in the last 7 days per house], behind every "own" average.
"recent": {"hours": [last scanned hour | null per house], "scanned": [scanned hours in the 24 up to it],
           "items": {item: [[sold that hour, sold in the 24 hours up to it] | null per house]}}
  Recorded sales, not averages: for the F3 flips table. Items with no sales in the window are left
  out (0 when the house was scanned). A house whose last scan is over RECENT_STALE hours old gets null.
src is "own" (our hourly snapshots, last 7 days) or the seed's source ("wa")
while a house has under sales_seed.OWN_MIN_HOURS of our own tracking. A cell
[null, null, "few", n] means only n < MIN_SALES sales seen: "too few sales yet",
treated as illiquid and left out of rankings.
"""
from __future__ import annotations

SHARE = 0.10          # you are one seller among many: expect a tenth of the daily volume
MIN_THROUGH = 0.5     # under half of leaving listings bought: illiquid
MIN_SOLD_DAY = 100    # under 100 units a day: illiquid
MIN_SALES = 3         # sales seen in a house (7 days) before we give a per-day figure at all
DAYS = 7
RECENT_STALE = 3      # last scanned hour older than this: no "last hour" figure for the house


def own_stats(entry: dict | None, hours: int, today: int, days: int = DAYS) -> list | None:
    """[sold per day, sell-through, "own"] from velocity rows [day, sold, value, sure, expired, cancelled, ...],
    or [None, None, "few", sales seen] when we've seen fewer than MIN_SALES sales: one sale in a few
    hours of tracking would otherwise read as several a day."""
    if not hours:
        return None
    sold = gone = 0
    for r in (entry or {}).get("v") or []:
        if r[0] > today - days:
            sold += r[1]
            gone += r[1] + r[4] + r[5]
    if not gone:
        return None
    if sold < MIN_SALES:
        return [None, None, "few", sold]
    return [round(sold * 24 / hours, 2), round(sold / gone, 3), "own"]


def recent_window(vhours: dict | None, house_ids: list[int], hour: int | None) -> tuple[list, list]:
    """Per house: the last scanned hour (None if none or stale) and how many hours were scanned in the
    24 hours up to it, from meta "vhours" [[hour, units, copper], ...]."""
    last, scanned = [], []
    for hid in house_ids:
        hrs = [r[0] for r in (vhours or {}).get(str(hid)) or []]
        top = max(hrs) if hrs else None
        if top is None or (hour is not None and top < hour - RECENT_STALE):
            last.append(None); scanned.append(0)
            continue
        last.append(top)
        scanned.append(sum(1 for h in hrs if top - 24 < h <= top))
    return last, scanned


def recent_sales(entry: dict, last: int | None) -> list | None:
    """[units sold in hour `last`, units sold in the 24 hours up to it] from "s" rows, or None."""
    if last is None:
        return None
    rows = entry.get("s") or []
    return [sum(r[1] for r in rows if r[0] == last), sum(r[1] for r in rows if last - 24 < r[0] <= last)]


def build(history: dict, coverage_hours: dict[int, int], house_ids: list[int], item_ids, today: int,
          own_min_hours: int, seed_for, vhours: dict | None = None, hour: int | None = None) -> dict:
    """seed_for(entry, own_hours) -> seed row [day, sold/day, through, expired share, avg, src] or None."""
    items: dict[str, list] = {}
    last, scanned = recent_window(vhours, house_ids, hour)
    recent: dict[str, list] = {}
    for item_id in item_ids:
        shard = history.get(int(item_id) % len(history)) if history else None
        entry = (shard or {}).get(str(item_id)) or {}
        row, any_data = [], False
        rec = [recent_sales(entry.get(str(hid)) or {}, last[i]) for i, hid in enumerate(house_ids)]
        if any(r and r[1] for r in rec):
            recent[str(item_id)] = [r if r and r[1] else None for r in rec]
        for hid in house_ids:
            e = entry.get(str(hid)) or {}
            hours = coverage_hours.get(hid, 0)
            cell = None
            sd = seed_for(e, hours) if hours < own_min_hours else None
            if sd and sd[1] is not None:
                cell = [round(sd[1], 2), sd[2], sd[5] if len(sd) > 5 else "seed"]
            else:
                cell = own_stats(e, hours, today)
            any_data = any_data or cell is not None
            row.append(cell)
        if any_data:
            items[str(item_id)] = row
    return {"houses": house_ids, "share": SHARE, "min_through": MIN_THROUGH, "min_sold_day": MIN_SOLD_DAY,
            "items": items, "own_hours": [coverage_hours.get(h, 0) for h in house_ids],
            "recent": {"hours": last, "scanned": scanned, "items": recent}}
