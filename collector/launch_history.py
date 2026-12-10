"""Retail prices around expansion launches, for the Invest tab's
"Same point after launch" lines.

Only items that exist in WoW Forever: the items tracked in invest_notes.json,
by their item id. Most of them (vanilla materials, flasks, potions) are still
traded in retail, so their retail price history is the same item's history.
For each id this module pulls the region-wide daily history from Undermine
Exchange's API (free key, kept as the UNDERMINE_API_KEY repo secret; their
commodity history starts in September 2022, so the Dragonflight, The War Within
and Midnight launches) and cuts a window from a week before each launch to
WINDOW_DAYS after, as [days since launch, copper, units]. Items retail has no
history for are listed under "missing".

The past doesn't change, so the result is written once to
site/data/retail_launches.json and carried forward from the live site on later
runs. It is fetched again only when an item or launch is added to the notes, or
when forced.
"""

from __future__ import annotations

import datetime as dt
import json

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


def wanted(notes: dict) -> list[tuple[int, str]]:
    """(Forever item id, expansion) for every tracked item and retail launch in the notes."""
    exps = list((notes.get("retail_launches") or {}).keys())
    return [(int(n["id"]), e) for n in notes.get("items", []) for e in exps]


def have(prev: dict | None) -> set[tuple[int, str]]:
    """Pairs already tried: found ones and ones without data (retried only when forced)."""
    if not prev:
        return set()
    done = {(int(s["id"]), s["expansion"]) for s in prev.get("series", []) if "id" in s}
    return done | {(int(t[0]), t[1]) for t in prev.get("tried", []) if len(t) == 2 and str(t[0]).isdigit()}


def needs_fetch(prev: dict | None, notes: dict, force: bool = False) -> bool:
    return force or not set(wanted(notes)) <= have(prev)


def build(notes: dict, http_get, key: str, region: str = "us", log=print) -> dict:
    launches = notes.get("retail_launches") or {}
    series, missing = [], []
    for n in notes.get("items", []):
        item_id = int(n["id"])
        daily = undermine_daily(http_get, key, region, item_id)
        found = 0
        for exp, launch in launches.items():
            pts = window(daily, launch)
            if pts:
                series.append({"group": n.get("group"), "expansion": exp, "launch": launch,
                               "name": n.get("name", str(item_id)), "id": item_id, "pts": pts})
                found += 1
        if not found:
            missing.append(f"{n.get('name', item_id)} ({item_id}): no retail price history around a launch")
        log(f"Retail launch history: {n.get('name', item_id)} ({item_id}) in {found} of {len(launches)} launches")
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
