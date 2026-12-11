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
  dev3      latest day's market value against the average of the 3 days before it
  dev7      latest day's market value against the median of the 7 days before it
  low       lowest buyout now (latest hourly point), and lowu its usual level: the median
            of the daily lowest buyouts over the 7 days before today
  label     accumulate | hold | take-profit | avoid | watch
  conf      low | medium | high
"""

from __future__ import annotations

import json
import math
from statistics import median
from pathlib import Path

NOTES_PATH = Path(__file__).with_name("invest_notes.json")

MIN_DAYS = 7          # fewer days of history: "watch", no call
RISER_MIN_DAYS = 14   # auto-detected risers need this much history
RISER_MIN_QTY = 20    # ...and this many units listed on average (ignores thin markets)
RISER_MAX = 25

# Backtested on Umbral Market's daily prices for all three houses, Nov 10 to Dec 11 2026
# (see the "Making the dashboard's predictions more accurate" report):
#  - an item 30%+ above its 7-day median, or one whose Hold came after a 30%+ week, fell
#    back against the market about 70% of the time over the next 3 to 7 days;
#  - a riser whose last day was 10%+ over its 3-day average lagged; one that wasn't beat
#    the market 73% of the time over 7 days;
#  - a lowest buyout 25%+ under its 7-day median was back up within 3 days two times in three.
SPIKE_WEEK = 0.30      # 7-day change at or above this: a spike, not a trend
SPIKE_DAY = 0.10       # latest day this far over its 3-day average: spiking
SPIKE_MEDIAN = 0.30    # market value this far over its 7-day median: take profit
SPIKE_MIN_QTY = 50     # ...when this many units are listed (thin markets jump on one listing)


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
            "expired": None if exp_share is None else round(exp_share, 2), "kind": kind, "n": sold}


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
    before = [m for d, m, _ in series if last_day - 7 <= d < last_day]
    prev3 = [m for d, m, _ in series if last_day - 3 <= d < last_day]
    low, lowu = lows(entry, last_day)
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
        "dev3": round(now / (sum(prev3) / len(prev3)) - 1, 4) if prev3 else None,
        "dev7": round(now / median(before) - 1, 4) if len(before) >= 4 else None,
        "low": low,
        "lowu": lowu,
    }


def lows(entry: dict, today: int) -> tuple[int | None, int | None]:
    """(lowest buyout now, median daily lowest buyout over the 7 days before today).

    A day's lowest buyout is the average of its hourly lows (daily points carry their own,
    a rolled-up day its minimum, which only makes the usual level lower: fewer dips)."""
    hourly = entry.get("h") or []
    now = hourly[-1][1] if hourly and hourly[-1][0] // 24 >= today - 1 and hourly[-1][1] > 0 else None
    days: dict[int, list[int]] = {}
    for d in entry.get("d") or []:
        if d[1] > 0:
            days[d[0]] = [d[1]]
    by_day: dict[int, list[int]] = {}
    for h in hourly:
        if h[1] > 0:
            by_day.setdefault(h[0] // 24, []).append(h[1])
    for d, v in by_day.items():
        days[d] = v  # our own hourly scans beat a rollup or backfill for the same day
    usual = [sum(v) / len(v) for d, v in days.items() if today - 7 <= d < today and v]
    return now, (int(round(median(usual))) if len(usual) >= 4 else None)


def label(s: dict, group: str) -> tuple[str, str]:
    """(label, confidence) from one house's signals and the item's research group."""
    if group == "avoid":
        rising = (s["slope"] or 0) > 0.01 and (s["c30"] or 0) > 0
        lab = "watch" if rising else "avoid"
    elif s["days"] < MIN_DAYS:
        lab = "watch"
    elif ((s["c7"] or 0) >= 0.4 and (s["vsc"] or 0) >= 1.5) or (
            (s.get("dev7") or 0) >= SPIKE_MEDIAN and s["qty"] >= SPIKE_MIN_QTY):
        lab = "take-profit"
    elif s["peak"] <= -0.4 and (s["slope"] or 0) >= -0.005 and (
            (s["supply"] is not None and s["supply"] < 0) or (s["vsc"] is not None and s["vsc"] < 0.8)):
        lab = "accumulate"
    elif (s["slope"] or 0) > 0:
        lab = "hold"
    else:
        lab = "watch"
    # A Hold straight after a jump mostly gave the jump back: wait for it to settle.
    if lab == "hold" and spiking(s):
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


def spiking(s: dict) -> bool:
    """Up 30%+ in a week, or the latest day 10%+ over the 3 days before it."""
    return (s["c7"] or 0) >= SPIKE_WEEK or (s.get("dev3") or 0) >= SPIKE_DAY


def is_riser(s: dict | None) -> bool:
    return bool(
        s and s["days"] >= RISER_MIN_DAYS and s["qty"] >= RISER_MIN_QTY
        and (s["slope"] or 0) >= 0.01 and (s["up"] or 0) >= 0.6 and (s["c7"] or 0) > 0
        and not spiking(s)
    )


# Dips: a lowest buyout well under its usual level, net of the cut and of the deposits
# lost on listings that don't sell. Each listing sells with probability s (sell-through),
# so you expect (1 - s) / s failed listings before one sells, each losing its deposit.
DIP = -0.25             # lowest buyout at least 25% under its 7-day median
DIP_MIN_QTY = 50        # units listed on average over the week
DIP_MIN_SOLD = 3        # own sales seen in the house before its sell-through counts
DIP_MAX = 25            # per house
DIP_SHARE = 0.1         # buy at most what 10% of 3 days' sales would absorb
DIP_MIN_THROUGH = 0.2   # under 20% of listings selling, deposits ate nearly every dip
# 24-hour deposit as a share of the vendor sell price: 60% in faction houses (2.5% an hour,
# Wowhead's Classic auction house guide); neutral houses charge far more (300% per the same
# guide, not confirmed in Forever). The house cut tells them apart: 15% = neutral.
DEPOSIT_FACTION = 0.60
DEPOSIT_NEUTRAL = 3.00


def deposit_rate(cut: float) -> float:
    return DEPOSIT_NEUTRAL if cut >= 0.1 else DEPOSIT_FACTION


def relists(through: float) -> float:
    """Expected failed listings before a sale when each listing sells with probability through."""
    t = min(max(through, 0.01), 1.0)
    return (1 - t) / t


def dip(s: dict | None, entry: dict, vendor_price: int | None, cut: float) -> dict | None:
    """One house's dip call, or None. Needs a vendor price and our own sell-through."""
    if not s or s.get("low") is None or not s.get("lowu") or vendor_price is None or s["qty"] < DIP_MIN_QTY:
        return None
    off = s["low"] / s["lowu"] - 1
    dem = s.get("dem")
    if off > DIP or not dem or dem.get("through") is None:
        return None
    if not dem.get("src") and dem.get("n", 0) < DIP_MIN_SOLD:
        return None
    t = dem["through"]
    if t < DIP_MIN_THROUGH:
        return None
    fails = relists(t)
    lost = deposit_rate(cut) * vendor_price * fails
    sell = s["lowu"] * (1 - cut)
    per = sell - lost
    # Units on sale now that still pay at their own price, capped by what the house sells.
    cap = max(1, int(dem["sold"] * 3 * DIP_SHARE))
    units = gold = 0
    for p, u, *_ in entry.get("l") or [[s["low"], 1]]:
        if per - p <= 0 or units >= cap:
            break
        take = min(u, cap - units)
        units += take
        gold += (per - p) * take
    if not units:
        return None
    return {"low": s["low"], "usual": s["lowu"], "off": round(off, 3), "t": t, "fails": round(fails, 2), "p3": round(1 - (1 - t) ** 3, 2),
            "dep": int(round(lost)), "net": int(round(per - s["low"])), "units": units, "gold": int(round(gold)),
            "sold": dem["sold"], **({"src": dem["src"]} if dem.get("src") else {})}


