#!/usr/bin/env python3
"""One-off export of Forever AH's full hourly price history, for backtests.

Forever AH (forever-ah.com) keeps an hourly snapshot summary per item and
house since mid November 2026 (hourly for 62 days, daily beyond). This pulls
it for every item of one auction house, one request at a time at about one
request a second as their API page asks, and writes compressed CSV parts:

    <out>/<house_id>/part-000.csv.gz, part-001.csv.gz, ...
    <out>/<house_id>/progress.json        (items done, so a re-run resumes)
    <out>/<house_id>/items.csv            (item names and classes)

It does not touch the dashboard's own data files.

    python collector/hourly_export.py --house 114 --out hourly-data --minutes 330
"""

from __future__ import annotations

import argparse
import csv
import gzip
import io
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import collect as c  # noqa: E402

API = "https://forever-ah.com/v1"
FIELDS = ["house_id", "item_id", "ts", "min_unit", "p10_unit", "median_unit", "mean_unit", "quantity", "listings"]
ITEM_FIELDS = ["item_id", "name", "quality", "item_class", "item_subclass", "item_level", "required_level", "sell_price"]
PART_SIZE = 500  # items per output file


def get_json(url: str) -> dict:
    body, _ = c.http_get(url, retries=6, timeout=60)
    return json.loads(body)


def house_key(region: str, ruleset: int, house_id: int) -> int:
    for h in get_json(f"{API}/houses"):
        if h.get("region") == region and h.get("ruleset_id") == ruleset and h.get("house_id") == house_id:
            return int(h["house_key"])
    raise SystemExit(f"Forever AH has no house {house_id} for {region} ruleset {ruleset}")


def market_items(key: int, gap: float) -> list[int]:
    """Every item currently listed in the house, busiest first as the API orders them."""
    ids, offset = [], 0
    while True:
        page = get_json(f"{API}/houses/{key}/market?limit=200&offset={offset}")
        rows = page.get("rows") or []
        ids += [int(r["item"]["item_id"]) for r in rows if r.get("item")]
        offset += len(rows)
        time.sleep(gap)
        if not rows or offset >= int(page.get("total") or 0):
            return ids


def our_items(base_url: str | None, house_id: int) -> list[int]:
    """Items the dashboard has ever recorded in this house (covers items not listed right now)."""
    if not base_url:
        return []
    state = c.load_published(base_url)
    out = set()
    for shard in state["history"].values():
        for key, per_house in shard.items():
            if ":" not in str(key) and str(house_id) in per_house:
                out.add(int(key))
    return sorted(out)


def to_epoch(ts: str) -> int:
    return int(datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp())


def rows_for(payload: dict, house_id: int, item_id: int) -> list[list]:
    out = []
    for p in payload.get("points") or []:
        out.append([house_id, item_id, to_epoch(p["ts"])] + [p.get(f) for f in FIELDS[3:]])
    return out


def write_part(path: Path, rows: list[list]) -> None:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(FIELDS)
    w.writerows(["" if v is None else v for v in r] for r in rows)
    path.write_bytes(gzip.compress(buf.getvalue().encode(), 9))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--house", type=int, required=True, help="Blizzard house id, e.g. 114")
    ap.add_argument("--out", default="hourly-data")
    ap.add_argument("--region", default="us")
    ap.add_argument("--ruleset", type=int, default=2)
    ap.add_argument("--from", dest="start", default="2026-11-01T00:00:00Z")
    ap.add_argument("--minutes", type=float, default=330, help="stop and save after this long")
    ap.add_argument("--rate", type=float, default=60, help="requests per minute (Forever AH asks ~1/s)")
    ap.add_argument("--base-url", default=os.environ.get("PAGES_URL"))
    args = ap.parse_args()

    gap = 60.0 / args.rate
    stop_at = time.monotonic() + args.minutes * 60
    d = Path(args.out) / str(args.house)
    d.mkdir(parents=True, exist_ok=True)
    prog_path = d / "progress.json"
    prog = json.loads(prog_path.read_text()) if prog_path.exists() else {}

    key = house_key(args.region, args.ruleset, args.house)
    if not prog.get("todo"):
        listed = market_items(key, gap)
        seen = our_items(args.base_url, args.house)
        todo = listed + [i for i in seen if i not in set(listed)]
        prog = {"house_id": args.house, "house_key": key, "from": args.start,
                "to": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:00:00Z"),
                "todo": todo, "done": 0, "parts": 0, "rows": 0, "empty": [], "failed": []}
        print(f"House {args.house}: {len(listed)} items listed now, {len(todo)} including ones seen before.")

    items_path = d / "items.csv"
    known = {}
    for src in (Path(args.out) / "items.csv", items_path):  # older runs wrote one shared file
        if src.exists():
            with src.open() as fh:
                known.update({int(r["item_id"]): r for r in csv.DictReader(fh)})

    todo = prog["todo"]
    batch: list[list] = []
    batch_items = 0
    fetched = 0
    start_done = prog["done"]

    def flush():
        nonlocal batch, batch_items
        if batch_items:
            write_part(d / f"part-{prog['parts']:03d}.csv.gz", batch)
            prog["parts"] += 1
            prog["rows"] += len(batch)
            prog["done"] += batch_items
            batch, batch_items = [], 0
            prog["updatedAt"] = int(time.time())
            prog_path.write_text(json.dumps(prog, separators=(",", ":")))

    i = prog["done"]
    while i < len(todo) and time.monotonic() + gap < stop_at:
        item_id = todo[i]
        t0 = time.monotonic()
        url = f"{API}/houses/{key}/items/{item_id}/history?from={args.start}&to={prog['to']}&resolution=hour"
        try:
            payload = get_json(url)
            rows = rows_for(payload, args.house, item_id)
            if rows:
                batch += rows
                it = payload.get("item") or {}
                if item_id not in known and it:
                    known[item_id] = {f: it.get(f, "") for f in ITEM_FIELDS}
            else:
                prog["empty"].append(item_id)
        except (c.HTTPError, OSError, ValueError) as e:
            print(f"item {item_id}: {e}", file=sys.stderr)
            prog["failed"].append(item_id)
        fetched += 1
        batch_items += 1
        i += 1
        if batch_items >= PART_SIZE:
            flush()
        time.sleep(max(0.0, gap - (time.monotonic() - t0)))
    flush()

    with items_path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=ITEM_FIELDS)
        w.writeheader()
        for k in sorted(known):
            w.writerow(known[k])

    left = len(todo) - prog["done"]
    print(f"House {args.house}: fetched {fetched} items this run ({start_done} before), "
          f"{prog['rows']} hourly rows saved, {len(prog['failed'])} failed, {left} left.")
    with open(os.environ.get("GITHUB_OUTPUT", os.devnull), "a") as fh:
        fh.write(f"remaining={left if fetched else 0}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
