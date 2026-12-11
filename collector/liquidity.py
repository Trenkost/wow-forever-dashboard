"""How liquid each item is in each house: units sold per day and sell-through.

Used by the site to weight flips by how fast the sell side moves (F2 Faction gaps,
Top flips, the flip calculator), with the same formula as the Invest strategy:

  units per day         = min(SHARE x sell-house sold per day, units listed at the buy house)
  expected profit / day = profit per unit after cut x units per day x sell-house sell-through
  illiquid              = sell-through < MIN_THROUGH or sell house sells < MIN_SOLD_DAY a day

liquidity.json: {"houses": [ids], "share", "min_through", "min_sold_day",
                 "items": {item: [[sold_per_day, sell_through | null, src] | null per house]}}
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


def build(history: dict, coverage_hours: dict[int, int], house_ids: list[int], item_ids, today: int,
          own_min_hours: int, seed_for) -> dict:
    """seed_for(entry, own_hours) -> seed row [day, sold/day, through, expired share, avg, src] or None."""
    items: dict[str, list] = {}
    for item_id in item_ids:
        shard = history.get(int(item_id) % len(history)) if history else None
        entry = (shard or {}).get(str(item_id)) or {}
        row, any_data = [], False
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
            "items": items}
