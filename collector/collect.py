#!/usr/bin/env python3
"""Hourly collector for WoW: Forever auction house prices.

Pulls the Alliance, Horde and Blackwater (neutral) houses for one ruleset from
Blizzard's Game Data API, reduces each scan to per-item price stats, merges them
into the price history already published on GitHub Pages, and writes the
dashboard's data files into <site>/data.

Standard library only, so the GitHub Actions job needs no installs.

The Forever auction endpoints are undocumented. What this relies on (community
findings, Nov 2026):
  namespace  dynamic-forever-{region} / static-forever-{region}
  houses     GET /data/wow/ruleset/{ruleset}/auctions/            (trailing slash)
  one house  GET /data/wow/ruleset/{ruleset}/auctions/{house}
  goods      GET /data/wow/ruleset/{ruleset}/auctions/{house}/commodities
"""

from __future__ import annotations

import argparse
import base64
import gzip
import json
import math
import os
import random
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SHARDS = 64                 # history files; an item lives in history/{id % SHARDS}.json
HOURLY_KEEP_HOURS = 14 * 24  # hourly points kept per item and house
VARIANT_KEEP_HOURS = 48      # suffix variants: thousands of them, so hourly points roll up to daily sooner
DAILY_KEEP_DAYS = 365        # daily rollups kept after hourly points age out
MARKET_SHARE = 0.15          # market value = average of the cheapest 15% of units
MISSING_RETRY_HOURS = 24 * 7  # how long before retrying an item Blizzard 404'd
USER_AGENT = "wow-forever-dashboard/1.0"

# Cut the auction house keeps on a sale, by faction. Shown in the dashboard.
CUTS = {"Alliance": 0.05, "Horde": 0.05, "Blackwater": 0.15}


# --------------------------------------------------------------------------
# Pure helpers (unit-tested)
# --------------------------------------------------------------------------

def unit_price(auction: dict) -> int | None:
    """Price per unit in copper, or None for bid-only listings."""
    if auction.get("unit_price"):
        return int(auction["unit_price"])
    buyout = auction.get("buyout")
    if buyout:
        qty = max(int(auction.get("quantity") or 1), 1)
        return int(round(buyout / qty))
    return None


def shard_of(key) -> int:
    """History shard of an item id, or of a variant key "<item>:<bonus>" (its base item's)."""
    return int(str(key).split(":")[0]) % SHARDS


def item_stats(auctions: list[dict], p10: dict | None = None) -> dict[int, list[int]]:
    """Reduce raw listings to {item_id: [min, market, median, units, listings]}.
    With p10, also fills it with each item's 10th-percentile unit buyout (the pricing engine's price)."""
    by_item: dict[int, list[tuple[int, int]]] = {}
    for a in auctions:
        item = a.get("item") or {}
        item_id = item.get("id")
        price = unit_price(a)
        if item_id is None or price is None or price <= 0:
            continue
        qty = max(int(a.get("quantity") or 1), 1)
        key = item_id if isinstance(item_id, str) else int(item_id)  # str: a suffix variant (variants.py)
        by_item.setdefault(key, []).append((price, qty))

    out: dict[int, list[int]] = {}
    for item_id, rows in by_item.items():
        rows.sort()
        units = sum(q for _, q in rows)
        # Market value: weighted average of the cheapest MARKET_SHARE of units.
        want = max(1, int(round(units * MARKET_SHARE)))
        taken = cost = 0
        for price, qty in rows:
            use = min(qty, want - taken)
            cost += price * use
            taken += use
            if taken >= want:
                break
        market = int(round(cost / taken))
        # Median unit price.
        half = (units + 1) // 2
        seen = 0
        median = rows[-1][0]
        for price, qty in rows:
            seen += qty
            if seen >= half:
                median = price
                break
        out[item_id] = [rows[0][0], market, median, units, len(rows)]
        if p10 is not None:
            want = max(1, math.ceil(units * 0.10))
            seen = 0
            for price, qty in rows:
                seen += qty
                if seen >= want:
                    p10[item_id] = price
                    break
    return out


def merge_history(entry: dict, hour: int, stats: list[int], keep_hours: int = HOURLY_KEEP_HOURS,
                  p10: int | None = None) -> dict:
    """Add one hourly point to an item's history for one house.

    entry = {"h": [[hour, min, market, units, p10], ...], "d": [[day, min, market, units, n], ...]}
    p10 (10th-percentile unit buyout, for the pricing engine) is on hourly points from Dec 16 2026.
    Hourly points older than HOURLY_KEEP_HOURS are folded into daily rollups.
    """
    hourly = entry.setdefault("h", [])
    daily = entry.setdefault("d", [])
    point = [hour, stats[0], stats[1], stats[3]]
    if p10:
        point.append(p10)
    if hourly and hourly[-1][0] == hour:
        hourly[-1] = point
    elif not hourly or hourly[-1][0] < hour:
        hourly.append(point)
    prune_history(entry, hour, keep_hours)
    return entry


def prune_history(entry: dict, now_hour: int, keep_hours: int = HOURLY_KEEP_HOURS) -> None:
    hourly = entry.setdefault("h", [])
    daily = entry.setdefault("d", [])
    cutoff = now_hour - keep_hours
    while hourly and hourly[0][0] <= cutoff:
        h, mn, mkt, qty = hourly.pop(0)[:4]
        day = h // 24
        if daily and daily[-1][0] == day:
            d = daily[-1]
            n = d[4]
            d[1] = min(d[1], mn)
            d[2] = int(round((d[2] * n + mkt) / (n + 1)))
            d[3] = int(round((d[3] * n + qty) / (n + 1)))
            d[4] = n + 1
        else:
            daily.append([day, mn, mkt, qty, 1])
    day_cutoff = now_hour // 24 - DAILY_KEEP_DAYS
    while daily and daily[0][0] < day_cutoff:
        daily.pop(0)


SPARK_BUCKETS = 14   # 7-day sparkline: one point per 12 hours
SPARK_HOURS = 7 * 24


def item_trend(entry: dict, house_ids: list[int], now_hour: int) -> list | None:
    """Small per-item summary so the dashboard can show trends without loading history.

    entry = {house_id: {"h": [[hour, min, market, units], ...], ...}, ...}
    Returns [changes, spark_house_index, spark] or None when there is no recent history:
      changes: per house, 24h change in market value in tenths of a percent (24 = +2.4%), or None
      spark:   SPARK_BUCKETS values scaled 0..99 for the house with the most points in 7 days
               (None for an empty 12-hour bucket), or [] when fewer than 2 buckets have data
    """
    changes, best, best_n = [], None, 0
    for idx, hid in enumerate(house_ids):
        hourly = (entry.get(str(hid)) or {}).get("h") or []
        change = None
        if hourly and hourly[-1][0] >= now_hour - 3:
            last = hourly[-1]
            # Point closest to 24 hours before the latest one, within 3 hours of that.
            target = last[0] - 24
            past = min(hourly, key=lambda p: abs(p[0] - target))
            if abs(past[0] - target) <= 3 and past[2] > 0:
                change = int(round((last[2] / past[2] - 1) * 1000))
        changes.append(change)
        n = sum(1 for p in hourly if p[0] > now_hour - SPARK_HOURS)
        if n > best_n:
            best, best_n = idx, n
    if best is None:
        return None
    hourly = entry[str(house_ids[best])]["h"]
    span = SPARK_HOURS // SPARK_BUCKETS
    start = now_hour - SPARK_HOURS + 1
    sums = [[0, 0] for _ in range(SPARK_BUCKETS)]
    for p in hourly:
        b = (p[0] - start) // span
        if 0 <= b < SPARK_BUCKETS:
            sums[b][0] += p[2]
            sums[b][1] += 1
    avg = [s / n if n else None for s, n in sums]
    have = [v for v in avg if v is not None]
    spark = []
    if len(have) >= 2:
        lo, hi = min(have), max(have)
        spark = [None if v is None else (int(round((v - lo) / (hi - lo) * 99)) if hi > lo else 50) for v in avg]
    return [changes, best, spark]


def hour_changes(entry: dict, house_ids: list[int], now_hour: int) -> list:
    """Per house, 1-hour change in market value in tenths of a percent, or None.

    Latest hourly point (within 3 hours of now) against the scan before it, if that scan was at
    most 3 hours earlier (a missed scan stretches "1h" to the gap since the last one).
    """
    out = []
    for hid in house_ids:
        hourly = (entry.get(str(hid)) or {}).get("h") or []
        change = None
        if len(hourly) >= 2 and hourly[-1][0] >= now_hour - 3:
            last, prev = hourly[-1], hourly[-2]
            if 0 < last[0] - prev[0] <= 3 and prev[2] > 0:
                change = int(round((last[2] / prev[2] - 1) * 1000))
        out.append(change)
    return out


