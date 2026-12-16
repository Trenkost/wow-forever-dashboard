"""Item velocity from consecutive hourly auction snapshots.

Blizzard's auction data has no sales. What it does have: every listing keeps
the same auction id for its whole life, its price never changes, and a
commodity listing's quantity drops when part of it is bought. Comparing one
hourly snapshot with the next therefore tells us which listings were added,
which shrank, and which vanished. A vanished listing is classified using the
last time-left bucket we saw and its price:

  SHORT or MEDIUM left       -> expired (it could have run out; never counted as sold)
  commodity, LONG/VERY_LONG  -> sold if priced at or below the cheapest listing of
                                that item still up (the house fills cheapest first)
                                and within 3x the price at the cheapest 15% of units
                                in the previous snapshot, otherwise cancelled
  gear, LONG/VERY_LONG       -> cancelled if a cheaper listing of the same item just
                                appeared (a repost); otherwise sold if priced within
                                3x the item's median, else cancelled

Volume is therefore a floor. Checked against two real snapshots on Dec 10 2026.

Per item and house we keep one row per UTC day in the history files:
  [day, sold, value, sure, expired, cancelled, added, *sell_hist, *cut_hist]
  sold/sure/expired/cancelled/added are units; value is copper paid for sold units;
  sure = units sold for certain (a commodity stack that shrank).
  sell_hist (6): sold listings by hours from first seen to sold.
  cut_hist (7): listings that were the cheapest when posted, by hours until a
                cheaper listing appeared; last bucket = left without being undercut.

Hourly sales, for the item window's sales heat map (hour of day x date): each
item and house also keeps "s": [[hour, units sold], ...] for the hours it sold
anything, over the last SALES_KEEP_HOURS. Only one-hour diffs are stored, and
meta.json's "vhours" lists, per house, every such hour with the house's totals
([hour, units sold, copper paid]), so an hour with no row for an item means
"scanned, none sold" and an hour missing from vhours means "not scanned".
`hour` is the snapshot's hour: sales between the previous scan (~HH-1:30 UTC)
and this one (~HH:30).

Hourly expiries, for the item chart's "Left the AH" pane: likewise "x":
[[hour, units expired, units cancelled], ...] for the one-hour diffs where any
listing of the item expired or was cancelled, kept as long as "s". meta.json's
"xsince" is the first hour these were recorded: an hour from then on that is in
vhours but has no "x" row means "scanned, none expired or cancelled".

From Dec 16 2026 (meta.json "fxsince") both carry more, for the flip backtests
(tools/flip_fills.py): "s" rows are [hour, units sold, copper paid], and an "x" row
for an hour when listings at the floor ran out unsold gets three more fields,
[hour, expired, cancelled, floor units, their average price, average hours up or -1].
"At the floor" = priced at or under the cheapest 15% of the item's units the hour
before. Those are listings a buyer would have reached first and still didn't take:
when units leave the book that way, it's not a fill at that price.
"""

from __future__ import annotations

import gzip
import json
from email.utils import parsedate_to_datetime
from pathlib import Path

BUCKETS = {"SHORT": 0, "MEDIUM": 1, "LONG": 2, "VERY_LONG": 3}
HIST_EDGES = [1, 3, 6, 12, 24]          # hour buckets: <=1, <=3, <=6, <=12, <=24, >24
N_SELL, N_CUT = 6, 7
ROW_LEN = 7 + N_SELL + N_CUT
KEEP_DAYS = 8
SALES_KEEP_HOURS = 14 * 24               # hourly sales rows ("s") and meta "vhours"
MAX_GAP_HOURS = 2                        # only diff snapshots at most this far apart
GEAR_PRICE_CAP = 3                       # gear "sale" must be within 3x the item median
FLOOR_SHARE = 0.15                       # commodity "sale" must be within 3x the price at the
                                         # cheapest 15% of units last hour

# listing state: [item, unit_price, qty, bucket, commodity, first_seen_hour, watch]
# first_seen_hour = -1 when unknown; watch = 1 while a listing that was the cheapest
# at posting has not yet been undercut.


def snapshot_hour(last_modified: str | None, fallback: int) -> int:
    try:
        return int(parsedate_to_datetime(last_modified).timestamp()) // 3600
    except (TypeError, ValueError):
        return fallback


