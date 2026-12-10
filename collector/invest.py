"""Signals for the dashboard's Investment considerations tab.

Pure functions over the collector's own price history (no network), so there is
one source of history for the whole site. The research behind each tracked item
lives in invest_notes.json next to this file.

Per item and house the signals are:
  now       market value today (average of today's hourly points, else the last day)
  c7 / c30  change against about 7 and 30 days ago, as a fraction (0.25 = +25%)
  peak      how far below the highest daily value it trades (-0.4 = 40% under)
  slope     14-day trend, fraction per day, from a least-squares fit of log price
  up        share of day-over-day rises in the last 14 days
  supply    change in units listed against about 14 days ago
  days      days of history
  qty       average units listed over the last 7 days
  vsc       market value / Classic price at the same point after launch (notes), or None
  label     accumulate | hold | take-profit | avoid | watch
  conf      low | medium | high
"""

from __future__ import annotations

import json
import math
from pathlib import Path

NOTES_PATH = Path(__file__).with_name("invest_notes.json")

MIN_DAYS = 7          # fewer days of history: "watch", no call
RISER_MIN_DAYS = 14   # auto-detected risers need this much history
RISER_MIN_QTY = 20    # ...and this many units listed on average (ignores thin markets)
RISER_MAX = 25


def load_notes(path: Path = NOTES_PATH) -> dict:
    return json.loads(path.read_text())


def daily_series(entry: dict) -> list[tuple[int, float, float]]:
    """[(day, market, units)] oldest first, from daily rollups plus hourly points."""
    days: dict[int, list[float]] = {}
    for d in entry.get("d") or []:
        days[d[0]] = [d[2], d[3], 1]
    hourly: dict[int, list[float]] = {}
    for h in entry.get("h") or []:
        acc = hourly.setdefault(h[0] // 24, [0.0, 0.0, 0])
        acc[0] += h[2]
        acc[1] += h[3]
        acc[2] += 1
    for day, (m, q, n) in hourly.items():
        if day in days:  # a day split between rollup and hourly points: weight by points
            dm, dq, _ = days[day]
            days[day] = [(dm + m) / (1 + n), (dq + q) / (1 + n), 1]
        else:
            days[day] = [m / n, q / n, 1]
    return [(d, v[0], v[1]) for d, v in sorted(days.items()) if v[0] > 0]


def _value_near(series, day: int, tolerance: int = 2):
    best = None
    for d, m, q in series:
        if abs(d - day) <= tolerance and (best is None or abs(d - day) < abs(best[0] - day)):
            best = (d, m, q)
    return best


def _slope(points: list[tuple[int, float]]) -> float | None:
    """Least-squares slope of log(value) per day, as a fraction per day."""
    if len(points) < 4:
        return None
    xs = [p[0] for p in points]
    ys = [math.log(p[1]) for p in points]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    var = sum((x - mx) ** 2 for x in xs)
    if var == 0:
        return None
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / var
    return math.exp(b) - 1


def signals(entry: dict, today: int, classic: int | None = None) -> dict | None:
    series = daily_series(entry)
    if not series or series[-1][0] < today - 3:  # nothing recent
        return None
    last_day, now, units_now = series[-1]

    def change(days_back: int):
        past = _value_near(series, last_day - days_back)
        return None if not past or past[0] >= last_day else round(now / past[1] - 1, 4)

    recent = [(d, m) for d, m, _ in series if d > last_day - 14]
    ups = [b[1] > a[1] for a, b in zip(recent, recent[1:])]
    past_supply = _value_near(series, last_day - 14, 3)
    week_qty = [q for d, _, q in series if d > last_day - 7]
    slope = _slope(recent)
    return {
        "now": int(round(now)),
        "c7": change(7),
        "c30": change(30),
        "peak": round(now / max(m for _, m, _ in series) - 1, 4),
        "slope": None if slope is None else round(slope, 4),
        "up": round(sum(ups) / len(ups), 2) if ups else None,
        "supply": round(units_now / past_supply[2] - 1, 4) if past_supply and past_supply[2] > 0 and past_supply[0] < last_day else None,
        "days": len(series),
        "qty": int(round(sum(week_qty) / len(week_qty))) if week_qty else 0,
        "vsc": round(now / classic, 2) if classic else None,
    }


def label(s: dict, group: str) -> tuple[str, str]:
    """(label, confidence) from one house's signals and the item's research group."""
    if group == "avoid":
        rising = (s["slope"] or 0) > 0.01 and (s["c30"] or 0) > 0
        lab = "watch" if rising else "avoid"
    elif s["days"] < MIN_DAYS:
        lab = "watch"
    elif (s["c7"] or 0) >= 0.4 and (s["vsc"] or 0) >= 1.5:
        lab = "take-profit"
    elif s["peak"] <= -0.4 and (s["slope"] or 0) >= -0.005 and (
            (s["supply"] is not None and s["supply"] < 0) or (s["vsc"] is not None and s["vsc"] < 0.8)):
        lab = "accumulate"
    elif (s["slope"] or 0) > 0:
        lab = "hold"
    else:
        lab = "watch"
    # Confidence: history length, volume, a Classic reference, and agreement with the thesis.
    score = (s["days"] >= 21) + (s["qty"] >= 50) + (s["vsc"] is not None)
    agrees = (group == "avoid" and lab == "avoid") or (
        group != "avoid" and lab in ("accumulate", "hold") and ((s["c7"] or 0) > -0.2))
    score += agrees
    conf = "high" if score >= 3 else "medium" if score == 2 else "low"
    return lab, conf


def is_riser(s: dict | None) -> bool:
    return bool(
        s and s["days"] >= RISER_MIN_DAYS and s["qty"] >= RISER_MIN_QTY
        and (s["slope"] or 0) >= 0.01 and (s["up"] or 0) >= 0.6 and (s["c7"] or 0) > 0
    )


def build(history: dict, shards: int, house_ids: list[int], today: int, notes: dict) -> dict:
    """invest.json: tracked items from the notes plus auto-detected steady risers."""
    def per_house(item_id: int, classic=None):
        entry = history[item_id % shards].get(str(item_id)) or {}
        return [signals(entry.get(str(h)) or {}, today, classic) for h in house_ids]

    items = {}
    for n in notes.get("items", []):
        per = per_house(n["id"], n.get("classic"))
        for s in per:
            if s:
                s["label"], s["conf"] = label(s, n["group"])
        items[str(n["id"])] = {"name": n["name"], "group": n["group"], "note": n.get("note", ""),
                               "classic": n.get("classic"), "cp": n.get("classic_points", []), "s": per}

    risers = []
    for shard in history.values():
        for item_id, entry in shard.items():
            if item_id in items:
                continue
            per = [signals(entry.get(str(h)) or {}, today) for h in house_ids]
            hits = [s for s in per if is_riser(s)]
            if hits:
                risers.append((max(s["slope"] for s in hits), item_id, per))
    risers.sort(reverse=True)
    rising = {}
    for _, item_id, per in risers[:RISER_MAX]:
        for s in per:
            if s:
                s["label"], s["conf"] = label(s, "auto")
        rising[item_id] = {"s": per}

    return {
        "houses": house_ids, "day": today, "updated": notes.get("updated"),
        "groups": notes.get("groups", {}), "events": notes.get("events", []),
        "sources": notes.get("sources", []), "items": items, "risers": rising,
        "launches": notes.get("launches", {}), "retail": notes.get("retail", {}),
    }