def week_changes(entry: dict, house_ids: list[int], now_hour: int) -> list:
    """Per house, 7-day change in market value in tenths of a percent, or None.

    Latest hourly point (within 3 hours of now) against the point closest to 7 days before it,
    hourly or daily (daily rollups and the Umbral backfill), within 36 hours of that. Gives the
    sector map and tables a trend for items that aren't listed every hour.
    """
    out = []
    for hid in house_ids:
        e = entry.get(str(hid)) or {}
        hourly = e.get("h") or []
        change = None
        if hourly and hourly[-1][0] >= now_hour - 3:
            last = hourly[-1]
            target = last[0] - 7 * 24
            pts = [(p[0], p[2]) for p in hourly] + [(d[0] * 24 + 12, d[2]) for d in e.get("d") or []]
            past = min(pts, key=lambda p: abs(p[0] - target))
            if abs(past[0] - target) <= 36 and past[1] > 0:
                change = int(round((last[2] / past[1] - 1) * 1000))
        out.append(change)
    return out


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------

class HTTPError(Exception):
    def __init__(self, status: int, url: str):
        super().__init__(f"HTTP {status} for {url}")
        self.status = status


def http_get(url: str, headers: dict | None = None, retries: int = 4, timeout: int = 120):
    """GET returning (body bytes, response headers). Retries 429 and 5xx."""
    hdrs = {"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"}
    hdrs.update(headers or {})
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
                return body, resp.headers
        except urllib.error.HTTPError as e:
            if (e.code == 429 or e.code >= 500) and attempt < retries:
                time.sleep(2 ** attempt + random.random())
                continue
            raise HTTPError(e.code, url) from None
        except (urllib.error.URLError, TimeoutError):
            if attempt < retries:
                time.sleep(2 ** attempt + random.random())
                continue
            raise
    raise RuntimeError("unreachable")


class Blizzard:
    def __init__(self, client_id: str, client_secret: str, region: str):
        self.region = region
        self.base = f"https://{region}.api.blizzard.com"
        self.token = self._token(client_id, client_secret)

    @staticmethod
    def _token(client_id: str, client_secret: str) -> str:
        basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
        req = urllib.request.Request(
            "https://oauth.battle.net/token",
            data=b"grant_type=client_credentials",
            headers={
                "Authorization": f"Basic {basic}",
                "Content-Type": "application/x-www-form-urlencoded",
                "User-Agent": USER_AGENT,
            },
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read())["access_token"]

    def get(self, path: str, namespace: str, **params):
        params = {"namespace": f"{namespace}-{self.region}", "locale": "en_US", **params}
        url = f"{self.base}{path}?{urllib.parse.urlencode(params)}"
        body, headers = http_get(url, {"Authorization": f"Bearer {self.token}"})
        return json.loads(body), headers


# --------------------------------------------------------------------------
# Published state (what the live GitHub Pages site already has)
# --------------------------------------------------------------------------

def load_published(base_url: str | None) -> dict:
    """Download the data files the live site serves. Empty on the very first run.

    Any failure other than "the site has no data yet" aborts the run, so a
    transient error can never wipe the stored history.
    """
    state = {"meta": {}, "items": {}, "missing": {}, "tooltips": {}, "vendor": {}, "history": {i: {} for i in range(SHARDS)},
             "variants": {}, "vhistory": {i: {} for i in range(SHARDS)}}
    if not base_url:
        print("No published site URL given; starting with empty history.")
        return state
    base = base_url.rstrip("/") + "/data/"

    def fetch(name: str):
        body, _ = http_get(base + name + f"?t={int(time.time())}", timeout=60)
        return json.loads(body)

    try:
        state["meta"] = fetch("meta.json")
    except HTTPError as e:
        if e.status == 404:
            print("Live site has no data yet; starting with empty history.")
            return state
        raise
    state["items"] = fetch("items.json")
    state["missing"] = fetch("items_missing.json")
    try:  # added later than the rest: a site without it starts empty
        state["tooltips"] = fetch("tooltips.json")
    except HTTPError as e:
        if e.status != 404:
            raise
    try:  # vendor sell prices (vendor.py), added later: a site without them starts from the seed
        state["vendor"] = fetch("vendor.json")
    except HTTPError as e:
        if e.status != 404:
            raise
    with ThreadPoolExecutor(8) as pool:
        shards = list(pool.map(lambda i: fetch(f"history/{i}.json"), range(SHARDS)))
    state["history"] = dict(enumerate(shards))
    # Suffix variants (variants.py), added later than the rest: missing files start empty.
    try:
        state["variants"] = fetch("variants.json")
        with ThreadPoolExecutor(8) as pool:
            vshards = list(pool.map(lambda i: fetch(f"vhistory/{i}.json"), range(SHARDS)))
        state["vhistory"] = dict(enumerate(vshards))
    except HTTPError as e:
        if e.status != 404:
            raise
        state["variants"], state["vhistory"] = {}, {i: {} for i in range(SHARDS)}
    try:  # pricing engine's forecast snapshots for its bias self-correction (engine.track), added later
        state["engine_track"] = fetch("engine_track.json")
    except HTTPError as e:
        if e.status != 404:
            raise
    try:  # market bulletin editions (bulletin.py), added later: a site without them starts empty
        state["bulletin"] = fetch("bulletin.json")
    except HTTPError as e:
        if e.status != 404:
            raise
    print(f"Loaded published data: {len(state['items'])} known items.")
    return state


# --------------------------------------------------------------------------
# Collection
# --------------------------------------------------------------------------

def parse_houses(spec: str) -> list[tuple[int, str]]:
    out = []
    for part in spec.split(","):
        hid, name = part.split(":")
        out.append((int(hid), name.strip()))
    return out


def scan_house(api: Blizzard, ruleset: int, house: int) -> tuple[list[dict], str | None]:
    data, headers = api.get(f"/data/wow/ruleset/{ruleset}/auctions/{house}", "dynamic-forever")
    auctions = list(data.get("auctions") or [])
    try:
        goods, _ = api.get(f"/data/wow/ruleset/{ruleset}/auctions/{house}/commodities", "dynamic-forever")
        auctions += goods.get("auctions") or []
    except HTTPError as e:
        if e.status != 404:
            raise
    return auctions, headers.get("Last-Modified")


def fetch_tooltip(api: Blizzard, item_id: int) -> list | None:
    """Tooltip lines for an item already named, or None if Blizzard has no record."""
    import tooltips
    try:
        item, _ = api.get(f"/data/wow/item/{item_id}", "static-forever")
    except HTTPError as e:
        if e.status == 404:
            return None
        raise
    return tooltips.from_blizzard(item)


def lookup_item(api: Blizzard, item_id: int, tips: dict | None = None) -> list | None:
    """[name, quality, class, subclass, icon_url] or None if Blizzard has no record.
    With tips, also stores the item's tooltip lines there (tooltips.py)."""
    try:
        item, _ = api.get(f"/data/wow/item/{item_id}", "static-forever")
    except HTTPError as e:
        if e.status == 404:
            return None
        raise
    if tips is not None:
        import tooltips
        tips[str(item_id)] = {"l": tooltips.from_blizzard(item), "s": tooltips.SOURCE_BLIZZARD}
    icon = ""
    try:
        media, _ = api.get(f"/data/wow/media/item/{item_id}", "static-forever")
        for asset in media.get("assets") or []:
            if asset.get("key") == "icon":
                icon = asset.get("value", "")
    except HTTPError:
        pass
    return [
        item.get("name") or f"Item {item_id}",
        (item.get("quality") or {}).get("type", "COMMON"),
        (item.get("item_class") or {}).get("name", ""),
        (item.get("item_subclass") or {}).get("name", ""),
        icon,
    ]



# --------------------------------------------------------------------------
# Fallback item names: Umbral Market (free, no key; needs a visible credit)
# --------------------------------------------------------------------------

UMBRAL_API = "https://umbralmarket.com/api/forever/v1"
UMBRAL_FACTIONS = {"Alliance": "alliance", "Horde": "horde", "Blackwater": "neutral"}
QUALITY_NAMES = ["POOR", "COMMON", "UNCOMMON", "RARE", "EPIC", "LEGENDARY", "ARTIFACT", "HEIRLOOM"]
ICON_URL = "https://wow.zamimg.com/images/wow/icons/large/{}.jpg"
RULESET_SLUGS = {1: "pvp", 2: "normal", 3: "rp", 15: "rppvp"}


