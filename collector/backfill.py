"""One-off seeding of price history from Umbral Market's daily house history.

Umbral's GET /api/forever/v1/history?region=..&house=.. returns up to 90 days of
daily prices for every item in one house:

    {"days": [unix 00:00 UTC, ...], "fields": ["minp", "mkt", "med", "qty"],
     "items": {"2589": [[minp, mkt, med, qty] | null per day], ...}, ...}

Those days go into each item's daily list ("d": [[day, min, market, units, n]])
for days before the first day the collector already has for that item and
house, so our own scans are never overwritten. Running it twice is harmless.
"""

from __future__ import annotations

import json
import time

UMBRAL_HISTORY = "https://umbralmarket.com/api/forever/v1/history"
DAY_WEIGHT = 24  # Umbral averages a day's hourly scans; weight it as a full day


def first_day(entry: dict) -> int | None:
    days = [p[0] for p in entry.get("d", [])] + [p[0] // 24 for p in entry.get("h", [])]
    return min(days) if days else None


def merge_backfill(entry: dict, points: list[list[int]]) -> int:
    """Add daily [day, min, market, units] points older than anything in entry.

    Returns how many days were added.
    """
    start = first_day(entry)
    new = [
        [day, mn, mkt, qty, DAY_WEIGHT]
        for day, mn, mkt, qty in points
        if start is None or day < start
    ]
    if not new:
        return 0
    entry.setdefault("h", [])
    entry["d"] = sorted(new + entry.get("d", []), key=lambda p: p[0])
    return len(new)


def parse_house_history(payload: dict) -> dict[int, list[list[int]]]:
    """Umbral /history response -> {item_id: [[day, min, market, units], ...]} oldest first."""
    days = [int(ts) // 86400 for ts in payload.get("days") or []]
    fields = payload.get("fields") or ["minp", "mkt", "med", "qty"]
    try:
        i_min, i_mkt, i_qty = fields.index("minp"), fields.index("mkt"), fields.index("qty")
    except ValueError:
        return {}
    out: dict[int, list[list[int]]] = {}
    for item_id, series in (payload.get("items") or {}).items():
        pts = []
        for day, v in zip(days, series or []):
            if not v or v[i_mkt] in (None, 0):
                continue
            pts.append([day, int(v[i_min] or v[i_mkt]), int(v[i_mkt]), int(round(v[i_qty] or 0))])
        if pts:
            out[int(item_id)] = pts
    return out


def backfill_history(history: dict, houses: list[tuple[int, str]], region: str,
                     shards: int, http_get, user_agent: str) -> None:
    """Fetch each house's daily history from Umbral and merge it into the shards."""
    today = int(time.time()) // 86400  # skip Umbral's partial current day; our hourly scans cover it
    for hid, name in houses:
        url = f"{UMBRAL_HISTORY}?region={region}&house={hid}"
        body, _ = http_get(url, {"User-Agent": user_agent}, retries=3, timeout=120)
        per_item = parse_house_history(json.loads(body))
        items = days = 0
        for item_id, points in per_item.items():
            shard = history.setdefault(item_id % shards, {})
            entry = shard.setdefault(str(item_id), {}).setdefault(str(hid), {})
            added = merge_backfill(entry, [p for p in points if p[0] < today])
            if added:
                items += 1
                days += added
        print(f"Backfill house {hid} {name}: {len(per_item)} items in Umbral's history, "
              f"added {days} daily points to {items} items.")
