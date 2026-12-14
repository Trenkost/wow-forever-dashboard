"""Market-wide price action by hour, for the dashboard's heatmap.

Pure function over the collector's hourly history (no network). For each house
and each of the last HEAT_HOURS hours, it takes every item that had a market
value in that hour and the hour before (with at least MIN_UNITS listed) and
stores the typical hour-over-hour change. The dashboard lays these out as
hour of day x date in the viewer's own time zone.

The figure is a trimmed mean, not a median: in a typical hour more than half
of items don't move at all, so the median was 0 almost every hour and the
chart looked blank. Dropping the top and bottom TRIM of moves keeps one
item's spike from setting the hour while still showing the market's drift.
"""
HEAT_HOURS = 14 * 24
MIN_UNITS = 5    # skip thin markets, where one listing swings the price
MIN_ITEMS = 20   # an hour needs this many items moving to count
TRIM = 0.1       # share of moves dropped from each end before averaging
SPIKE = 0.01     # a market-wide jump this big that reverses the next hour is a bad snapshot
UNIT = 10000     # stored as hundredths of a percent (12 = +0.12%)


def trimmed_mean(moves: list[float]) -> float:
    moves = sorted(moves)
    cut = int(len(moves) * TRIM)
    kept = moves[cut:len(moves) - cut]
    return sum(kept) / len(kept)


def drop_glitches(row: list) -> list:
    """Blank out an hour pair where the whole market jumps SPIKE or more and comes straight back.

    Real market-wide moves are a few tenths of a percent an hour. A jump and an equal
    reversal the next hour is a scan that was overwritten or partly restored (12/13,
    2 PM Central): it would otherwise set the color scale and the Avg row.
    """
    row = list(row)
    for i in range(len(row) - 1):
        a, b = row[i], row[i + 1]
        if a is not None and b is not None and abs(a) >= SPIKE and abs(b) >= SPIKE \
                and (a > 0) != (b > 0) and abs(a + b) <= max(abs(a), abs(b)) / 2:
            row[i] = row[i + 1] = None
    return row


def market_heatmap(history: dict, house_ids: list[int], now_hour: int) -> dict:
    """history = {shard: {item_id: {house_id: {"h": [[hour, min, market, units], ...]}}}}

    Returns {"houses": [...], "from": first_hour, "unit": UNIT, "pct": [[change per hour] per house]},
    where change is the trimmed mean hour-over-hour change in hundredths of a
    percent (12 = +0.12%; divide by "unit") or None when too few items had
    both hours.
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
    pct = [drop_glitches([trimmed_mean(m) if len(m) >= MIN_ITEMS else None for m in house]) for house in moves]
    pct = [[None if v is None else int(round(v * UNIT)) for v in house] for house in pct]
    return {"houses": house_ids, "from": start, "unit": UNIT, "pct": pct}