def umbral_rows(payload: dict) -> dict[int, list]:
    """Turn one /items response into {item_id: [name, quality, class, subclass, icon_url]}.
    Class and subclass come from the row's numeric "cls" and "sub" (classify.from_ids)."""
    import classify
    fields = payload.get("fields") or []
    try:
        i_id, i_name = fields.index("id"), fields.index("name")
    except ValueError:
        return {}
    i_q = fields.index("q") if "q" in fields else None
    i_icon = fields.index("icon") if "icon" in fields else None
    i_en = fields.index("name_en") if "name_en" in fields else None
    i_cls = fields.index("cls") if "cls" in fields else None
    i_sub = fields.index("sub") if "sub" in fields else None
    out: dict[int, list] = {}
    rows = payload.get("rows") or payload.get("items") or payload.get("data")
    if not isinstance(rows, list):  # key name not documented: take the first list of rows
        rows = next((v for v in payload.values()
                     if isinstance(v, list) and v and isinstance(v[0], list)), [])
    for row in rows:
        if isinstance(row, dict):
            row = [row.get(f) for f in fields]
        if not isinstance(row, list) or len(row) <= max(i_id, i_name):
            continue
        name = (row[i_en] if i_en is not None and row[i_en] else row[i_name]) or ""
        if not name:
            continue
        q = row[i_q] if i_q is not None else 1
        quality = QUALITY_NAMES[q] if isinstance(q, int) and 0 <= q < len(QUALITY_NAMES) else "COMMON"
        icon = row[i_icon] if i_icon is not None else ""
        cs = classify.from_ids(row[i_cls], row[i_sub] if i_sub is not None else None) \
            if i_cls is not None and len(row) > i_cls else None
        cls, sub = cs or ("", "")
        out.setdefault(int(row[i_id]), [name, quality, cls, sub, ICON_URL.format(icon) if icon else ""])
    return out


def umbral_items(region: str, ruleset: int, houses: list[tuple[int, str]]) -> dict[int, dict]:
    """Umbral Market's /items answer for each house: {house id: payload}. One request per
    house per run, shared by the name fallback and the sales seed (their terms ask for at
    most one request per house per hour)."""
    headers = {"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"}
    body, _ = http_get(f"{UMBRAL_API}/houses?region={region}", headers, retries=2, timeout=30)
    meta = json.loads(body)
    slug = RULESET_SLUGS.get(ruleset, "normal")
    sets = meta.get("sets") or []
    set_key = next((s.get("set") for s in sets if s.get("ruleset") == slug), meta.get("default_set"))
    if not set_key:
        return {}
    out: dict[int, dict] = {}
    for hid, name in houses:
        faction = UMBRAL_FACTIONS.get(name)
        if not faction:
            continue
        url = f"{UMBRAL_API}/items?region={region}&set={set_key}&faction={faction}"
        try:
            body, _ = http_get(url, headers, retries=2, timeout=60)
            out[hid] = json.loads(body)
        except Exception as e:
            print(f"Umbral Market items for house {hid} failed: {e}", file=sys.stderr)
    return out


UMBRAL_TIP_DELAY = 0.4   # seconds between tooltip requests (their limit is 200 a minute)


def fill_umbral_tooltips(tips: dict, seen: set, now: int, limit: int, sleep=time.sleep, get=None) -> int:
    """Full tooltip lines for listed items Blizzard's Forever data lacks, a capped batch
    per run (tooltips don't change, so each item is fetched once; a miss is retried
    after MISSING_RETRY_HOURS)."""
    import tooltips
    get = get or http_get
    todo = [i for i in sorted(seen)
            if (tips.get(str(i)) or {}).get("s") not in ("b", tooltips.SOURCE_UMBRAL_TIP)
            and now - (tips.get(str(i)) or {}).get("ut", 0) > MISSING_RETRY_HOURS * 3600][:limit]
    got = 0
    for n, i in enumerate(todo):
        if n:
            sleep(UMBRAL_TIP_DELAY)
        try:
            body, _ = get(f"{UMBRAL_API}/item/{i}/tooltip", {"User-Agent": USER_AGENT}, retries=1, timeout=30)
            lines, estimated = tooltips.from_umbral_tooltip(json.loads(body))
        except HTTPError as e:
            if e.status == 404:
                lines, estimated = [], False
            else:
                print(f"Umbral Market tooltips: stopped after {n} items ({e}).", file=sys.stderr)
                break
        if lines:
            tips[str(i)] = {"l": lines, "s": tooltips.SOURCE_UMBRAL_TIP, **({"e": 1} if estimated else {})}
            got += 1
        else:  # nothing there yet: keep what we have, try again later
            old = tips.get(str(i)) or {"l": [], "s": "n"}
            tips[str(i)] = {**old, "ut": now}
    left = sum(1 for i in seen if (tips.get(str(i)) or {}).get("s") not in ("b", tooltips.SOURCE_UMBRAL_TIP))
    print(f"Umbral Market full tooltips: {got} of {len(todo)} filled; {left} listed items still without a full tooltip.")
    return got


def umbral_names(payloads: dict[int, dict]) -> dict[int, list]:
    """Names and icons for every item listed in the given houses."""
    out: dict[int, list] = {}
    for payload in payloads.values():
        for item_id, info in umbral_rows(payload).items():
            out.setdefault(item_id, info)
    return out


# --------------------------------------------------------------------------
# Velocity, listings and sales per day (see velocity.py)
# --------------------------------------------------------------------------

LADDER_LEVELS = 25  # price levels of current listings kept per item and house


def track_velocity(history: dict, cache: dict, coverage: dict, hid: int, auctions: list[dict],
                   last_mod: str | None, hour: int, market: dict | None = None, variants: bool = False,
                   hours: dict | None = None) -> None:
    """variants=True: suffix-variant listings (variants.py), cached under -house id and
    left out of coverage and market totals, which the plain pass already counts.
    hours: meta "vhours", the one-hour diffs per house (hourly sales, velocity.py)."""
    import velocity
    snap = velocity.snapshot_hour(last_mod, hour)
    ckey = -hid if variants else hid
    prev = cache.get(ckey)
    if prev and prev.get("lm") == last_mod:
        return  # same snapshot as last run: nothing new to compare
    usable = prev is not None and 1 <= snap - prev["hour"] <= velocity.MAX_GAP_HOURS
    floors: dict = {}
    state, flows = velocity.diff(prev["state"] if usable else None, velocity.compact(auctions), snap, floors)
    cache[ckey] = {"hour": snap, "lm": last_mod, "state": state}
    what = "suffix variants" if variants else "items"
    if not usable:
        print(f"House {hid}: no usable previous snapshot for {what}; velocity starts next hour.")
        return
    day = snap // 24
    if not variants:
        velocity.add_coverage(coverage, hid, day)
    if market is not None and not variants:
        velocity.add_market(market, hid, day, flows)
    one_hour = snap - prev["hour"] == 1   # a two-hour diff counts for the day, not the hour of day
    if one_hour and hours is not None and not variants:
        velocity.add_hour(hours, hid, snap, flows)
    for item_id, flow in flows.items():
        entry = history[shard_of(item_id)].setdefault(str(item_id), {}).setdefault(str(hid), {})
        velocity.merge_rows(entry, day, flow)
        if one_hour:
            velocity.merge_hourly(entry, snap, flow[0], flow[3], flow[4], flow[1], floors.get(item_id))
    print(f"House {hid}: velocity for {len(flows)} {what} "
          f"({sum(f[0] for f in flows.values()):,} units sold, {sum(f[3] for f in flows.values()):,} expired).")


OWN_HOURS_ALL = 10 ** 6    # "plenty of our own tracking": seeds unused
SALES_WEIGHT_UNITS = 20   # units sold in 7 days at which market value is half sales, half listings
SALES_DAYS = 7
OWN_PRICE_MIN_SALES = 3   # own sales in a house (7 days) before their average price beats a seed's
PRICE_SANITY = 3          # a seed's sale price further than 3x from the listing value is ignored,
                          # and so is a day of our own sales averaging over 3x the listing value
SALES_HALF_LIFE = 24      # hours: a day's sales count half as much 24 hours later...
RECENT_MIN_SALES = 20     # ...once an item has this many sales; slower items weigh every day alike
SLOW_SALES_DAYS = 8       # and slower items use every day of sales we keep (velocity.KEEP_DAYS)
THROUGH_FULL = 0.5        # sell-through at or above which listings get their full say
THROUGH_MIN_SCALE = 0.25  # at the lowest sell-through, 5 units sold (not 20) make it half and half


def sale_price(rows: list, today: int, listing: int | None, hour: int | None = None) -> tuple:
    """(price, sold, sell_through) from our own velocity rows
    [day, sold, value, sure, expired, cancelled, ...] for blend_market.

    sold, sell_through: the last SALES_DAYS days; sell-through = sold / (sold + expired + cancelled).
    price: with RECENT_MIN_SALES or more sold, the average sale price with each day's sales weighted
    by recency, halving every SALES_HALF_LIFE hours from the middle of that day (today: the middle
    of the hours so far), so a price move shows within the day. With fewer, a plain volume-weighted
    average over every kept day (SLOW_SALES_DAYS), so a slow item's price rests on as many sales as
    we have rather than on whichever one was last. Either way a day whose average is over
    PRICE_SANITY x the listing value is left out (a misread cancel, or a price since collapsed)."""
    now = today * 24 + 23 if hour is None else hour
    keep = [r for r in rows if r[1] and not (listing and r[2] > PRICE_SANITY * listing * r[1])]
    week = [r for r in rows if r[0] > today - SALES_DAYS]
    sold = sum(r[1] for r in keep if r[0] > today - SALES_DAYS)
    gone = sum(r[1] + r[4] + r[5] for r in week)
    through = sum(r[1] for r in week) / gone if gone else None
    num = den = 0.0
    for r in keep:
        if sold >= RECENT_MIN_SALES:
            if r[0] <= today - SALES_DAYS:
                continue
            mid = (r[0] * 24 + now) / 2 if r[0] == today else r[0] * 24 + 12
            w = 0.5 ** (max(0.0, now - mid) / SALES_HALF_LIFE)
        else:
            if r[0] <= today - SLOW_SALES_DAYS:
                continue
            w = 1.0
        num += r[2] * w
        den += r[1] * w
    return (int(round(num / den)) if den else None), sold, through


