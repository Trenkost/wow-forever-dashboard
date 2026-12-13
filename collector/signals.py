"""Backtested flip signals: lone-listing snipes for F3, and each house's 24h median low for F4.

Backtest on the hourly pull, Nov 13 to Dec 12 2026 (flip-backtest-hourly-v2.md and
cross-house-backtest.md in the project files):

snipe  the lowest buyout is 15%+ under its 24h median low (median of the hourly lows in the
       24 hours before this scan). "Lone" when the rest of the cheap end is still near normal:
       the 10th-percentile unit price is 0.92x+ the median. Lone snipes relisted at 0.95x the
       median (0.90x when 25%+ under) made money 85-89% of the time in Horde and Alliance,
       +13% to +24% median, in about 3 hours. When the whole bottom fell ("book") they won
       about 70% but big losers cancelled the gains. Blackwater and gear broke even or lost;
       the page grades those.
refs   [24h median low, 10th-percentile unit price] per item and house, for F4's "Why open":
       each side of a gap measured against its own 24h median.

Per house, snipes: [[key, units, avg_cost, median, relist, lone, listings], ...]
  units/avg_cost  the listings at or under 0.85x the median, cheapest first
  relist          0.95x the median, 0.90x when the lowest is 25%+ under it
  lone            1 when the 10th-percentile price is 0.92x+ the median, else 0
"""
from __future__ import annotations

from statistics import median

GAP = 0.15           # lowest at least 15% under the 24h median
DEEP = 0.25          # 25%+ under: relist lower
LONE = 0.92          # 10th percentile at least this share of the median
RELIST = 0.95
RELIST_DEEP = 0.90
MIN_POINTS = 16      # hourly lows in the last 24 hours behind a median
MIN_QTY = 20         # average units listed over those hours
MIN_PRICE = 100      # 1s: below this, copper steps swamp the percentages
KEEP = 300           # snipe rows kept per house


def med24(entry: dict, hour: int) -> int | None:
    """Median of the hourly lowest buyouts in the 24 hours before `hour` (this scan left out)."""
    lows = [h[1] for h in entry.get("h") or [] if hour - 24 <= h[0] < hour and h[1] > 0]
    return int(round(median(lows))) if len(lows) >= MIN_POINTS else None


def qty24(entry: dict, hour: int) -> float:
    q = [h[3] for h in entry.get("h") or [] if hour - 24 <= h[0] < hour]
    return sum(q) / len(q) if q else 0


def p10(levels: list) -> int | None:
    """Unit price at the 10th percentile of the units in the stored price levels."""
    total = sum(lv[1] for lv in levels)
    if not total:
        return None
    acc = 0
    for lv in levels:
        acc += lv[1]
        if acc >= total * 0.1:
            return lv[0]
    return levels[-1][0]


def item_snipe(entry: dict, hour: int) -> list | None:
    """[units, avg_cost, median, relist, lone, listings] or None."""
    levels = entry.get("l") or []
    if not levels:
        return None
    m = med24(entry, hour)
    if not m or m < MIN_PRICE or qty24(entry, hour) < MIN_QTY:
        return None
    low = levels[0][0]
    if low > m * (1 - GAP):
        return None
    units = cost = listings = 0
    for p, u, n, *_ in levels:
        if p > m * (1 - GAP):
            break
        units += u
        cost += p * u
        listings += n
    tenth = p10(levels)
    lone = 1 if tenth is not None and tenth >= m * LONE else 0
    relist = int(round(m * (RELIST_DEEP if low <= m * (1 - DEEP) else RELIST)))
    return [units, int(round(cost / units)), m, relist, lone, listings]


def build(history: dict, house_ids: list[int], hour: int) -> dict:
    """{"snipes": {house id: rows}, "refs": {item: [[median, p10] or None per house]}}"""
    snipes: dict[int, list] = {h: [] for h in house_ids}
    refs: dict[str, list] = {}
    for shard in history.values():
        for key, entry in shard.items():
            if not key.isdigit():
                continue
            row, any_ref = [], False
            for h in house_ids:
                e = entry.get(str(h))
                if not e:
                    row.append(None)
                    continue
                m = med24(e, hour)
                tenth = p10(e.get("l") or [])
                row.append([m, tenth] if m and tenth else None)
                any_ref = any_ref or bool(m and tenth)
                s = item_snipe(e, hour)
                if s:
                    snipes[h].append([int(key), *s])
            if any_ref:
                refs[key] = row
    for h in snipes:
        snipes[h].sort(key=lambda r: (-r[5], -(r[3] - r[2]) * r[1]))   # lone first, then gold under the median
        snipes[h] = snipes[h][:KEEP]
    return {"snipes": snipes, "refs": refs}
