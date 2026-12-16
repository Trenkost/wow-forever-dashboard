"""Flip backtest on the dashboard's own hourly data, with fills that ignore expiries.

The listing-length backtest behind F3's grades (project files: flip-backtest/, Nov 13 - Dec 12
2026) had no sales data. It counted your relisted unit as sold at the first hourly scan where
the lowest other listing was at or above your price and the units listed fell. Units also fall
when listings expire or are cancelled, so some of those "fills" were hours when nobody bought.

Our own snapshots know the difference (collector/velocity.py): "s" rows are units sold each
hour, "x" rows units that expired or were cancelled. This re-runs the same strategies over the
published history and scores each signal twice:

  old  sold when lowest other >= your price and units listed fell (expiries count)
  new  sold when the lowest other listing was at or above your price at both the previous scan
       and this one, and units were sold that hour (expiries and cancels don't count)

Your listing was then the cheapest for the whole hour, and buyers take the cheapest first, so a
sale in that hour reached you. An hour with no recorded sale is never a fill, however many
listings ran out; nor is the hour the lowest climbs past your price, whose sales were the
cheaper listings being bought out.

Strategies (as in the original, from hourly lowest buyouts; gear left out):
  snipe15 / snipe25  lowest buyout 15% / 25% under its 24 h median low, first hour of the dip;
                     relist at 0.95x / 0.90x that median. The original split "lone" from "book"
                     dips by the 10th-percentile price, which history doesn't keep, so both are in.
  dip_day1 / dip_day2plus  the day's average hourly low 25% under the median of the last 7
                     days' lows; relist at 0.90x that median from the next UTC midnight.
Each posting is a 24 h listing held at the target, reposted when it runs out (losing the
deposit: 60% of vendor price per 24 h in Horde and Alliance, 300% in Blackwater), and dumped at
0.99x the lowest buyout after 48 h. Only signals with 48 h of scanned sales after them count.

    python3 collector/flip_fills.py                   # reads the live site
    python3 collector/flip_fills.py --data site/data  # or a local copy
    python3 collector/flip_fills.py --json out.json   # also write the table

The hourly job writes the same table to site/data/flip_fills.json, and F3 scales the grades of
its backtested signals by new ÷ old for the matching house, strategy and speed band.
"""

from __future__ import annotations

import argparse
import collections
import json
import statistics as st
import sys
import urllib.request

SITE = "https://trenkost.github.io/wow-forever-dashboard/data/"
HOUSES = {"114": "Horde", "111": "Alliance", "117": "Blackwater"}
CUT = {"114": 0.05, "111": 0.05, "117": 0.15}
DEPOSIT_24H = {"114": 0.6, "111": 0.6, "117": 3.0}   # share of vendor price per 24 h posting
LISTING_HOURS = 24
MAX_HOLD = 48
GEAR = {"Weapon", "Armor"}


def band(per_day: float) -> str:
    return "slow" if per_day < 100 else "mid" if per_day < 1000 else "fast"


def simulate(hours, low, units, sold, scanned, j0, buy, target, house, vendor, test):
    """One signal posted at hours[j0]. Returns (profit a unit in copper, hours to sell or None,
    no-sale fills skipped) or None when there isn't 48 h of scanned data after it."""
    t0 = hours[j0]
    dep = DEPOSIT_24H[house] * vendor
    lost = 0
    post_t = t0
    for j in range(j0 + 1, len(hours)):
        u = hours[j]
        if u - t0 > MAX_HOLD:
            break
        while u >= post_t + LISTING_HOURS:          # ran out unsold: deposit lost, repost
            lost += dep
            post_t += LISTING_HOURS
        if low[j] < target:
            continue
        if test == "old":
            filled = units[j] < units[j - 1]
        else:
            # You were the cheapest for the whole hour (lowest other at or above your price at both
            # scans), so its sales went to you, not to cheaper listings being bought out.
            filled = (u in scanned and hours[j - 1] == u - 1 and low[j - 1] >= target
                      and sold.get(u, 0) > 0)
        if filled:
            return target * (1 - CUT[house]) - buy - lost, u - t0
    last = max(k for k in range(j0, len(hours)) if hours[k] - t0 <= MAX_HOLD)
    if hours[last] - t0 < MAX_HOLD:
        return None
    lost += dep
    return low[last] * 0.99 * (1 - CUT[house]) - buy - lost, None


