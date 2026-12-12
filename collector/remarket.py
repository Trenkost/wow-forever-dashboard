#!/usr/bin/env python3
"""One-off: recompute past hourly market values with today's formula (blend_market).

Market value changed on Dec 12 2026 (cap at the listing value, recent sales weighted
more for busy items, sell-through). Past hourly points still hold the old value, so
charts and 24h/7d changes mixed two formulas. A point's new value needs two things:

  listing value at that hour  the average of the cheapest 15% of units listed. We never
                              stored it apart from market value, but Umbral Market keeps
                              7 days of hourly history per item and house, and its "mkt"
                              is the same figure (checked against our own: Deviate Scale,
                              Horde, matches hour for hour). Fetched here, politely.
  sales known at that hour    our velocity rows are per day. Days before the point's day
                              count in full; the point's own day counts the share of that
                              day's units sold up to that hour (hourly "s" rows), at the
                              day's average price. Exact for whole days, close within a day.

Only hours from SINCE_DAY (Dec 10, when sales tracking began; before that market value was
the listing value) are rebuilt, only where Umbral has the hour, and only for item/house
pairs with sales to blend. Hours Umbral lacks keep their old value. The outside sales seed
(TSM/WoWAuctions) that stood in on Dec 10-11 is not reused: our own sales replace it.

Chunk mode (run by .github/workflows/remarket.yml), like gapfill.py:
    python collector/remarket.py --dir remarket-data --rate 100 --minutes 24
writes <dir>/listing.json {"item:house": [[hour, listing value], ...]}, <dir>/progress.json.
The hourly update applies listing.json (apply_remarket) to every run's history; that is
idempotent, since each point is recomputed from the listing value, not from its old value.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

UMBRAL_ITEM_HISTORY = "https://umbralmarket.com/api/forever/v1/history/{item}?region={region}&house={house}&period=7d"
SINCE_DAY = 20797           # Dec 10 2026: first day of our own sales (velocity rows)
HOUR_OFFSET = 0             # Umbral's hour is our point's hour (minimum buyouts line up)


def parse_listing(payload: dict, hour_offset: int = HOUR_OFFSET) -> list[list[int]]:
    """Umbral /history/{id} response -> [[hour, listing value], ...]."""
    fields = payload.get("fields") or ["ts", "minp", "mkt", "med", "qty"]
    try:
        i_ts, i_mkt = fields.index("ts"), fields.index("mkt")
    except ValueError:
        return []
    return [[int(p[i_ts]) // 3600 + hour_offset, int(p[i_mkt])]
            for p in payload.get("points") or [] if isinstance(p, list) and p[i_mkt]]


def rows_at(entry: dict, hour: int) -> list[list]:
    """Velocity rows as known at `hour`: earlier days whole; the hour's own day scaled by the
    share of that day's hourly sales ("s") seen by then (by elapsed hours if none recorded)."""
    day = hour // 24
    out = [r for r in entry.get("v") or [] if r[0] < day]
    today = next((r for r in entry.get("v") or [] if r[0] == day), None)
    if today:
        s = [x for x in entry.get("s") or [] if x[0] // 24 == day]
        total = sum(x[1] for x in s)
        if total:
            share = sum(x[1] for x in s if x[0] <= hour) / total
        else:
            share = (hour - day * 24 + 1) / 24
        if share > 0:
            r = list(today)
            for i in (1, 2, 4, 5):
                r[i] = r[i] * share
            out.append(r)
    return out


def market_at(entry: dict, hour: int, listing: int) -> int:
    """blend_market's value for one past hour, from our own sales (no outside seed)."""
    import collect as c
    rows = rows_at(entry, hour)
    price, sold, through = c.sale_price(rows, hour // 24, listing, hour)
    if price and sold >= c.OWN_PRICE_MIN_SALES:
        w = c.sales_weight(sold, through)
        return min(listing, int(round(w * price + (1 - w) * listing)))
    return listing


def apply_remarket(history: dict, listing: dict, shards: int, since_hour: int = SINCE_DAY * 24) -> int:
    """Recompute stored hourly market values (h rows [hour, min, market, units]) from Umbral
    listing values. Returns how many points changed."""
    changed = 0
    for key, pts in listing.items():
        item_id, hid = key.split(":")
        entry = ((history.get(int(item_id) % shards) or {}).get(item_id) or {}).get(hid)
        if not entry:
            continue
        lv = {h: v for h, v in pts}
        for p in entry.get("h") or []:
            if p[0] >= since_hour and p[0] in lv:
                new = market_at(entry, p[0], lv[p[0]])
                if new != p[2]:
                    p[2] = new
                    changed += 1
    return changed


def pairs_to_fetch(history: dict, house_ids: list[int]) -> list[tuple[int, int]]:
    """(item, house) pairs with hourly points since SINCE_DAY and at least 3 sales seen:
    the only ones whose market value was ever blended. Busiest first."""
    out = []
    for shard in history.values():
        for item_id, per in shard.items():
            if ":" in item_id:
                continue
            for hid in house_ids:
                e = per.get(str(hid)) or {}
                sold = sum(r[1] for r in e.get("v") or [])
                if sold >= 3 and any(p[0] >= SINCE_DAY * 24 for p in e.get("h") or []):
                    out.append((sold, int(item_id), hid))
    return [(i, h) for _, i, h in sorted(out, reverse=True)]


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def main() -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import collect as c

    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="remarket-data")
    ap.add_argument("--minutes", type=float, default=25, help="stop this chunk after this long")
    ap.add_argument("--rate", type=float, default=100, help="requests per minute (Umbral's cap is 200)")
    ap.add_argument("--base-url", default=os.environ.get("PAGES_URL"))
    ap.add_argument("--region", default=os.environ.get("REGION", "us"))
    ap.add_argument("--houses", default=os.environ.get("HOUSES", "114:Horde,111:Alliance,117:Blackwater"))
    args = ap.parse_args()

    d = Path(args.dir)
    d.mkdir(parents=True, exist_ok=True)
    progress = load_json(d / "progress.json", {})
    listing = load_json(d / "listing.json", {})
    done = set(progress.get("done", []))
    house_ids = [h for h, _ in c.parse_houses(args.houses)]

    state = c.load_published(args.base_url)
    todo = [p for p in pairs_to_fetch(state["history"], house_ids) if f"{p[0]}:{p[1]}" not in done]
    total = len(todo) + len(done)
    print(f"Market value rebuild: {len(todo)} item/house pairs left of {total}.")

    gap = 60.0 / args.rate
    stop_at = time.monotonic() + args.minutes * 60
    fetched = points = 0
    for item_id, hid in todo:
        if time.monotonic() + gap > stop_at:
            break
        t0 = time.monotonic()
        key = f"{item_id}:{hid}"
        url = UMBRAL_ITEM_HISTORY.format(item=item_id, region=args.region, house=hid)
        try:
            body, _ = c.http_get(url, {"User-Agent": c.USER_AGENT}, retries=3, timeout=30)
            pts = [p for p in parse_listing(json.loads(body)) if p[0] >= SINCE_DAY * 24]
        except c.HTTPError as e:
            if e.status != 404:
                print(f"{key}: {e}; will retry next chunk", file=sys.stderr)
                time.sleep(gap)
                continue
            pts = []
        if pts:
            listing[key] = pts
            points += len(pts)
        done.add(key)
        fetched += 1
        time.sleep(max(0.0, gap - (time.monotonic() - t0)))

    remaining = len(todo) - fetched
    progress = {"done": sorted(done), "remaining": remaining, "total": total, "updatedAt": int(time.time())}
    (d / "progress.json").write_text(json.dumps(progress, separators=(",", ":")))
    (d / "listing.json").write_text(json.dumps(listing, separators=(",", ":")))
    print(f"Chunk done: {fetched} requests, {points} hourly listing values, {remaining} pairs left.")
    with open(os.environ.get("GITHUB_OUTPUT", os.devnull), "a") as fh:
        fh.write(f"remaining={remaining if fetched else 0}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
