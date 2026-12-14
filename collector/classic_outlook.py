"""Classic's price on the same day after launch, one point per day, for the
"Same point after launch" chart and the Invest tab's "vs Classic" column.

Warcraft Maps' price outlook (https://warcraftmaps.com/auction-house/price-outlook)
shows, for each material, what it cost in Classic 2019 on the day after launch
that Forever is on today ("Classic same day"). That page only ever shows today,
so each day's value is kept here as [Warcraft Maps' day after launch, copper],
carried forward from the live site's data/classic_points.json and topped up when
the page moves on to a new day. The past doesn't change, so a failed fetch only
skips a day.

Before this, invest_notes.json held one hand-copied value per item, from day 34,
so the chart and the ratio stayed on day 34 as Forever moved on.
"""

from __future__ import annotations

import datetime as dt
import html
import re

URL = "https://warcraftmaps.com/auction-house/price-outlook"
SOURCE = "Warcraft Maps price outlook (Classic 2019, same day after launch)"
REFETCH_HOURS = 6  # the page rolls over once a day; a few looks a day catch it without hammering it

_DAY = re.compile(r"Forever is on day\s+(\d+)\s+after launch", re.I)
_ROW = re.compile(r"<tr\b.*?</tr>", re.S)
_ID = re.compile(r'data-ah-stjerne="(\d+)"')
_KL = re.compile(r'<td[^>]*data-kol="kl"[^>]*>(.*?)</td>', re.S)
_COIN = re.compile(r'class="coin-([gsc])">\s*([\d,]+)\s*[gsc]\s*<')


def coins(cell: str) -> int | None:
    """'<span class="coin-g">33g</span><span class="coin-s">1s</span>...' -> copper; None for '—'."""
    parts = {k: int(v.replace(",", "")) for k, v in _COIN.findall(cell)}
    if not parts:
        return None
    return parts.get("g", 0) * 10000 + parts.get("s", 0) * 100 + parts.get("c", 0)


def parse(page: str) -> tuple[int | None, dict[int, int]]:
    """(day after launch the page is on, {item id: Classic same-day copper})."""
    text = html.unescape(re.sub(r"<[^>]+>", " ", page))
    m = _DAY.search(re.sub(r"\s+", " ", text))
    day = int(m.group(1)) if m else None
    prices = {}
    for row in _ROW.findall(page):
        i, kl = _ID.search(row), _KL.search(row)
        if not i or not kl:
            continue
        c = coins(kl.group(1))
        if c:
            prices[int(i.group(1))] = c
    return day, prices


def due(prev: dict | None, now: dt.datetime) -> bool:
    if not prev or not prev.get("fetched"):
        return True
    try:
        last = dt.datetime.fromisoformat(prev["fetched"])
    except ValueError:
        return True
    return (now - last).total_seconds() >= REFETCH_HOURS * 3600


def merge(prev: dict | None, day: int | None, prices: dict[int, int], now: dt.datetime) -> dict:
    """prev with today's values added (a day already kept is overwritten: the page may refine it)."""
    points = {k: [list(p) for p in v] for k, v in ((prev or {}).get("points") or {}).items()}
    if day is not None:
        for item_id, copper in prices.items():
            pts = [p for p in points.get(str(item_id), []) if p[0] != day]
            pts.append([day, copper])
            points[str(item_id)] = sorted(pts)
    return {"source": SOURCE, "url": URL, "fetched": now.isoformat(timespec="seconds"),
            "day": day if day is not None else (prev or {}).get("day"), "points": points}


def update(prev: dict | None, http_get, now: dt.datetime | None = None, log=print) -> dict | None:
    now = now or dt.datetime.now(dt.timezone.utc)
    if not due(prev, now):
        return prev
    body, _ = http_get(URL, {"Accept": "text/html"}, retries=2, timeout=60)
    day, prices = parse(body.decode("utf-8", "replace"))
    if day is None or not prices:
        log("Classic same-day prices: page layout not recognised; keeping the last ones.")
        return prev
    log(f"Classic same-day prices: day {day}, {len(prices)} items")
    return merge(prev, day, prices, now)
