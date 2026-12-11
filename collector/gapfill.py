#!/usr/bin/env python3
"""One-off, slow gap fill of missed hourly scans from Umbral Market.

When hourly runs are missed, nothing is stored for those hours and Blizzard
can't serve them later. Umbral Market keeps hourly history per item, so this
fetches it for every item and house that was listed around the gap, one
request at a time at a polite pace, in chunks that each fit one Actions run.

Chunk mode (run by .github/workflows/gapfill.yml):
    python collector/gapfill.py --dir gapfill-data --from 2026-12-10T20 --to 2026-12-10T21

Each chunk reads the dashboard's published history to find what's missing,
appends what it fetched to <dir>/points.json, records finished pairs in
<dir>/progress.json, and stops after --minutes. The hourly update merges
points.json into the history (see merge_gapfill), so filled hours show up in
charts and 24h numbers. Hours we already have are never overwritten.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

UMBRAL_ITEM_HISTORY = "https://umbralmarket.com/api/forever/v1/history/{item}?region={region}&house={house}&period=7d"


def parse_hour(text: str) -> int:
    """'2026-12-10T20' (UTC) -> unix hour."""
    dt = datetime.strptime(text, "%Y-%m-%dT%H").replace(tzinfo=timezone.utc)
    return int(dt.timestamp()) // 3600


def pairs_to_fill(history: dict, house_ids: list[int], hours: list[int]) -> list[tuple[int, int]]:
    """(item, house) pairs that were listed on both sides of the gap but miss some gap hours."""
    out = []
    for shard in history.values():
        for item_id, per_house in shard.items():
            for hid in house_ids:
                h = (per_house.get(str(hid)) or {}).get("h") or []
                have = {p[0] for p in h}
                if not any(p[0] < hours[0] for p in h) or not any(p[0] > hours[-1] for p in h):
                    continue
                if any(x not in have for x in hours):
                    out.append((int(item_id), hid))
    # Busiest items first, so the most useful charts fill earliest.
    def units(pair):
        item_id, hid = pair
        for shard in history.values():
            e = shard.get(str(item_id))
            if e:
                h = (e.get(str(hid)) or {}).get("h") or []
                return -(h[-1][3] if h else 0)
        return 0
    out.sort(key=units)
    return out


def parse_item_history(payload: dict, hour_offset: int) -> list[list[int]]:
    """Umbral /history/{id} response -> [[hour, min, market, units], ...]."""
    fields = payload.get("fields") or ["ts", "minp", "mkt", "med", "qty"]
    try:
        i_ts, i_min, i_mkt, i_qty = (fields.index(f) for f in ("ts", "minp", "mkt", "qty"))
    except ValueError:
        return []
    out = []
    for p in payload.get("points") or []:
        if not isinstance(p, list) or not p[i_mkt]:
            continue
        out.append([int(p[i_ts]) // 3600 + hour_offset, int(p[i_min] or p[i_mkt]),
                    int(p[i_mkt]), int(round(p[i_qty] or 0))])
    return out


def merge_gapfill(history: dict, points: dict, shards: int) -> int:
    """Insert filled hourly points where the history has none. Returns points added."""
    added = 0
    for key, pts in points.items():
        item_id, hid = key.split(":")
        shard = history.get(int(item_id) % shards)
        if shard is None:
            continue
        entry = (shard.get(item_id) or {}).get(hid)
        if entry is None:
            continue
        hourly = entry.setdefault("h", [])
        have = {p[0] for p in hourly}
        new = [p for p in pts if p[0] not in have]
        if new:
            hourly.extend(new)
            hourly.sort(key=lambda p: p[0])
            added += len(new)
    return added


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def main() -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import collect as c

    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="gapfill-data")
    ap.add_argument("--from", dest="start", required=True, help="first missed hour, UTC, e.g. 2026-12-10T20")
    ap.add_argument("--to", dest="end", required=True, help="last missed hour, UTC")
    ap.add_argument("--minutes", type=float, default=25, help="stop this chunk after this long")
    ap.add_argument("--rate", type=float, default=100, help="requests per minute (Umbral's cap is 200)")
    ap.add_argument("--hour-offset", type=int, default=1,
                    help="our hourly points sit at the hour a scan was collected, one after Umbral's scan hour")
    ap.add_argument("--base-url", default=os.environ.get("PAGES_URL"))
    ap.add_argument("--region", default=os.environ.get("REGION", "us"))
    ap.add_argument("--houses", default=os.environ.get("HOUSES", "114:Horde,111:Alliance,117:Blackwater"))
    args = ap.parse_args()

    d = Path(args.dir)
    d.mkdir(parents=True, exist_ok=True)
    progress = load_json(d / "progress.json", {})
    points = load_json(d / "points.json", {})
    # Progress belongs to one gap window; a new window starts fresh (points are kept).
    if (progress.get("from"), progress.get("to")) != (args.start, args.end):
        progress = {}
    done = set(progress.get("done", []))
    hours = list(range(parse_hour(args.start), parse_hour(args.end) + 1))
    house_ids = [h for h, _ in c.parse_houses(args.houses)]

    state = c.load_published(args.base_url)
    todo = [p for p in pairs_to_fill(state["history"], house_ids, hours) if f"{p[0]}:{p[1]}" not in done]
    total = len(todo) + len(done)
    print(f"Gap hours {args.start}..{args.end} UTC: {len(todo)} item/house pairs left of {total}.")

    gap = 60.0 / args.rate
    stop_at = time.monotonic() + args.minutes * 60
    fetched = filled = 0
    for item_id, hid in todo:
        if time.monotonic() + gap > stop_at:
            break
        t0 = time.monotonic()
        key = f"{item_id}:{hid}"
        url = UMBRAL_ITEM_HISTORY.format(item=item_id, region=args.region, house=hid)
        try:
            body, _ = c.http_get(url, {"User-Agent": c.USER_AGENT}, retries=3, timeout=30)
            pts = [p for p in parse_item_history(json.loads(body), args.hour_offset) if p[0] in hours]
        except c.HTTPError as e:
            if e.status != 404:
                print(f"{key}: {e}; will retry next chunk", file=sys.stderr)
                time.sleep(gap)
                continue
            pts = []
        if pts:
            points[key] = pts
            filled += len(pts)
        done.add(key)
        fetched += 1
        time.sleep(max(0.0, gap - (time.monotonic() - t0)))

    remaining = len(todo) - fetched
    progress = {"done": sorted(done), "remaining": remaining, "total": total,
                "from": args.start, "to": args.end, "updatedAt": int(time.time())}
    (d / "progress.json").write_text(json.dumps(progress, separators=(",", ":")))
    (d / "points.json").write_text(json.dumps(points, separators=(",", ":")))
    print(f"Chunk done: {fetched} requests, {filled} hourly points found, {remaining} pairs left.")
    with open(os.environ.get("GITHUB_OUTPUT", os.devnull), "a") as fh:
        # Only chain another chunk if this one made progress, so a broken API can't loop forever.
        fh.write(f"remaining={remaining if fetched else 0}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