def sales_weight(sold: float, through: float | None) -> float:
    """Weight on the sales part: sold / (sold + k), k = 20 units, scaled down by low sell-through
    once an item has RECENT_MIN_SALES sales. When most of what is listed expires or is pulled, the
    listings are not what the item trades at, so sales get more say: k = 20 at 50%+ sell-through,
    down to 5 at 12.5% or less. Under 20 sales k stays 20: a handful of sales of slow gear are
    often snipes of one mispriced listing (Fine Scimitar, Horde, Dec 12 2026: 17 "sold" averaging
    3s34 against 1g40 listed), so thin samples lean on the listings."""
    scale = 1.0
    if through is not None and sold >= RECENT_MIN_SALES:
        scale = min(1.0, max(THROUGH_MIN_SCALE, through / THROUGH_FULL))
    return sold / (sold + SALES_WEIGHT_UNITS * scale)


def blend_market(stats: dict, history: dict, hid: int, today: int, own_hours: int = OWN_HOURS_ALL,
                 hour: int | None = None) -> None:
    """Make market value sales-weighted, in place.

    listing value = average of the cheapest 15% of listed units (item_stats)
    sale price    = what buyers paid (sale_price): recency-weighted for items with 20+ sales in
                    7 days, a plain average over the 8 kept days for slower ones
    market value  = w * sale price + (1 - w) * listing value, capped at the listing value,
                    w = sold / (sold + k), k = 20 units, less when sell-through is under 50%
                    and the item has 20+ sales
    So an item with fewer than 3 sales in 7 days keeps its listing value, 20 units sold in a
    week makes it half and half (with 20+ sales, fewer if most listings don't sell), and 180 sold makes it 90%
    what buyers actually paid. The cap: buyers take the cheapest listings first, so once the
    price has fallen nobody pays last week's average any more (Deviate Scale, Horde, Dec 12
    2026: listed from 92c, cheapest 15% at 1.09s, 7-day sales averaging 1.66s, so market value
    showed 1.66s). Sales still pull it down when listings sit above what buyers pay.
    Each stats row becomes [min, market, median, units, listings, listing_value, sale_avg, sold_7d]
    plus a 9th field, the source of the sales part ("wa" or "tsm"), while the house has too
    little of our own tracking and an outside seed stands in (sales_seed.py). sale_avg is the
    plain 7-day average shown on the page.
    """
    import sales_seed
    for item_id, s in stats.items():
        listing = s[1]
        entry = (history[shard_of(item_id)].get(str(item_id)) or {}).get(str(hid)) or {}
        rows = entry.get("v") or []
        sold = value = 0
        for r in rows:
            if r[0] > today - SALES_DAYS and r[1] and not (listing and r[2] > PRICE_SANITY * listing * r[1]):
                sold += r[1]
                value += r[2]
        sale_avg = int(round(value / sold)) if sold else None
        price, _, through = sale_price(rows, today, listing, hour)
        src = None
        sd = sales_seed.effective(entry, own_hours, today)
        if sd and sd[1] > 0:
            # The seed gives volume. Its price is TSM's US-wide average (WoWAuctions rows carry
            # it too), which can be far off this house: Fused Wiring sold for ~2g in Horde while
            # TSM said 13s. So the price is our own whenever we've seen a few sales here, else
            # the seed's only if it is within 3x of what is listed now.
            seed_avg = sd[4]
            if sold >= OWN_PRICE_MIN_SALES:
                pass                          # our own price (and sell-through) stand
            elif seed_avg and listing and listing / PRICE_SANITY <= seed_avg <= listing * PRICE_SANITY:
                sale_avg = price = seed_avg
                through = sd[2]
            else:
                sale_avg = price = None
            sold, src = int(round(sd[1] * SALES_DAYS)), sd[5]
        # Our own sales count only from OWN_PRICE_MIN_SALES on (as on the page): one or two
        # odd sales (a cheap stack bought out, a misread gear listing) shouldn't move it.
        if price and sold and (src or sold >= OWN_PRICE_MIN_SALES):
            w = sales_weight(sold, through)
            s[1] = min(listing, int(round(w * price + (1 - w) * listing)))
        s[5:] = [listing, sale_avg, sold] + ([src] if src else [])


def set_listings(history: dict, ladders_by_house: dict) -> None:
    """Store the cheapest price levels of current listings in each item's history entry."""
    for shard in history.values():
        for entry in shard.values():
            for hid in ladders_by_house:
                e = entry.get(str(hid))
                if e:
                    e.pop("l", None)
    for hid, lad in ladders_by_house.items():
        for item_id, levels in lad.items():
            entry = history[shard_of(item_id)].setdefault(str(item_id), {}).setdefault(str(hid), {})
            entry["l"] = levels[:LADDER_LEVELS]


def own_hours(coverage: dict, hid: int, today: int, days: int = 7) -> int:
    return sum(n for d, n in (coverage or {}).get(str(hid), []) if d > today - days)


def seeded_sales(history: dict, hid: int, today: int) -> dict[int, list]:
    """{item: seed row} for one house (sales_seed.py), whatever our own coverage."""
    out = {}
    for shard in history.values():
        for item_id, entry in shard.items():
            sd = (entry.get(str(hid)) or {}).get("sd")
            if sd and sd[0] >= today - 3:
                out[int(item_id)] = sd
    return out


def sold_per_day(history: dict, coverage: dict, house_ids: list[int], today: int, days: int = 7,
                 sources: dict | None = None) -> dict:
    """{house: {item: units sold per day}} over the last `days` days. Until a house has
    sales_seed.OWN_MIN_HOURS of our own tracking, outside figures stand in (sources[house]
    says "seed"); with neither, None for that house."""
    import sales_seed
    out = {}
    for hid in house_ids:
        hours = own_hours(coverage, hid, today, days)
        # Outside figures (WoWAuctions, this house) only fill in for items they cover;
        # everything else uses our own snapshots, short as they may be.
        seed = seeded_sales(history, hid, today) if hours < sales_seed.OWN_MIN_HOURS else {}
        if hours < 6 and not seed:
            out[hid] = None
            continue
        if sources is not None:
            sources[hid] = "seed" if seed else "own"
        per = {}
        if hours >= 6:
            for shard in history.values():
                for item_id, entry in shard.items():
                    rows = (entry.get(str(hid)) or {}).get("v")
                    if rows:
                        sold = sum(r[1] for r in rows if r[0] > today - days)
                        # Under 3 sales seen: too few for a per-day figure (liquidity.MIN_SALES).
                        if sold >= 3 and ":" not in str(item_id):
                            per[int(item_id)] = sold * 24 / hours
        per.update({i: sd[1] for i, sd in seed.items()})
        out[hid] = per
    return out


def classic_same_day(args) -> dict | None:
    """classic_points.json: carried forward from the live site, topped up from Warcraft Maps."""
    import classic_outlook
    prev = None
    if args.base_url:
        try:
            body, _ = http_get(args.base_url.rstrip("/") + f"/data/classic_points.json?t={int(time.time())}", timeout=60)
            prev = json.loads(body)
        except HTTPError as e:
            if e.status != 404:
                raise
    try:
        return classic_outlook.update(prev, http_get)
    except Exception as e:  # the site being down only skips a day; keep what we have
        print(f"Classic same-day prices: fetch failed ({e}); keeping the last ones.", file=sys.stderr)
        return prev


def retail_launches(args, client_id: str | None, client_secret: str | None) -> dict | None:
    import invest
    import launch_history
    prev = None
    if args.base_url:
        try:
            body, _ = http_get(args.base_url.rstrip("/") + f"/data/retail_launches.json?t={int(time.time())}", timeout=60)
            prev = json.loads(body)
        except HTTPError as e:
            if e.status != 404:
                raise
    notes = invest.load_notes()
    key = os.environ.get("UNDERMINE_API_KEY")
    if not launch_history.needs_fetch(prev, notes, args.refresh_retail):
        return prev
    if not key:
        print("Retail launch history: set the UNDERMINE_API_KEY secret to fetch it.")
        return prev
    return launch_history.build(notes, http_get, key, "us")


def own_sale_avg(history: dict, item_id: int, hid: int, today: int) -> int | None:
    """Average price of our own counted sales of an item in a house over 7 days, given a few."""
    entry = (history[shard_of(item_id)].get(str(item_id)) or {}).get(str(hid)) or {}
    rows = [r for r in entry.get("v") or [] if r[0] > today - SALES_DAYS]
    sold = sum(r[1] for r in rows)
    return int(round(sum(r[2] for r in rows) / sold)) if sold >= OWN_PRICE_MIN_SALES else None