def compact(auctions: list[dict]) -> dict[int, list]:
    """Raw listings -> {auction_id: [item, unit_price, qty, bucket, commodity]}."""
    out = {}
    for a in auctions:
        item = (a.get("item") or {}).get("id")
        aid = a.get("id")
        if item is None or aid is None:
            continue
        qty = max(int(a.get("quantity") or 1), 1)
        if a.get("unit_price"):
            price, comm = int(a["unit_price"]), 1
        elif a.get("buyout"):
            price, comm = int(round(a["buyout"] / qty)), 0
        else:
            continue  # bid-only: no price to reason about
        key = item if isinstance(item, str) else int(item)  # str: a suffix variant key
        out[int(aid)] = [key, price, qty, BUCKETS.get(a.get("time_left"), 2), comm]
    return out


def hist_index(hours: int) -> int:
    for i, edge in enumerate(HIST_EDGES):
        if hours <= edge:
            return i
    return len(HIST_EDGES)


def _unit_floor(rows: list[tuple[int, int]], share: float = FLOOR_SHARE) -> int:
    """Price of the unit at the cheapest `share` of units listed: a low price one
    1-copper troll stack can't drag down, unlike the minimum."""
    rows = sorted(rows)
    want = max(1, sum(q for _, q in rows) * share)
    seen = 0
    for price, qty in rows:
        seen += qty
        if seen >= want:
            return price
    return rows[-1][0]


