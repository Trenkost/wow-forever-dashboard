"""Dips for the F3 Flips tab: an item whose lowest buyout is well under its usual level.

Backtested on Umbral Market's daily prices for all three houses (Nov 10 to Dec 11 2026):
a lowest buyout 25%+ under its 7-day median, with 50+ units listed, was back up within
3 days two times in three (median +33% relisting at the then-lowest buyout after the cut).
Deposits lost on listings that don't sell are charged on the page, from the item's
sell-through and vendor price (vendor.py), the same way for every kind of flip.

The hourly backtest (Nov 13 to Dec 12, flip-backtest-hourly-v2.md) relisted at 0.90x usual and found
a dip's first day the better entry: consumables, recipes and quest items under 1g won 67-69% at
+19% to +23% median in Horde and Alliance, against 57-61% once the dip had lasted a day.

Per house: [[key, units, avg_cost, usual, off, listings, first], ...]
  usual     median of the daily lowest buyouts over the 7 days before today (a day's lowest
            buyout is the average of its hourly lows; daily points carry their own)
  units     units listed now at or under usual x (1 + DIP): the dip layer, cheapest first
  avg_cost  their average price;  off = cheapest now / usual - 1
  first     1 when yesterday's lowest buyout was not yet 25% under usual (day one of the dip)
"""
from __future__ import annotations

from statistics import median

DIP = -0.25          # cheapest at least 25% under usual
MIN_QTY = 50         # average units listed over the week
MIN_DAYS = 4         # days of lows behind "usual"
KEEP = 300           # rows kept per house


def usual_low(entry: dict, today: int) -> int | None:
    days: dict[int, list[int]] = {}
    for d in entry.get("d") or []:
        if d[1] > 0 and today - 7 <= d[0] < today:
            days[d[0]] = [d[1]]
    by_day: dict[int, list[int]] = {}
    for h in entry.get("h") or []:
        if h[1] > 0 and today - 7 <= h[0] // 24 < today:
            by_day.setdefault(h[0] // 24, []).append(h[1])
    days.update(by_day)  # our own hourly scans beat a rollup or backfill for the same day
    lows = [sum(v) / len(v) for v in days.values()]
    return int(round(median(lows))) if len(lows) >= MIN_DAYS else None


def week_qty(entry: dict, today: int) -> float:
    q = [d[3] for d in entry.get("d") or [] if today - 7 <= d[0] <= today]
    q += [h[3] for h in entry.get("h") or [] if h[0] // 24 >= today - 7]
    return sum(q) / len(q) if q else 0


def day_low(entry: dict, day: int) -> float | None:
    """A day's lowest buyout: the average of our hourly lows, else its daily point."""
    lows = [h[1] for h in entry.get("h") or [] if h[1] > 0 and h[0] // 24 == day]
    if lows:
        return sum(lows) / len(lows)
    return next((d[1] for d in entry.get("d") or [] if d[0] == day and d[1] > 0), None)


def item_dip(entry: dict, today: int) -> list | None:
    """[units, avg_cost, usual, off, listings, first] or None, from one item-house history entry
    with its current price levels in entry["l"] ([[price, units, listings], ...])."""
    levels = entry.get("l") or []
    if not levels or week_qty(entry, today) < MIN_QTY:
        return None
    usual = usual_low(entry, today)
    if not usual:
        return None
    off = levels[0][0] / usual - 1
    if off > DIP:
        return None
    units = cost = listings = 0
    for p, u, n, *_ in levels:
        if p > usual * (1 + DIP):
            break
        units += u
        cost += p * u
        listings += n
    prev = day_low(entry, today - 1)
    first = 1 if prev is None or prev > usual * (1 + DIP) else 0
    return [units, int(round(cost / units)), usual, round(off, 3), listings, first]


def build(history: dict, house_ids: list[int], today: int) -> dict[int, list]:
    out: dict[int, list] = {h: [] for h in house_ids}
    for shard in history.values():
        for key, entry in shard.items():
            if not key.isdigit():
                continue
            for h in house_ids:
                e = entry.get(str(h))
                d = item_dip(e, today) if e else None
                if d:
                    out[h].append([int(key), *d])
    for h in out:
        out[h].sort(key=lambda r: -(r[3] - r[2]) * r[1])  # gold under usual, biggest first
        out[h] = out[h][:KEEP]
    return out