def signals(hours, low, units, days=None):
    """Yield (strategy, j0, buy, target) for the snipe and dip signals in one item's history."""
    prev = {0.15: False, 0.25: False}
    for i, t in enumerate(hours):
        win = [low[j] for j in range(max(0, i - 30), i) if t - 24 <= hours[j] < t]
        if len(win) < 16:
            continue
        ref = st.median(win)
        q = st.mean(units[max(0, i - 24):i])
        for gap in (0.15, 0.25):
            dip = low[i] <= ref * (1 - gap)
            if not dip or prev[gap] or q < 20 or ref < 100:
                prev[gap] = dip
                continue
            prev[gap] = True
            yield f"snipe{int(gap * 100)}", i, low[i], ref * (0.95 if gap < 0.2 else 0.90)
    by_day = collections.defaultdict(list)
    for i, t in enumerate(hours):
        by_day[t // 24].append(i)
    daily = {d: (st.mean(low[i] for i in ix), st.mean(units[i] for i in ix)) for d, ix in by_day.items() if len(ix) >= 12}
    # Older days from the daily rollups ("d": [day, min, market, units, ...]), since hourly points
    # aren't kept for a week everywhere.
    for r in days or []:
        daily.setdefault(r[0], (r[1], r[3]))
    for d in sorted(daily):
        before = [daily[x][0] for x in range(d - 7, d) if x in daily]
        if len(before) < 4:
            continue
        usual = st.median(before)
        if st.mean(daily[x][1] for x in range(d - 7, d) if x in daily) < 20 or usual < 100:
            continue
        if daily[d][0] > usual * 0.75:
            continue
        first = not (d - 1 in daily and daily[d - 1][0] <= usual * 0.75)
        start = next((i for i, t in enumerate(hours) if t >= (d + 1) * 24), None)
        if start is not None:
            yield ("dip_day1" if first else "dip_day2plus"), start, daily[d][0], usual * 0.90


def run(history_shards, meta, items, vendor):
    out = collections.defaultdict(lambda: {"old": [], "new": [], "no_sale_fills": 0, "fills": 0})
    for shard in history_shards:
        for iid, entry in shard.items():
            if ":" in iid or (items.get(iid) or [None, None, None])[2] in GEAR:
                continue
            v = vendor.get(iid) or 0
            for house, e in entry.items():
                if house not in HOUSES:
                    continue
                scanned = {r[0] for r in meta.get("vhours", {}).get(house, [])}
                if not scanned:
                    continue
                first_sales = min(scanned)
                rows = sorted(e.get("h") or [])
                if len(rows) < 60:
                    continue
                hours = [r[0] for r in rows]
                low = [r[1] for r in rows]
                units = [r[3] for r in rows]
                sold = {r[0]: r[1] for r in e.get("s") or []}
                per_day = sum(sold.values()) / max(1, len(scanned)) * 24
                for strat, j0, buy, target in signals(hours, low, units, e.get("d")):
                    if hours[j0] < first_sales:
                        continue
                    key = (HOUSES[house], strat, band(per_day))
                    res = {}
                    for test in ("old", "new"):
                        res[test] = simulate(hours, low, units, sold, scanned, j0, buy, target, house, v, test)
                    if res["old"] is None or res["new"] is None:
                        continue
                    for test in ("old", "new"):
                        out[key][test].append((res[test][0], res[test][1], buy))
                    # How often the old test's fill hour had no sale at all (units fell by expiry or cancel).
                    if res["old"][1] is not None:
                        out[key]["fills"] += 1
                        if not sold.get(hours[j0] + res["old"][1]):
                            out[key]["no_sale_fills"] += 1
    return out


def summary(rows):
    n = len(rows)
    soldn = [r[1] for r in rows if r[1] is not None]
    return {"n": n, "made_money": round(sum(r[0] > 0 for r in rows) / n * 100, 1),
            "sold": round(len(soldn) / n * 100, 1),
            "median_return": round(st.median(r[0] / r[2] for r in rows) * 100, 1),
            "median_hours": st.median(soldn) if soldn else None}


def fetch(base: str, name: str):
    if base.startswith("http"):
        with urllib.request.urlopen(base + name, timeout=120) as r:
            return json.load(r)
    return json.load(open(f"{base.rstrip('/')}/{name}"))


def build(history_shards, meta, items, vendor, min_signals: int = 20) -> dict:
    """{"since": first hour with sales, "rows": [{house, strategy, band, old, new, old_fills_without_a_sale}]}
    for site/data/flip_fills.json; F3 scales its backtest grades by new ÷ old per row."""
    out = run(history_shards, meta, items, vendor)
    rows = []
    for key in sorted(out):
        o = out[key]
        if len(o["old"]) < min_signals:
            continue
        rows.append({"house": key[0], "strategy": key[1], "band": key[2],
                     "old": summary(o["old"]), "new": summary(o["new"]),
                     "old_fills_without_a_sale": round(o["no_sale_fills"] / max(1, o["fills"]) * 100, 1)})
    vh = [r[0] for v in (meta.get("vhours") or {}).values() for r in v]
    return {"since": min(vh) if vh else None, "rows": rows}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", default=SITE)
    ap.add_argument("--json")
    ap.add_argument("--min", type=int, default=20, help="fewest signals for a row to be shown")
    a = ap.parse_args(argv)
    meta = fetch(a.data, "meta.json")
    items = fetch(a.data, "items.json")
    vendor = fetch(a.data, "vendor.json")
    shards = [fetch(a.data, f"history/{i}.json") for i in range(meta.get("shards", 64))]
    res = build(shards, meta, items, vendor, a.min)
    for r in res["rows"]:
        old, new = r["old"], r["new"]
        print(f"{r['house']:10} {r['strategy']:13} {r['band']:5} n={old['n']:5}  made money {old['made_money']:5.1f}% -> {new['made_money']:5.1f}%"
              f"  sold {old['sold']:5.1f}% -> {new['sold']:5.1f}%  median return {old['median_return']:+6.1f}% -> {new['median_return']:+6.1f}%"
              f"  old fills with no sale {r['old_fills_without_a_sale']:4.1f}%")
    if a.json:
        json.dump(res, open(a.json, "w"), indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
