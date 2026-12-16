"""How sales change hour to hour, across every item (one-off analysis, not part of the hourly run).

Reads the published data (meta.json "vhours" and each item's hourly "s" sales rows and
"h" price points, see collector/velocity.py) from the live site or a local folder and prints:

  1. per house, units sold and gold paid by hour of day (UTC), as a share of an average hour
  2. per item, how sales in an hour relate to its lowest buyout that hour against that day's
     average (Spearman), summarised across items

Ammunition (class "Projectile") and items in fast undercut wars (over half of the cheapest
listings beaten within an hour) are left out of part 2: reposts there can be counted as
sales, so they would show sales "following" price for the wrong reason.

  python tools/velocity_by_hour.py                      # live site
  python tools/velocity_by_hour.py --data site/data     # a local copy
"""
from __future__ import annotations

import argparse
import json
import math
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path
from urllib.request import urlopen

LIVE = "https://trenkost.github.io/wow-forever-dashboard/data"
MIN_SALES = 20        # an item needs this many sales in a house for part 2
CUT_WAR = 0.5         # share of cheapest listings undercut within an hour
CUT0 = 7 + 6          # first undercut bucket in a daily velocity row


def load(src: str, name: str):
    if src.startswith("http"):
        with urlopen(f"{src}/{name}", timeout=60) as r:
            return json.load(r)
    return json.loads(Path(src, name).read_text())


def ranks(v: list[float]) -> list[float]:
    order = sorted(range(len(v)), key=lambda i: v[i])
    out = [0.0] * len(v)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and v[order[j + 1]] == v[order[i]]:
            j += 1
        for t in range(i, j + 1):
            out[order[t]] = (i + j) / 2
        i = j + 1
    return out


def spearman(x: list[float], y: list[float]) -> float | None:
    if len(x) < 3:
        return None
    a, b = ranks(x), ranks(y)
    ma, mb = st.mean(a), st.mean(b)
    sxy = sum((p - ma) * (q - mb) for p, q in zip(a, b))
    sxx = sum((p - ma) ** 2 for p in a)
    syy = sum((q - mb) ** 2 for q in b)
    return sxy / math.sqrt(sxx * syy) if sxx and syy else None


def hour_profile(rows: list[list[int]]) -> list[float | None]:
    """[[hour, units, value], ...] -> mean units per scanned hour by UTC hour of day, over the mean hour."""
    by = defaultdict(list)
    for h, units, _ in rows:
        by[h % 24].append(units)
    overall = st.mean(u for _, u, _ in rows) if rows else 0
    return [st.mean(by[h]) / overall if by[h] and overall else None for h in range(24)]


def item_link(entry: dict, scanned: list[int]) -> float | None:
    """Spearman between units sold per scanned hour and lowest buyout vs that UTC day's mean."""
    price = {p[0]: p[1] for p in entry.get("h") or [] if p[1] > 0}
    days = defaultdict(list)
    for h, p in price.items():
        days[h // 24].append(p)
    sold = dict((r[0], r[1]) for r in entry.get("s") or [])
    xs, ys = [], []
    for h in scanned:
        if h in price and len(days[h // 24]) >= 6:
            xs.append(price[h] / st.mean(days[h // 24]))
            ys.append(sold.get(h, 0))
    return spearman(xs, ys)


def cut_war(entry: dict) -> bool:
    cut = [0] * 7
    for r in entry.get("v") or []:
        for i in range(7):
            cut[i] += r[CUT0 + i]
    return sum(cut) >= 10 and cut[0] / sum(cut) > CUT_WAR


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=LIVE, help="site data URL or folder")
    args = ap.parse_args()
    meta = load(args.data, "meta.json")
    items = load(args.data, "items.json")
    vh = meta.get("vhours") or {}
    if not vh:
        sys.exit("No hourly sales yet (meta.json has no vhours).")
    names = {str(h["id"]): h["name"] for h in meta["houses"]}
    print("1. Units sold by UTC hour of day, against an average hour (1.00)")
    for hid, rows in vh.items():
        prof = hour_profile(rows)
        days = len({h // 24 for h, _, _ in rows})
        print(f"  {names.get(hid, hid)} ({len(rows)} scanned hours over {days} days)")
        print("   " + " ".join(f"{h:02d}:{'  –' if v is None else f'{v:.2f}'}" for h, v in enumerate(prof)))
    print("\n2. Per item: sales that hour vs lowest buyout against that day's average (Spearman)")
    links = defaultdict(list)
    skipped = 0
    for shard in range(meta.get("shards", 64)):
        for item, entry in load(args.data, f"history/{shard}.json").items():
            if (items.get(item) or [None] * 3)[2] == "Projectile":
                continue
            for hid, e in entry.items():
                if sum(r[1] for r in e.get("s") or []) < MIN_SALES or hid not in vh:
                    continue
                if cut_war(e):
                    skipped += 1
                    continue
                r = item_link(e, [h for h, _, _ in vh[hid]])
                if r is not None:
                    links[hid].append(r)
    for hid, rs in links.items():
        neg = sum(1 for r in rs if r < -0.1) / len(rs)
        pos = sum(1 for r in rs if r > 0.1) / len(rs)
        print(f"  {names.get(hid, hid)}: {len(rs)} items, median r {st.median(rs):+.2f}; "
              f"{neg:.0%} sell more when cheaper than usual for the day, {pos:.0%} when dearer")
    print(f"  ({skipped} item-house pairs in fast undercut wars left out)")


if __name__ == "__main__":
    main()