def _median(values: list[int]) -> int:
    values = sorted(values)
    return values[len(values) // 2]


def diff(prev: dict[int, list] | None, cur: dict[int, list], hour: int,
         floor_out: dict | None = None) -> tuple[dict[int, list], dict[int, list]]:
    """Compare two snapshots of one house.

    prev: listing state from the previous snapshot, or None when there is no usable
          previous snapshot (first run, cache lost, or a gap of more than MAX_GAP_HOURS).
    cur:  compact() of the new snapshot.
    floor_out: if given, filled with expiries at the floor, per item:
          [units, copper, units with a known posting hour, unit-hours they were up].
          "At the floor" = priced at or under the cheapest 15% of the item's units last hour:
          among the cheapest listings, and still nobody bought it while it was up.
    Returns (new listing state, flows {item: row without the day column}).
    """
    cheapest: dict[int, int] = {}
    for item, price, *_ in cur.values():
        if price < cheapest.get(item, price + 1):
            cheapest[item] = price

    if prev is None:
        state = {aid: [r[0], r[1], r[2], r[3], r[4], -1, 0] for aid, r in cur.items()}
        return state, {}

    flows: dict[int, list] = {}

    def row(item: int) -> list:
        r = flows.get(item)
        if r is None:
            r = flows[item] = [0] * (ROW_LEN - 1)
        return r

    state: dict[int, list] = {}
    added_min: dict[int, int] = {}
    kept_min: dict[int, int] = {}
    for aid, (item, price, qty, bucket, comm) in cur.items():
        old = prev.get(aid)
        if old is None:
            row(item)[5] += qty                                   # added
            watch = 1 if price <= cheapest[item] else 0
            state[aid] = [item, price, qty, bucket, comm, hour, watch]
            if price < added_min.get(item, price + 1):
                added_min[item] = price
        else:
            state[aid] = [item, price, qty, bucket, comm, old[5], old[6]]
            if price < kept_min.get(item, price + 1):
                kept_min[item] = price
            drop = old[2] - qty
            if comm and drop > 0:                                 # partly bought: certain
                r = row(item)
                r[0] += drop
                r[1] += drop * price
                r[2] += drop

    # Prices per item in the previous snapshot, for the price sanity check.
    medians: dict[int, list[int]] = {}
    units: dict[int, list[tuple[int, int]]] = {}
    for aid, old in prev.items():
        medians.setdefault(old[0], []).append(old[1])
        units.setdefault(old[0], []).append((old[1], old[2]))
    floors: dict[int, int] = {}  # computed on first use: only items with a vanished commodity need it

    for aid, old in prev.items():
        if aid in cur:
            continue
        item, price, qty, bucket, comm, first, watch = old
        r = row(item)
        if watch:
            r[6 + N_SELL + N_CUT - 1] += 1                        # left without being undercut
        if bucket <= 1:
            r[3] += qty                                           # expired
            if floor_out is not None:
                if item not in floors:
                    floors[item] = _unit_floor(units[item])
                if price <= floors[item]:
                    f = floor_out.setdefault(item, [0, 0, 0, 0])
                    f[0] += qty
                    f[1] += qty * price
                    if 0 <= first < hour:
                        f[2] += qty
                        f[3] += qty * (hour - first)
            continue
        if comm and item in kept_min:
            # Cheapest survivor first, then a cap: a stack priced far above where the item
            # traded last hour wasn't bought. Without it, a seller pulling expensive stacks in
            # the same hour the whole cheap end was reposted counted as a sale (Mote of Magic,
            # Alliance, Dec 10 2026: 10,668 units "sold" at 25s with the item listed at 5c).
            if item not in floors:
                floors[item] = _unit_floor(units[item])
            sold = price <= kept_min[item] and price <= GEAR_PRICE_CAP * floors[item]
        elif comm:
            # Nothing of this item is left to compare with: treat it like gear, so a lone
            # troll-priced listing that gets pulled isn't counted as a huge sale.
            sold = price <= GEAR_PRICE_CAP * _median(medians[item])
        elif price > added_min.get(item, price):
            sold = False                                          # cheaper repost appeared
        else:
            sold = price <= GEAR_PRICE_CAP * _median(medians.get(item, [price]))
        if sold:
            r[0] += qty
            r[1] += qty * price
            if first >= 0:
                r[6 + hist_index(hour - first)] += 1
        else:
            r[4] += qty                                           # cancelled

    # Undercuts: a listing that was cheapest when posted, now beaten by a newer one.
    for aid, s in state.items():
        if s[6] and s[5] >= 0 and s[5] < hour and s[1] > added_min.get(s[0], s[1]):
            row(s[0])[6 + N_SELL + hist_index(hour - s[5])] += 1
            s[6] = 0
    return state, flows


def merge_rows(entry: dict, day: int, flow: list) -> None:
    """Add one hour's flow for an item to its daily rows in a house history entry."""
    rows = entry.setdefault("v", [])
    if rows and rows[-1][0] == day:
        last = rows[-1]
        for i, v in enumerate(flow):
            last[i + 1] += v
    else:
        rows.append([day] + list(flow))
    while rows and rows[0][0] <= day - KEEP_DAYS:
        rows.pop(0)


def merge_hourly(entry: dict, hour: int, sold: int, expired: int = 0, cancelled: int = 0,
                 value: int | None = None, floor: list | None = None) -> None:
    """Record one scanned hour's units sold ("s" rows) and units expired and cancelled ("x" rows)
    for an item. Hours with none are left out.

    value: copper paid for the units sold, kept as the s row's third field (from Dec 16 2026).
    floor: expiries at the floor that hour, from diff(floor_out=...): [units, copper, units with
    a known posting hour, unit-hours up]. Kept on the x row as three more fields: units, average
    price, and average hours those listings were up (-1 if unknown)."""
    xvals = [expired, cancelled]
    if floor and floor[0] > 0:
        xvals += [floor[0], int(round(floor[1] / floor[0])),
                  int(round(floor[3] / floor[2])) if floor[2] else -1]
    svals = [sold] if value is None or not sold else [sold, value]
    for key, vals in (("s", svals), ("x", xvals)):
        if not any(v > 0 for v in vals):
            continue
        rows = entry.setdefault(key, [])
        if rows and rows[-1][0] == hour:
            rows[-1][1:] = vals
        elif not rows or rows[-1][0] < hour:
            rows.append([hour] + vals)
    prune_hourly(entry, hour)


def prune_hourly(entry: dict, hour: int) -> None:
    for key in ("s", "x"):
        rows = entry.get(key)
        while rows and rows[0][0] <= hour - SALES_KEEP_HOURS:
            rows.pop(0)
        if rows is not None and not rows:
            del entry[key]


def add_hour(hours: dict, house: int, hour: int, flows: dict[int, list]) -> None:
    """A one-hour diff for a house: {house: [[hour, units_sold, value], ...]} (meta "vhours")."""
    rows = hours.setdefault(str(house), [])
    row = [hour, sum(f[0] for f in flows.values()), sum(f[1] for f in flows.values())]
    if rows and rows[-1][0] == hour:
        rows[-1] = row
    elif not rows or rows[-1][0] < hour:
        rows.append(row)
    while rows and rows[0][0] <= hour - SALES_KEEP_HOURS:
        rows.pop(0)


def prune_rows(entry: dict, day: int) -> None:
    rows = entry.get("v")
    while rows and rows[0][0] <= day - KEEP_DAYS:
        rows.pop(0)
    if rows is not None and not rows:
        del entry["v"]


def add_coverage(coverage: dict, house: int, day: int) -> None:
    """Count diffed hours per house and day: {house: [[day, hours], ...]}."""
    rows = coverage.setdefault(str(house), [])
    if rows and rows[-1][0] == day:
        rows[-1][1] += 1
    else:
        rows.append([day, 1])
    while rows and rows[0][0] <= day - KEEP_DAYS:
        rows.pop(0)


MARKET_KEEP_DAYS = 60


def add_market(market: dict, house: int, day: int, flows: dict[int, list]) -> None:
    """Whole-house totals per day: {house: [[day, hours, units_sold, value, sure_units], ...]}."""
    rows = market.setdefault(str(house), [])
    if not rows or rows[-1][0] != day:
        rows.append([day, 0, 0, 0, 0])
    r = rows[-1]
    r[1] += 1
    for f in flows.values():
        r[2] += f[0]
        r[3] += f[1]
        r[4] += f[2]
    while rows and rows[0][0] <= day - MARKET_KEEP_DAYS:
        rows.pop(0)


def top_sellers(history: dict, house: int, hours: int, today: int, n: int = 10, days: int = 7) -> list:
    """[[item, gold per day (copper), units per day], ...] by value over the last `days` days."""
    if hours <= 0:
        return []
    out = []
    for shard in history.values():
        for item_id, entry in shard.items():
            rows = (entry.get(str(house)) or {}).get("v")
            if not rows:
                continue
            value = sum(r[2] for r in rows if r[0] > today - days)
            if value:
                units = sum(r[1] for r in rows if r[0] > today - days)
                out.append([int(item_id), round(value * 24 / hours), round(units * 24 / hours, 1)])
    out.sort(key=lambda x: -x[1])
    return out[:n]


def summary(entry: dict, covered_hours: int, today: int, days: int = 7) -> dict | None:
    """Rolled-up velocity for one item and house over the last `days` days."""
    if covered_hours <= 0:
        return None
    rows = [r for r in entry.get("v") or [] if r[0] > today - days]
    tot = [0] * (ROW_LEN - 1)
    for r in rows:
        for i, v in enumerate(r[1:]):
            tot[i] += v
    per_day = 24 / covered_hours
    return {"sold_per_day": tot[0] * per_day, "value": tot[1], "sold": tot[0]}


# --------------------------------------------------------------------------
# Listing state cache (kept between runs by actions/cache)
# --------------------------------------------------------------------------

def load_cache(path: str | None) -> dict:
    if not path or not Path(path).exists():
        return {}
    try:
        with gzip.open(path, "rt") as f:
            raw = json.load(f)
        out = {}
        for hid, h in (raw.get("houses") or {}).items():
            out[int(hid)] = {"hour": h["hour"], "lm": h.get("lm"),
                             "state": {int(a): s for a, s in zip(h["ids"], h["rows"])}}
        return out
    except (OSError, ValueError, KeyError) as e:
        print(f"Listing cache unreadable, starting fresh: {e}")
        return {}


def save_cache(path: str | None, cache: dict) -> None:
    if not path:
        return
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    raw = {"v": 1, "houses": {
        str(hid): {"hour": h["hour"], "lm": h.get("lm"), "ids": list(h["state"].keys()), "rows": list(h["state"].values())}
        for hid, h in cache.items()}}
    with gzip.open(path, "wt", compresslevel=6) as f:
        json.dump(raw, f, separators=(",", ":"))
