"""Market-wide price action by hour, for the dashboard's heatmap.

Pure function over the collector's hourly history (no network). For each house
and each of the last HEAT_HOURS hours, it takes every item that had a market
value in that hour and the hour before (with at least MIN_UNITS listed) and
stores the median hour-over-hour change. The dashboard lays these out as
hour of day x date in the viewer's own time zone.
"""
from statistics import median

HEAT_HOURS = 14 * 24
MIN_UNITS = 5    # skip thin markets, where one listing swings the price
MIN_ITEMS = 20   # an hour needs this many items moving to count


def market_heatmap(history: dict, house_ids: list[int], now_hour: int) -> dict:
    """history = {shard: {item_id: {house_id: {"h": [[hour, min, market, units], ...]}}}}

    Returns {"houses": [...], "from": first_hour, "pct": [[change per hour] per house]},
    where change is the median hour-over-hour change in tenths of a percent
    (12 = +1.2%) or None when too few items moved that hour.
    """
    start = now_hour - HEAT_HOURS + 1
    moves = [[[] for _ in range(HEAT_HOURS)] for _ in house_ids]
    for shard in history.values():
        for entry in shard.values():
            for hi, hid in enumerate(house_ids):
                hourly = (entry.get(str(hid)) or {}).get("h") or []
                prev = None
                for p in hourly:
                    if p[0] >= start and prev and prev[0] == p[0] - 1 and prev[2] > 0 \
                            and p[3] >= MIN_UNITS and prev[3] >= MIN_UNITS:
                        moves[hi][p[0] - start].append(p[2] / prev[2] - 1)
                    prev = p
    pct = [[int(round(median(m) * 1000)) if len(m) >= MIN_ITEMS else None for m in house] for house in moves]
    return {"houses": house_ids, "from": start, "pct": pct}