def build(history: dict, shards: int, house_ids: list[int], today: int, notes: dict,
          coverage: dict | None = None, vendor: dict | None = None, cuts: dict | None = None) -> dict:
    """invest.json: tracked items from the notes, auto-detected steady risers, and dips.

    coverage = velocity hours per house and day (meta["velocity"]); without it no
    demand check is made and risers are listed unchecked.
    vendor = {item id: vendor sell price} (vendor.py), cuts = {house id: cut}; dips need both.
    dips = {house id: [[item id, dip], ...]} best expected gold first (see dip()).
    """
    vendor = vendor or {}
    cuts = cuts or {}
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
        per = per_house(n["id"], n.get("classic"))
        for s in per:
            if s:
                s["label"], s["conf"] = label(s, n["group"])
        items[str(n["id"])] = {"name": n["name"], "group": n["group"], "note": n.get("note", ""),
                               "classic": n.get("classic"), "cp": n.get("classic_points", []), "s": per}

    risers = []
    dips: dict[int, list] = {h: [] for h in house_ids}
    for shard in history.values():
        for item_id, entry in shard.items():
            if not item_id.isdigit():
                continue
            per = [signals(entry.get(str(h)) or {}, today) for h in house_ids]
            # Dip candidates: cheap to test first, demand only where the price is down enough.
            low = [s is not None and s.get("low") and s.get("lowu") and s["qty"] >= DIP_MIN_QTY
                   and s["low"] / s["lowu"] - 1 <= DIP for s in per]
            hits = [s for s in per if is_riser(s)] if item_id not in items else []
            if hits or any(low):
                with_demand(entry, per)
            for h, s, ok in zip(house_ids, per, low):
                if ok and str(item_id) in vendor:
                    d = dip(s, entry.get(str(h)) or {}, vendor[str(item_id)], cuts.get(h, 0.05))
                    if d:
                        dips[h].append([int(item_id), d])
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
        "dips": {str(h): sorted(v, key=lambda x: -x[1]["gold"])[:DIP_MAX] for h, v in dips.items()},
        "deposit": {"faction": DEPOSIT_FACTION, "neutral": DEPOSIT_NEUTRAL},
        "launches": notes.get("launches", {}), "retail": notes.get("retail", {}),
    }