def seed_market(history: dict, hid: int, today: int, n: int = 10) -> dict | None:
    """Gold traded per day in one house from outside sales figures:
    {"value": copper/day, "units": units/day, "top": [[item, copper/day, units/day], ...], "src": {...}}."""
    rows, srcs = [], {}
    for item_id, sd in seeded_sales(history, hid, today).items():
        avg = own_sale_avg(history, item_id, hid, today) or sd[4]  # our own price in this house first
        if sd[1] and avg:
            rows.append([item_id, round(sd[1] * avg), round(sd[1], 1)])
            srcs[sd[5]] = srcs.get(sd[5], 0) + 1
    if not rows:
        return None
    rows.sort(key=lambda x: -x[1])
    return {"value": sum(r[1] for r in rows), "units": round(sum(r[2] for r in rows)), "top": rows[:n], "src": srcs}


SEED_CANDIDATES = 150


def seed_candidates(latest_prev: dict) -> list[int]:
    """Items worth per-house WoWAuctions sales: the Invest tab's items, then the most-listed items."""
    import invest
    try:
        ids = [n["id"] for n in invest.load_notes().get("items", [])]
    except Exception:
        ids = []
    by_units = sorted(((sum(p[3] for p in per if p), int(i)) for i, per in (latest_prev.get("items") or {}).items()),
                      reverse=True)
    for _, i in by_units:
        if len(ids) >= SEED_CANDIDATES:
            break
        if i not in ids:
            ids.append(i)
    return ids


