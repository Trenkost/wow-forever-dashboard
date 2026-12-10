"""Retail price history around expansion launches, for the Invest tab's
"Same point after launch" lines.

For each research group in invest_notes.json ("retail_analogs"), a few retail
items of the same kind are named per expansion. This module:

  1. resolves each name to retail item ids with Blizzard's item search
     (Dragonflight and later materials have one id per quality rank),
  2. pulls each id's region-wide daily history from Undermine Exchange's API
     (free key, kept as the UNDERMINE_API_KEY repo secret; their commodity
     history starts in September 2022, so Dragonflight onward),
  3. keeps the rank with the most units listed, and cuts the window from a week
     before launch to WINDOW_DAYS after, as [days since launch, copper, units].

The past doesn't change, so the result is written once to
site/data/retail_launches.json and carried forward from the live site on
later runs. It is fetched again only when a name/expansion pair is missing
(for example after editing the notes) or when forced.
"""

from __future__ import annotations

import datetime as dt
import json
import urllib.parse

UNDERMINE = "https://api.undermine.exchange/v1"
WINDOW_BEFORE = 7
WINDOW_DAYS = 180


def days_since(day: str, launch: str) -> int:
    return (dt.date.fromisoformat(day) - dt.date.fromisoformat(launch)).days


def window(daily: list[dict], launch: str) -> list[list[int]]:
    """Undermine daily rows -> [[days since launch, price, quantity]] inside the window."""
    out = []
    for row in daily:
        try:
            d = days_since(row["day"], launch)
        except (KeyError, ValueError):
            continue
        if -WINDOW_BEFORE <= d <= WINDOW_DAYS and row.get("price"):
            out.append([d, int(row["price"]), int(row.get("quantity") or 0)])
    out.sort()
    return out


def pick_rank(candidates: dict[int, list[list[int]]]) -> tuple[int, list[list[int]]] | None:
    """Of several quality ranks of one material, keep the one with the most units listed."""
    best = None
    for item_id, pts in candidates.items():
        if not pts:
            continue
        units = sum(p[2] for p in pts)
        if best is None or units > best[0]:
            best = (units, item_id, pts)
    return (best[1], best[2]) if best else None


SEARCH_PAGES = 4


def search_ids(blizzard, name: str) -> list[int]:
    """Retail item ids whose English name is exactly `name`.

    Blizzard's search matches any word ("Ore" matches thousands of items), so the
    exact name can be pages in. Expansion materials have the highest ids, so search
    newest first and read a few pages.
    """
    ids = []
    for page in range(1, SEARCH_PAGES + 1):
        data, _ = blizzard.get("/data/wow/search/item", "static", **{
            "name.en_US": name, "orderby": "id:desc", "_pageSize": 1000, "_page": page})
        for r in data.get("results", []):
            d = r.get("data", {})
            n = (d.get("name") or {}).get("en_US", "")
            if n.lower() == name.lower() and d.get("id"):
                ids.append(int(d["id"]))
        if ids or page >= int(data.get("pageCount") or 1):
            break
    return ids


def undermine_daily(http_get, key: str, region: str, item_id: int) -> list[dict]:
    headers = {"Authorization": f"ApiKey {key}", "Accept-Encoding": "gzip"}
    for kind in ("commodities", "items"):
        url = f"{UNDERMINE}/region/{region}/{kind}/{item_id}/daily.json"
        try:
            body, _ = http_get(url, headers, retries=3, timeout=60)
        except Exception as e:  # 404: not that kind of item
            if getattr(e, "status", None) == 404:
                continue
            raise
        daily = (json.loads(body).get("result") or {}).get("daily") or []
        if daily:
            return daily
    return []


def wanted(notes: dict) -> list[tuple[str, str, str]]:
    """(group, expansion, name) for every analog in the notes."""
    out = []
    for group, by_exp in (notes.get("retail_analogs") or {}).items():
        for exp, names in by_exp.items():
            out.extend((group, exp, n) for n in names)
    return out


def have(prev: dict | None) -> set[tuple[str, str, str]]:
    """Pairs already tried: found ones and ones that had no data (retried only when forced)."""
    if not prev:
        return set()
    done = {(s["group"], s["expansion"], s["name"]) for s in prev.get("series", [])}
    return done | {tuple(t) for t in prev.get("tried", [])}


def needs_fetch(prev: dict | None, notes: dict, force: bool = False) -> bool:
    return force or not set(wanted(notes)) <= have(prev)


def build(notes: dict, blizzard, http_get, key: str, region: str = "us",
          prev: dict | None = None, log=print) -> dict:
    launches = notes.get("retail_launches") or {}
    keep = {(s["group"], s["expansion"], s["name"]): s for s in (prev or {}).get("series", [])}
    series, missing = [], []
    for group, exp, name in wanted(notes):
        launch = launches.get(exp)
        if not launch:
            missing.append(f"{name} ({exp}): no launch date")
            continue
        ids = search_ids(blizzard, name)
        if not ids:
            missing.append(f"{name} ({exp}): no retail item by that name")
            continue
        cands = {i: window(undermine_daily(http_get, key, region, i), launch) for i in ids[:8]}
        pick = pick_rank(cands)
        if not pick:
            old = keep.get((group, exp, name))
            if old:
                series.append(old)
            missing.append(f"{name} ({exp}): no Undermine history around launch")
            continue
        item_id, pts = pick
        series.append({"group": group, "expansion": exp, "launch": launch, "name": name,
                       "id": item_id, "pts": pts})
        log(f"Retail launch history: {name} ({exp}) id {item_id}, {len(pts)} days")
    for m in missing:
        log(f"Retail launch history skipped {m}")
    return {
        "source": "Undermine Exchange (region-wide daily price, US)",
        "url": "https://undermine.exchange/",
        "fetched": dt.date.today().isoformat(),
        "region": region,
        "launches": launches,
        "series": series,
        "missing": missing,
        "tried": [list(w) for w in wanted(notes)],
    }
