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
  vsc       market value / Classic price at the same point after launch (the Classic point
            nearest Forever's day: daily scraped values, else the notes), or None
  label     accumulate | hold | take-profit | avoid | watch
  conf      low | medium | high
"""

from __future__ import annotations

import datetime as dt
import json
import math
from pathlib import Path

NOTES_PATH = Path(__file__).with_name("invest_notes.json")

MIN_DAYS = 7          # fewer days of history: "watch", no call
RISER_MIN_DAYS = 14   # auto-detected risers need this much history
RISER_MIN_QTY = 20    # ...and this many units listed on average (ignores thin markets)
RISER_MAX = 25


# Demand check (velocity rows from velocity.py: [day, sold, value, sure, expired, cancelled, added, ...]).
# The market value is the average of the cheapest 15% of units, so it also rises when cheap
# listings expire or are cancelled with nobody buying. Sales tell the two apart.
DEMAND_DAYS = 7
DEMAND_MIN_HOURS = 24      # need a day of diffed snapshots before judging demand
REAL_MIN_SOLD = 2.0        # units sold per day for "real demand"
REAL_MIN_THROUGH = 0.3     # share of listings that left by selling, not expiring or being pulled


def demand(entry: dict, covered_hours: int, today: int) -> dict | None:
    """Sales vs expiries for one item and house over the last DEMAND_DAYS days.

    sold     units sold per day (a floor: see velocity.py)
    through  sold / (sold + expired + cancelled): how much of what left the house was bought
    expired  expired / (sold + expired + cancelled)
    kind     real (steady sales), thin (few sales or mostly expiries), or None when too
             little velocity data to say
    """
    import sales_seed
    sd = sales_seed.effective(entry, covered_hours, today)
    if sd:  # too little of our own tracking yet: outside figures (TSM region or WoWAuctions per house)
        per_day, through, exp_share = sd[1], sd[2], sd[3]
        real = (per_day >= REAL_MIN_SOLD and through is not None and through >= REAL_MIN_THROUGH
                and (exp_share is None or exp_share <= through))
        return {"sold": round(per_day, 1), "through": None if through is None else round(through, 2),
                "expired": exp_share, "kind": "real" if real else "thin", "src": sd[5]}
    if covered_hours < DEMAND_MIN_HOURS:
        return None
    rows = [r for r in entry.get("v") or [] if r[0] > today - DEMAND_DAYS]
    sold = sum(r[1] for r in rows)
    expired = sum(r[4] for r in rows)
    cancelled = sum(r[5] for r in rows)
    gone = sold + expired + cancelled
    per_day = sold * 24 / covered_hours
    through = sold / gone if gone else None
    exp_share = expired / gone if gone else None
    if per_day >= REAL_MIN_SOLD and through is not None and through >= REAL_MIN_THROUGH and sold >= expired:
        kind = "real"
    else:
        kind = "thin"
    return {"sold": round(per_day, 1), "through": None if through is None else round(through, 2),
            "expired": None if exp_share is None else round(exp_share, 2), "kind": kind}


def covered(coverage: dict | None, house: int, today: int) -> int:
    return sum(n for d, n in (coverage or {}).get(str(house), []) if d > today - DEMAND_DAYS)


def load_notes(path: Path = NOTES_PATH) -> dict:
    return json.loads(path.read_text())


def daily_series(entry: dict) -> list[tuple[int, float, float]]:
    """[(day, market, units)] oldest first, from daily rollups plus hourly points."""
    days: dict[int, list[float]] = {}
    for d in entry.get("d") or []:
        days[d[0]] = [d[2], d[3], d[4] if len(d) > 4 and d[4] else 1]  # d[4]: hours rolled up
    hourly: dict[int, list[float]] = {}
    for h in entry.get("h") or []:
        acc = hourly.setdefault(h[0] // 24, [0.0, 0.0, 0])
        acc[0] += h[2]
        acc[1] += h[3]
        acc[2] += 1
    for day, (m, q, n) in hourly.items():
        if day in days:  # a day split between rollup and hourly points: weight by hours
            dm, dq, w = days[day]
            days[day] = [(dm * w + m) / (w + n), (dq * w + q) / (w + n), 1]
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
    # A rise with few sales, or more expiring than selling, isn't demand: don't call it Hold.
    dem = s.get("dem")
    if lab == "hold" and dem and dem["kind"] == "thin":
        lab = "watch"
    # Confidence: history length, volume, a Classic reference, and agreement with the thesis.
    score = (s["days"] >= 21) + (s["qty"] >= 50) + (s["vsc"] is not None)
    agrees = (group == "avoid" and lab == "avoid") or (
        group != "avoid" and lab in ("accumulate", "hold") and ((s["c7"] or 0) > -0.2))
    score += agrees
    if dem and dem["kind"] == "real":
        score += 1
    conf = "high" if score >= 3 else "medium" if score == 2 else "low"
    return lab, conf


def is_riser(s: dict | None) -> bool:
    return bool(
        s and s["days"] >= RISER_MIN_DAYS and s["qty"] >= RISER_MIN_QTY
        and (s["slope"] or 0) >= 0.01 and (s["up"] or 0) >= 0.6 and (s["c7"] or 0) > 0
    )


CLASSIC_NEAR = 7  # "vs Classic" uses a Classic price at most this many days from Forever's day


def classic_points(note: dict, scraped: list | None) -> list[list]:
    """[day, copper, source] for an item: the notes' write-up points, with the daily
    scraped values (classic_outlook.py) taking over any day they cover."""
    got = {int(d): [int(d), int(c), "scraped"] for d, c in (scraped or [])}
    pts = [list(p) for p in note.get("classic_points") or [] if int(p[0]) not in got]
    return sorted(pts + list(got.values()))


def classic_now(points: list[list], day: int | None) -> list | None:
    """The Classic point closest to Forever's day after launch (scraped wins a tie), or None."""
    if day is None or not points:
        return None
    best = min(points, key=lambda p: (abs(p[0] - day), p[2] != "scraped", -p[0]))
    return best if abs(best[0] - day) <= CLASSIC_NEAR else None


def forever_day(notes: dict, today: int) -> int | None:
    launch = (notes.get("launches") or {}).get("forever")
    if not launch:
        return None
    return today - (dt.date.fromisoformat(launch) - dt.date(1970, 1, 1)).days


def build(history: dict, shards: int, house_ids: list[int], today: int, notes: dict,
          coverage: dict | None = None, classic: dict | None = None) -> dict:
    """invest.json: tracked items from the notes plus auto-detected steady risers.

    coverage = velocity hours per house and day (meta["velocity"]); without it no
    demand check is made and risers are listed unchecked. classic = classic_points.json
    (Classic's same-day price per day, classic_outlook.py); without it only the notes'
    hand-kept points are used.
    """
    fday = forever_day(notes, today)
    scraped = (classic or {}).get("points") or {}
    hours = {h: covered(coverage, h, today) for h in house_ids}

    def with_demand(entry: dict, per: list) -> list:
        for h, s in zip(house_ids, per):
            if s:
                s["dem"] = demand(entry.get(str(h)) or {}, hours[h], today)
        return per

    def per_house(item_id: int, classic=None):
        entry = history[item_id % shards].get(str(item_id)) or {}
        return with_demand(entry, [signals(entry.get(str(h)) or {}, today, classic) for h in house_ids])

    items = {}
    for n in notes.get("items", []):
        cp = classic_points(n, scraped.get(str(n["id"])))
        cnow = classic_now(cp, fday)
        per = per_house(n["id"], cnow[1] if cnow else None)
        for s in per:
            if s:
                s["label"], s["conf"] = label(s, n["group"])
        items[str(n["id"])] = {"name": n["name"], "group": n["group"], "note": n.get("note", ""),
                               "classic": cnow[1] if cnow else None, "cnow": cnow, "cp": cp, "s": per}

    risers = []
    for shard in history.values():
        for item_id, entry in shard.items():
            if item_id in items:
                continue
            per = [signals(entry.get(str(h)) or {}, today) for h in house_ids]
            hits = [s for s in per if is_riser(s)]
            if hits:
                with_demand(entry, per)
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