def update_patchnotes(args, out: Path, items: dict, history: dict, house_ids: list[int], hour: int, now: int,
                      recipes: dict | None = None) -> dict:
    import patchnotes
    prev = None
    if args.base_url:
        try:
            body, _ = http_get(args.base_url.rstrip("/") + f"/data/patchnotes_src.json?t={int(time.time())}", timeout=60)
            prev = json.loads(body)
        except HTTPError as e:
            if e.status != 404:
                raise
    fresh = [] if args.no_patchnotes else patchnotes.fetch_articles(lambda u, h: http_get(u, h, retries=2, timeout=60))
    articles = patchnotes.merge_articles((prev or {}).get("articles"), fresh)
    if prev is not None:
        patchnotes.stamp_seen(prev.get("articles"), articles, hour)
    write_json(out / "patchnotes_src.json", {"updatedAt": now, "articles": articles})
    pn = patchnotes.build(articles, items, history, SHARDS, house_ids, hour // 24, now, recipes)
    write_json(out / "patchnotes.json", pn)
    n = sum(1 for x in pn["notes"] if x["items"])
    print(f"Patch notes: {len(fresh)} articles fetched, {len(pn['notes'])} notes, {n} naming auction house items.")
    return pn


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, separators=(",", ":")))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", default="site", help="site folder; data goes in <site>/data")
    ap.add_argument("--base-url", default=os.environ.get("PAGES_URL"), help="live GitHub Pages URL")
    ap.add_argument("--region", default=os.environ.get("REGION", "us"))
    ap.add_argument("--ruleset", type=int, default=int(os.environ.get("RULESET", "2")))
    ap.add_argument("--houses", default=os.environ.get("HOUSES", "114:Horde,111:Alliance,117:Blackwater"))
    ap.add_argument("--max-class-lookups", type=int, default=int(os.environ.get("MAX_CLASS_LOOKUPS", "5000")))
    ap.add_argument("--max-tooltip-lookups", type=int, default=int(os.environ.get("MAX_TOOLTIP_LOOKUPS", "1500")))
    ap.add_argument("--max-item-lookups", type=int, default=int(os.environ.get("MAX_ITEM_LOOKUPS", "3000")))
    ap.add_argument("--no-fallback", action="store_true", help="skip the Umbral Market name fallback")
    ap.add_argument("--backfill", action="store_true", default=os.environ.get("BACKFILL") == "true",
                    help="seed daily history from Umbral Market's 90-day house history")
    ap.add_argument("--max-umbral-tooltips", type=int, default=int(os.environ.get("MAX_UMBRAL_TOOLTIPS", "500")),
                    help="full tooltips per run from Umbral Market for items Blizzard lacks")
    ap.add_argument("--max-vendor-prices", type=int, default=int(os.environ.get("MAX_VENDOR_PRICES", "250")),
                    help="vendor sell prices per run from Umbral Market's tooltips (for deposits)")
    ap.add_argument("--refresh-retail", action="store_true", default=os.environ.get("REFRESH_RETAIL") == "true",
                    help="fetch retail launch history from Undermine Exchange again")
    ap.add_argument("--listings-cache", default=os.environ.get("LISTINGS_CACHE"),
                    help="file holding last hour's listings between runs (enables velocity)")
    ap.add_argument("--no-patchnotes", action="store_true", help="don't fetch Blizzard hotfix and patch notes")
    ap.add_argument("--max-recipe-calls", type=int, default=int(os.environ.get("MAX_RECIPE_CALLS", "1500")))
    ap.add_argument("--wait-for-fresh", type=float, default=float(os.environ.get("WAIT_FOR_FRESH_MINUTES", "0")),
                    help="minutes to keep re-checking a house that Blizzard hasn't republished yet")
    ap.add_argument("--remarket-dir", default=os.environ.get("REMARKET_DIR"),
                    help="folder with listing.json from collector/remarket.py: rebuild past market values")
    ap.add_argument("--gapfill-dir", default=os.environ.get("GAPFILL_DIR"),
                    help="folder with points.json from collector/gapfill.py to merge into history")
    args = ap.parse_args()

    out = Path(args.site) / "data"
    houses = parse_houses(args.houses)
    state = load_published(args.base_url)
    meta = state["meta"] or {}
    items: dict = state["items"]
    missing: dict = state["missing"]
    tips: dict = state["tooltips"]
    history: dict = state["history"]
    import variants
    vhistory: dict = state["vhistory"]
    suffix_names = variants.load_names(state["variants"])
    suffix_items = variants.known_items(state["variants"])
    vstats_by_house: dict[int, dict | None] = {}
    p10s_by_house: dict[int, dict] = {}
    vladders: dict[int, dict] = {}

    if args.backfill:
        from backfill import backfill_history
        backfill_history(history, houses, args.region, SHARDS, http_get, USER_AGENT)

    gap_points = Path(args.gapfill_dir) / "points.json" if args.gapfill_dir else None
    if gap_points and gap_points.exists():
        from gapfill import merge_gapfill
        added = merge_gapfill(history, json.loads(gap_points.read_text()), SHARDS)
        print(f"Gap fill: merged {added} hourly points from Umbral Market.")

    # Past market values recomputed with today's formula (remarket.py, from remarket.yml).
    remarket_file = Path(args.remarket_dir) / "listing.json" if args.remarket_dir else None
    if remarket_file and remarket_file.exists():
        from remarket import apply_remarket
        changed = apply_remarket(history, json.loads(remarket_file.read_text()), SHARDS)
        print(f"Market value rebuild: {changed} past hourly points recomputed.")

    client_id = os.environ.get("BLIZZARD_CLIENT_ID")
    client_secret = os.environ.get("BLIZZARD_CLIENT_SECRET")
    now = int(time.time())
    hour = now // 3600

    import crafting
    import velocity
    umbral_payloads = None
    cache = velocity.load_cache(args.listings_cache)
    coverage = dict(meta.get("velocity") or {})
    market = dict(meta.get("market") or {})
    vhours = dict(meta.get("vhours") or {})
    xsince = meta.get("xsince") or hour   # first hour hourly expiries ("x" rows) were recorded
    fxsince = meta.get("fxsince") or hour  # first hour expiries at the floor (velocity.diff floor_out) were recorded
    ladders_by_house: dict[int, dict] = {}
    spreads_by_house: dict[int, dict] = {}
    bids_by_house: dict[int, dict] = {}
    vbids_by_house: dict[int, dict] = {}
    recipe_book = {}
    if args.base_url and meta:
        try:
            body, _ = http_get(args.base_url.rstrip("/") + f"/data/recipes.json?t={now}", timeout=60)
            recipe_book = json.loads(body)
        except HTTPError:
            recipe_book = {}

    latest_prev = {}
    if args.base_url and meta:
        try:
            body, _ = http_get(args.base_url.rstrip("/") + f"/data/latest.json?t={now}")
            latest_prev = json.loads(body)
        except HTTPError:
            latest_prev = {}

    if not client_id or not client_secret:
        print("BLIZZARD_CLIENT_ID / BLIZZARD_CLIENT_SECRET not set: republishing existing data only.")
        if not meta:
            meta = {"status": "waiting for Blizzard API credentials"}
        stats_by_house = None
    else:
        api = Blizzard(client_id, client_secret, args.region)
        # Outside sales figures for houses with little of our own tracking yet (sales_seed.py).
        today = hour // 24
        hours_by_house = {hid: own_hours(coverage, hid, today) for hid, _ in houses}
        if not args.no_fallback:
            try:
                import sales_seed
                if min(hours_by_house.values()) < sales_seed.OWN_MIN_HOURS:
                    umbral_payloads = umbral_items(args.region, args.ruleset, houses)
                    sales_seed.refresh(history, SHARDS, houses, umbral_payloads, seed_candidates(latest_prev),
                                       args.region, args.ruleset, today, http_get, USER_AGENT, hours_by_house)
            except Exception as e:  # an extra: never let it stop the price update
                print(f"Sales seed failed: {e}", file=sys.stderr)
        stats_by_house = {}
        house_meta = {h["id"]: h for h in meta.get("houses", [])}
        # Scheduled runs start just after Blizzard's usual publish time (~:30).
        # If a house hasn't been republished yet, check again every minute
        # until it has, or until the wait runs out.
        deadline = time.monotonic() + args.wait_for_fresh * 60
        for hid, name in houses:
            prev = house_meta.get(hid, {})
            try:
                auctions, last_mod = scan_house(api, args.ruleset, hid)
                while (prev.get("lastModified") and last_mod == prev["lastModified"]
                       and time.monotonic() + 60 < deadline):
                    print(f"House {hid} {name} not republished yet (still {last_mod}); checking again in 60 s.")
                    time.sleep(60)
                    auctions, last_mod = scan_house(api, args.ruleset, hid)
            except HTTPError as e:
                print(f"House {hid} ({name}) failed: {e}", file=sys.stderr)
                stats_by_house[hid] = None
                vstats_by_house[hid] = None
                continue
            p10s = {}
            stats = item_stats(auctions, p10s)
            fresh = last_mod != prev.get("lastModified") or not prev
            ladders_by_house[hid] = crafting.ladders(auctions)
            if args.listings_cache:
                try:
                    track_velocity(history, cache, coverage, hid, auctions, last_mod, hour, market, hours=vhours)
                except Exception as e:  # velocity is an extra: never let it stop the price update
                    print(f"Velocity for house {hid} failed: {e}", file=sys.stderr)
            blend_market(stats, history, hid, hour // 24, hours_by_house.get(hid, 0), hour=hour)
            # The same, per random-suffix variant ("Woven Pants of the Bear"), in vhistory.
            try:
                vauctions = variants.variant_auctions(auctions, suffix_items)
                vstats = item_stats(vauctions)
                vladders[hid] = crafting.ladders(vauctions)
                if args.listings_cache:
                    track_velocity(vhistory, cache, coverage, hid, vauctions, last_mod, hour, variants=True)
                blend_market(vstats, vhistory, hid, hour // 24, hour=hour)
                vstats_by_house[hid] = vstats
                if fresh:
                    for key, s in vstats.items():
                        entry = vhistory[shard_of(key)].setdefault(key, {}).setdefault(str(hid), {})
                        merge_history(entry, hour, s, VARIANT_KEEP_HOURS)
            except Exception as e:  # an extra: never let it stop the price update
                print(f"Suffix variants for house {hid} failed: {e}", file=sys.stderr)
                vstats_by_house[hid] = None
            try:  # current bids on gear, per item (bids.py)
                import bids
                bids_by_house[hid] = bids.house(auctions)
                vbids_by_house[hid] = bids.house(auctions, lambda a: variants.variant_key(a.get("item") or {}))
            except Exception as e:  # an extra: never let it stop the price update
                print(f"Bids for house {hid} failed: {e}", file=sys.stderr)
            try:  # same-house flips: cheap layers and gear bids (spreads.py)
                import spreads
                spreads_by_house[hid] = spreads.house(auctions, stats, vstats_by_house.get(hid) or {}, CUTS.get(name, 0.05))
            except Exception as e:  # an extra: never let it stop the price update
                print(f"Spreads for house {hid} failed: {e}", file=sys.stderr)
            print(f"House {hid} {name}: {len(auctions)} listings, {len(stats)} items, "
                  f"Last-Modified {last_mod} ({'new' if fresh else 'unchanged'})")
            stats_by_house[hid] = stats
            p10s_by_house[hid] = p10s
            house_meta[hid] = {
                "id": hid, "name": name, "cut": CUTS.get(name, 0.05),
                "lastModified": last_mod, "scannedAt": now,
                "listings": len(auctions), "items": len(stats),
            }
            if fresh:
                for item_id, s in stats.items():
                    shard = history[item_id % SHARDS]
                    entry = shard.setdefault(str(item_id), {}).setdefault(str(hid), {})
                    merge_history(entry, hour, s, p10=p10s_by_house.get(hid, {}).get(item_id))
        meta = {
            "region": args.region, "ruleset": args.ruleset, "updatedAt": now,
            "houses": [house_meta[h] for h, _ in houses if h in house_meta],
            "shards": SHARDS, "velocity": coverage, "market": market, "vhours": vhours, "xsince": xsince,
            "fxsince": fxsince,
        }
        set_listings(history, ladders_by_house)
        set_listings(vhistory, vladders)
        try:
            import bids
            bids.store(history, bids_by_house, hour, shard_of)
            bids.store(vhistory, vbids_by_house, hour, shard_of)
            print("Bids: " + ", ".join(f"house {h} {sum(len(v) for v in b.values())} auctions on {len(b)} items"
                                      for h, b in bids_by_house.items()))
        except Exception as e:
            print(f"Bid history failed: {e}", file=sys.stderr)
        if not args.no_fallback:
            seen_keys = set()
            for vs in vstats_by_house.values():
                seen_keys.update(vs or ())
            n = variants.refresh_names(suffix_names, seen_keys, args.region, http_get, USER_AGENT)
            if n:
                print(f"Suffix names: {n} new from Umbral Market.")
        try:
            recipe_book = crafting.refresh(api, recipe_book, now, args.max_recipe_calls, HTTPError)
            if not args.no_fallback:
                crafting.refresh_skills(recipe_book, now, http_get, USER_AGENT)
        except Exception as e:
            print(f"Recipe refresh failed: {e}", file=sys.stderr)

        # Item names and icons for anything new.
        seen = set()
        for s in stats_by_house.values():
            if s:
                seen.update(s.keys())
        todo = [
            i for i in sorted(seen)
            if str(i) not in items and now - missing.get(str(i), 0) > MISSING_RETRY_HOURS * 3600
        ][: args.max_item_lookups]
        if todo:
            with ThreadPoolExecutor(8) as pool:
                results = list(pool.map(lambda i: (i, lookup_item(api, i, tips)), todo))
            found = 0
            for i, info in results:
                if info:
                    items[str(i)] = info
                    missing.pop(str(i), None)
                    found += 1
                else:
                    missing[str(i)] = now
            print(f"Item lookups: {found} found, {len(todo) - found} missing from Blizzard's item data.")

        # Tooltip text for items named before tooltips were collected (or by the
        # fallback): a capped batch per run until every listed item has one.
        tip_todo = [
            i for i in sorted(seen)
            if str(i) in items and (str(i) not in tips or (tips[str(i)].get("s") != "b"
                                                           and now - tips[str(i)].get("t", 0) > MISSING_RETRY_HOURS * 3600))
        ][: args.max_tooltip_lookups]
        if tip_todo:
            with ThreadPoolExecutor(8) as pool:
                got = list(pool.map(lambda i: (i, fetch_tooltip(api, i)), tip_todo))
            n = 0
            for i, lines in got:
                if lines is not None:
                    tips[str(i)] = {"l": lines, "s": "b"}
                    n += 1
                else:  # not in Blizzard's data: keep any fallback lines, retry in a week
                    tips[str(i)] = {"l": (tips.get(str(i)) or {}).get("l") or [], "s": (tips.get(str(i)) or {}).get("s") or "n", "t": now}
            print(f"Tooltip lookups: {n} of {len(tip_todo)} found in Blizzard's item data.")

        # Blizzard's Forever item data is missing many items. Fill names and
        # icons for those from Umbral Market's per-house item lists.
        unnamed = [i for i in seen if str(i) not in items or not items[str(i)][4] or not items[str(i)][2]]
        if unnamed and not args.no_fallback:
            try:
                if umbral_payloads is None:
                    umbral_payloads = umbral_items(args.region, args.ruleset, houses)
                extra = umbral_names(umbral_payloads)
            except Exception as e:  # a fallback outage must never break the run
                print(f"Umbral Market name lookup failed: {e}", file=sys.stderr)
                extra = {}
            filled = icons = classed = 0
            for i in unnamed:
                info = extra.get(i)
                if not info:
                    continue
                if str(i) not in items:
                    items[str(i)] = info
                    missing.pop(str(i), None)
                    filled += 1
                    continue
                have = items[str(i)]
                if not have[4] and info[4]:
                    have[4] = info[4]
                    icons += 1
                if not have[2] and info[2]:  # category from Umbral's class ids (Forever-only items)
                    have[2], have[3] = info[2], info[3]
                    classed += 1
            still = sum(1 for i in seen if str(i) not in items)
            print(f"Umbral Market fallback: {filled} names, {icons} icons and {classed} categories filled; "
                  f"{still} items still unnamed.")

        # Category for items named without one (the Umbral fallback): Blizzard's Forever, then Classic Era, item data,
        # then Wowhead's Classic XML (classify.py). A failed item is retried after a week; the try time
        # is kept in items_missing.json as "c<id>" (items[id][5] is the item level).
        if not args.no_fallback:
            try:
                import classify

                def classic_item(i):
                    # Forever's own data first: Blizzard keeps adding items the first lookup missed
                    # (Season of Discovery potions, Waylaid Crates), then Classic Era's.
                    for ns in ("static-forever", "static-classic1x"):
                        try:
                            item, _ = api.get(f"/data/wow/item/{i}", ns)
                            if classify.from_blizzard(item):
                                return item
                        except HTTPError as e:
                            if e.status != 404:
                                raise
                    return None
                cls_todo = [
                    i for i in sorted(seen)
                    if str(i) in items and not items[str(i)][2]
                    and now - missing.get(f"c{i}", 0) > MISSING_RETRY_HOURS * 3600
                ][: args.max_class_lookups]
                if cls_todo:
                    with ThreadPoolExecutor(8) as pool:
                        got = list(pool.map(lambda i: (i, classify.lookup(i, classic_item, http_get)), cls_todo))
                    by_src = {"b": 0, "w": 0}
                    for i, (cs, src) in got:
                        if cs:
                            items[str(i)][2], items[str(i)][3] = cs
                            missing.pop(f"c{i}", None)
                            by_src[src] += 1
                        else:
                            missing[f"c{i}"] = now
                    left = sum(1 for i in seen if str(i) in items and not items[str(i)][2])
                    print(f"Item categories: {by_src['b']} from Blizzard item data, {by_src['w']} from Wowhead, "
                          f"{len(cls_todo) - sum(by_src.values())} not found; {left} listed items still without a category.")
            except Exception as e:  # an extra: never let it stop the price update
                print(f"Item category lookup failed: {e}", file=sys.stderr)

        # Items Blizzard lacks get a minimal tooltip (levels) from Umbral's item lists.
        if umbral_payloads:
            import tooltips
            levels: dict = {}
            for payload in umbral_payloads.values():
                for k, v in tooltips.umbral_levels(payload).items():
                    levels.setdefault(k, v)
            want = {i: levels[i] for i in seen if i in levels
                    and (tips.get(str(i)) or {}).get("s") not in ("b", tooltips.SOURCE_UMBRAL_TIP)}
            for k, lines in tooltips.from_umbral(want).items():
                tips[str(k)] = {"l": lines, "s": tooltips.SOURCE_UMBRAL, "t": (tips.get(str(k)) or {}).get("t", 0)}
            print(f"Umbral Market tooltips: {len(want)} items without Blizzard data get levels.")

        # Full tooltips for items Blizzard has no record of, from Umbral's tooltip API.
        if not args.no_fallback and args.max_umbral_tooltips > 0:
            try:
                fill_umbral_tooltips(tips, seen, now, args.max_umbral_tooltips)
            except Exception as e:  # an extra: never let it stop the price update
                print(f"Umbral Market full tooltips failed: {e}", file=sys.stderr)

    # Latest snapshot: {item: [[min, mkt, median, units, listings] | null per house]}
    house_ids = [h for h, _ in houses]
    if stats_by_house is not None:
        prev_items = latest_prev.get("items", {}) if latest_prev.get("houses") == house_ids else {}
        combined: dict[str, list] = {}
        all_ids = set()
        for hid in house_ids:
            s = stats_by_house.get(hid)
            if s is not None:
                all_ids.update(s.keys())
        all_ids.update(int(k) for k in prev_items)
        for item_id in all_ids:
            row = []
            for idx, hid in enumerate(house_ids):
                s = stats_by_house.get(hid)
                if s is None:  # house failed this hour: keep last known values
                    old = prev_items.get(str(item_id))
                    row.append(old[idx] if old else None)
                else:
                    row.append(s.get(item_id))
            if any(row):
                combined[str(item_id)] = row
        latest = {"houses": house_ids, "updatedAt": now, "items": combined}
    else:
        latest = latest_prev or {"houses": house_ids, "updatedAt": None, "items": {}}

    for hist, keep in ((history, HOURLY_KEEP_HOURS), (vhistory, VARIANT_KEEP_HOURS)):
        for shard in hist.values():
            for entry in shard.values():
                for house_entry in entry.values():
                    prune_history(house_entry, hour, keep)
                    velocity.prune_rows(house_entry, hour // 24)
                    velocity.prune_hourly(house_entry, hour)
    # A suffix variant with nothing left in any house leaves the files.
    for shard in vhistory.values():
        for key in [k for k, e in shard.items() if not any(x.get("h") or x.get("d") or x.get("v") or x.get("s") or x.get("x") or x.get("l") for x in e.values())]:
            del shard[key]

    trends = {}
    for item_id in latest["items"]:
        entry = history[shard_of(item_id)].get(item_id)
        t = item_trend(entry, house_ids, hour) if entry else None
        if t:
            t.append(week_changes(entry, house_ids, hour))  # [3]: 7-day change per house
            t.append(hour_changes(entry, house_ids, hour))  # [4]: 1-hour change per house
            trends[item_id] = t

    # Investment considerations: signals from this history plus the research notes.
    # Optional extra: a failure here must never stop the price update.
    # Classic's price on the same day after launch, one point a day (classic_outlook.py).
    classic = None
    try:
        classic = classic_same_day(args)
        if classic:
            write_json(out / "classic_points.json", classic)
    except Exception as e:
        print(f"Classic same-day prices failed: {e}", file=sys.stderr)
    try:
        import invest
        write_json(out / "invest.json", invest.build(history, SHARDS, house_ids, hour // 24, invest.load_notes(),
                                                   meta.get("velocity"), classic))
    except Exception as e:
        print(f"Investment signals failed: {e}", file=sys.stderr)

    # Blizzard hotfix and patch notes, matched to items (patchnotes.py). The parsed
    # articles are carried forward from the live site, so a failed fetch or an article
    # that dropped off the news feed loses nothing. Never stops the update.
    patch = None
    try:
        patch = update_patchnotes(args, out, items, history, house_ids, hour, now, recipe_book)
    except Exception as e:
        print(f"Patch notes failed: {e}", file=sys.stderr)

    # Retail prices around expansion launches (Undermine Exchange), for the Invest
    # tab. Past launches don't change, so it is carried forward from the live site
    # and fetched only when the notes name something new. Never stops the update.
    try:
        retail = retail_launches(args, client_id, client_secret)
        if retail:
            write_json(out / "retail_launches.json", retail)
    except Exception as e:
        print(f"Retail launch history failed: {e}", file=sys.stderr)

    # Crafting profit per house: recipes x current listings x sales per day.
    if recipe_book.get("recipes"):
        write_json(out / "recipes.json", recipe_book)
    # Pricing engine (engine.py): fair price, 1- and 3-day forecasts with a range, engine buys. Runs before
    # crafting, which sells products at the fair price. Vendor prices: last run's (refreshed further down).
    eng = None
    try:
        import engine
        import vendor as vendor_mod
        import patchnotes
        t_eng = time.monotonic()

        def last_price(iid):
            sh = history.get(iid % SHARDS) or history.get(str(iid % SHARDS)) or {}
            return patchnotes._last_price(sh.get(str(iid)), house_ids)
        shock = engine.shocks(patch, recipe_book, hour, last_price)
        trk = state.get("engine_track")
        eb = engine.bias(trk, history, SHARDS, hour)
        raw = {}
        eng = engine.build(history, SHARDS, houses, hour, items, vendor_mod.with_seed(state.get("vendor")),
                           {h["name"]: h.get("cut", 0.05) for h in meta.get("houses", [])}, shock=shock,
                           bias=eb, raw_out=raw)
        write_json(out / "engine.json", eng)
        write_json(out / "engine_track.json", engine.track(trk, raw, hour))
        print(f"Engine bias correction ({'on' if engine.BIAS_ON else 'off'}): 1 day {eb['24']}, 3 days {eb['72']} "
              f"from {eb['snaps']} snapshots.")
        print(f"Engine: {len(eng['items'])} items, {len(eng['shocks'])} reset by a hotfix, buys "
              + ", ".join(f"{h} {len(b)}" for h, b in eng["buys"].items())
              + f" ({time.monotonic() - t_eng:.0f} s).")
    except Exception as e:
        print(f"Engine failed: {e}", file=sys.stderr)
    if recipe_book.get("recipes") and ladders_by_house:
        try:
            sources = {}
            sold = sold_per_day(history, coverage, house_ids, hour // 24, sources=sources)
            cuts = {h["id"]: h.get("cut", 0.05) for h in meta.get("houses", [])}
            craft = crafting.build(recipe_book, ladders_by_house, sold, cuts, house_ids, hour,
                                   fair=engine.fair_prices(eng) if eng else None)
            craft["sold_src"] = {str(h): v for h, v in sources.items()}  # "own" or "seed" (TSM / WoWAuctions)
            write_json(out / "crafting.json", craft)
            write_json(out / "crafting-books.json", crafting.books(craft["recipes"], ladders_by_house, house_ids, hour))
        except Exception as e:
            print(f"Crafting profit failed: {e}", file=sys.stderr)
    velocity.save_cache(args.listings_cache, cache)

    # Gold traded: whole-house daily totals (kept in meta) plus top sellers by gold.
    try:
        today = hour // 24
        top = {}
        seeded = {}
        import sales_seed
        for hid in house_ids:
            hrs = own_hours(coverage, hid, today)
            if hrs < 6:  # WoWAuctions covers few items: only before any tracking of our own
                est = seed_market(history, hid, today)
                if est:
                    seeded[str(hid)] = est
                    top[str(hid)] = est["top"]
                    continue
            top[str(hid)] = velocity.top_sellers(history, hid, hrs, today)
        write_json(out / "market.json", {"houses": house_ids, "hour": hour, "days": meta.get("market") or {},
                                         "top": top, "seed": seeded})
    except Exception as e:
        print(f"Market totals failed: {e}", file=sys.stderr)

    write_json(out / "meta.json", meta)
    write_json(out / "trends.json", {"houses": house_ids, "hour": hour, "items": trends})
    try:  # optional extra: never let it stop the price update
        import heatmap
        write_json(out / "heatmap.json", heatmap.market_heatmap(history, house_ids, hour))
    except Exception as e:
        print(f"Market heatmap failed: {e}", file=sys.stderr)
    write_json(out / "latest.json", latest)
    liq = None
    try:  # liquidity per item and house, for weighting flips by how fast they sell
        import liquidity
        import sales_seed
        today = hour // 24
        cov = {hid: own_hours(coverage, hid, today) for hid in house_ids}
        liq = liquidity.build(
            history, cov, house_ids, (latest.get("items") or {}).keys(), today, sales_seed.OWN_MIN_HOURS,
            lambda e, hrs: sales_seed.effective(e, hrs, today), vhours=meta.get("vhours"), hour=hour)
        write_json(out / "liquidity.json", liq)
    except Exception as e:
        print(f"Liquidity failed: {e}", file=sys.stderr)
    # Vendor sell prices, which set auction deposits (vendor.py). An extra: never stops the update.
    import vendor
    prices = vendor.with_seed(state.get("vendor"))
    if not args.no_fallback and args.max_vendor_prices > 0:
        def tip(i):
            body, _ = http_get(f"{UMBRAL_API}/item/{i}/tooltip", {"User-Agent": USER_AGENT}, retries=1, timeout=30)
            return json.loads(body)
        try:
            got = vendor.fill(prices, vendor.todo(prices, latest.get("items") or {}, args.max_vendor_prices),
                              tip, time.sleep, UMBRAL_TIP_DELAY)
            print(f"Vendor prices: {got} added, {len(prices)} known.")
        except Exception as e:
            print(f"Vendor prices stopped: {e}", file=sys.stderr)
    write_json(out / "vendor.json", prices)


    dips = None
    if spreads_by_house:
        try:
            import spreads
            try:  # dips under the usual lowest buyout (dips.py), from the history just updated
                import dips as dips_mod
                dips = dips_mod.build(history, house_ids, hour // 24)
            except Exception as e:
                print(f"Dips failed: {e}", file=sys.stderr)
            sig = None
            try:  # lone snipes and 24h medians for F3 and F4 (signals.py)
                import signals
                sig = signals.build(history, house_ids, hour)
                write_json(out / "refs.json", {"houses": house_ids, "hour": hour, "items": sig["refs"]})
            except Exception as e:
                print(f"Signals failed: {e}", file=sys.stderr)
            write_json(out / "spreads.json", spreads.build(spreads_by_house, house_ids, hour, dips, sig and sig["snipes"]))
        except Exception as e:
            print(f"Spreads failed: {e}", file=sys.stderr)
    # Market bulletin (bulletin.py): a rolling "last 6 hours" edition every run, plus the morning,
    # afternoon and evening editions (US Central) when one is due. Never stops the update.
    try:
        import bulletin
        pn = json.loads((out / "patchnotes.json").read_text()) if (out / "patchnotes.json").exists() else None
        bl = bulletin.update(state.get("bulletin"), hour, now, lambda a, b, say=None: bulletin.build_edition(
            history, items, houses, liq, meta.get("vhours"), dips, pn, a, b, say, engine=eng), bulletin.index_series(history, houses, liq, hour),
            bulletin.patch_articles(pn, history, items, houses, liq, hour) if pn else None)
        write_json(out / "bulletin.json", bl)
        print(f"Bulletin: {len(bl['editions'])} editions; latest: {bl['editions'][0]['id'] if bl['editions'] else '-'}.")
    except Exception as e:
        print(f"Bulletin failed: {e}", file=sys.stderr)
    if ladders_by_house:
        try:  # the cheap end of each house's listings, for "how many to buy" on Faction gaps (gaps.py)
            import gaps
            names = {h: n for h, n in houses}
            lad = {h: {**ladders_by_house.get(h, {}), **vladders.get(h, {})} for h in ladders_by_house}
            st = {h: {**(stats_by_house.get(h) or {}), **(vstats_by_house.get(h) or {})} for h in ladders_by_house}
            g = gaps.build(lad, st, names, {h: CUTS.get(n, 0.05) for h, n in houses}, house_ids, hour)
            write_json(out / "gaps.json", g)
            print(f"Faction gap listings: {len(g['items'])} items with listings that could sell at a profit elsewhere.")
        except Exception as e:
            print(f"Faction gap listings failed: {e}", file=sys.stderr)
    try:  # how long faction gaps last, per item and route (gap_history.py)
        import gap_history
        gh = gap_history.build(history, vhistory, houses, {h: CUTS.get(n, 0.05) for h, n in houses}, hour,
                               VARIANT_KEEP_HOURS)
        write_json(out / "gap_history.json", gh)
        print(f"Gap history: {len(gh['items'])} items with a profitable route at some point, "
              f"{max(gh['hours'].values(), default=0)} scanned hours.")
    except Exception as e:
        print(f"Gap history failed: {e}", file=sys.stderr)
    try:  # flip backtest with fills that ignore expiries, to correct F3's grades (flip_fills.py)
        import flip_fills
        ff = flip_fills.build(history.values(), meta, items, prices)
        write_json(out / "flip_fills.json", ff)
        print(f"Flip fills: {len(ff['rows'])} rows re-scored with recorded sales.")
    except Exception as e:
        print(f"Flip fills failed: {e}", file=sys.stderr)
    # Suffix variants: latest stats and trends per "<item>:<bonus>", plus suffix names.
    prev_v = state["variants"] if state["variants"].get("houses") == house_ids else {}
    vlatest = (prev_v.get("items") or {}) if not vstats_by_house else {}
    if vstats_by_house:
        keys = set(k for vs in vstats_by_house.values() if vs for k in vs)
        keys.update((prev_v.get("items") or {}).keys())
        for key in keys:
            row = []
            for idx, hid in enumerate(house_ids):
                vs = vstats_by_house.get(hid)
                if vs is None:  # house or its variant pass failed this hour: keep last known values
                    old = (prev_v.get("items") or {}).get(key)
                    row.append(old[idx] if old else None)
                else:
                    row.append(vs.get(key))
            if any(row):
                vlatest[key] = row
    # Variants seen in the last VARIANT_KEEP_HOURS but not listed now (a single copy that sold or
    # expired): the site keeps them searchable, with their history, instead of dropping them.
    vrecent = sorted(k for shard in vhistory.values() for k in shard if k not in vlatest)
    vtrends = {}
    for key in list(vlatest) + vrecent:
        entry = vhistory[shard_of(key)].get(key)
        t = item_trend(entry, house_ids, hour) if entry else None
        if t:
            t.append(week_changes(entry, house_ids, hour))  # [3]: 7-day change per house
            t.append(hour_changes(entry, house_ids, hour))  # [4]: 1-hour change per house
            vtrends[key] = t
    write_json(out / "variants.json", {"houses": house_ids, "updatedAt": now, "names": variants.name_table(suffix_names),
                                       "items": vlatest, "recent": vrecent, "trends": vtrends})
    for i in range(SHARDS):
        write_json(out / "vhistory" / f"{i}.json", vhistory.get(i, {}))
    # Item level as a 6th field, from the tooltip lines: the site shows it where two
    # entries would otherwise read the same.
    for k, info in items.items():
        lvl = variants.item_level(tips.get(k))
        if lvl:
            items[k] = info[:5] + [lvl]
    write_json(out / "items.json", items)
    write_json(out / "items_missing.json", missing)
    write_json(out / "tooltips.json", tips)
    for i in range(SHARDS):
        write_json(out / "history" / f"{i}.json", history.get(i, {}))
    print(f"Wrote {len(latest['items'])} items to {out}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
