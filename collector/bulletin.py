"""Market bulletin: a short, rule-based news report of what moved on the auction houses.

Three editions a day in US Central time, each covering the hours since the one before:

  Morning    8 AM   overnight, 10 PM to 8 AM
  Afternoon  3 PM   8 AM to 3 PM
  Evening   10 PM   3 PM to 10 PM

plus a rolling "last 6 hours" edition rebuilt every hour. An edition is written by the first
hourly run at or after its time (up to MAX_LATE hours late, so a late or missed run still gets
one), and never rewritten. bulletin.json keeps the last KEEP editions, carried forward from the
live site like the history.

Everything is deterministic: numbers come from the hourly history ("h" points: [hour, lowest
buyout, market value, units]), liquidity.json's sold a day and sell-through, meta "vhours"
(gold traded per hour), the dips (dips.py) and patchnotes.json. Sentences in "summary" carry
items as [[id|name]] tokens, which the site turns into links that open the item window.

Filters, so one odd listing can't make the news:
  * movers: 100+ sold a day, 30+ units listed at both times, worth 10s+ at both times
  * house and sector changes: liquid items (LIQ_SOLD+ sold a day, half or more of listings
    leaving bought, 3+ units listed at both times), weighted by gold traded a day (sold a day x
    the lower of the two market values); each item's ratio is clipped to [1/5, 5]
  * gold listed: units x market value, only items that sell at all (absurd listings don't)
  * dips: the site's rule (25%+ under the 7-day median low, 50+ listed) plus 50+ sold a day,
    sell-through 50%+ and a usual price of 10s+; "new" means it wasn't a dip at the window's start
Market value blends 7 days of sales, so it moves slowly; lowest buyout is the twitchy measure.
Listed value dips every day around 14:00 UTC, so gold listed is also compared with the same
hour yesterday.
"""
from __future__ import annotations

import calendar
import hashlib
import math
import time

from bulletin_text import T, TONES

KEEP = 42                       # editions kept: 14 days of three a day
MAX_LATE = 3                    # hours after its slot an edition may still be written
ROLLING_HOURS = 6
CHART_HOURS = 48                # price chart behind each story
BREAK_MOVE = 1.1     # index: an item "jumped" this hour if its market value moved over 10%
BREAK_SHARE = 0.35   # and an hour is a recording break when this share of the basket jumped the same way
SLOTS = [(8, "am", "Morning"), (15, "pm", "Afternoon"), (22, "eve", "Evening")]   # local hour, id, name

MOVER_SOLD = 100
MOVER_UNITS = 30
MOVER_MIN = 1000                # 10 silver
LIQ_SOLD = 20
LIQ_THROUGH = 0.5
LIQ_UNITS = 3                   # units listed at both times
DIP_SOLD = 50
DIP_THROUGH = 0.5
SWING_MIN = 0.15
# Price and supply stories must be backed by sales in the window, not by listings expiring or being
# pulled (a cheap listing that times out lifts the lowest price with nobody buying). Units sold in the
# window come from the hourly sales rows ("s", velocity.py). A story is kept when, over the scanned
# hours, at least SALES_MIN units sold, at least SALES_PACE of the item's usual pace for those hours,
# and, when listings shrank, sales account for at least SALES_GONE of the units that left.
SALES_MIN = 5
# Stories are ranked by how big the move is times how much the market matters: gold traded a day
# (units sold a day x the lower of the two market values). WEIGHT_REF gold a day counts 1x; the weight
# grows with the square root, so 100x the gold traded is 10x the weight, within WEIGHT_MIN..WEIGHT_MAX.
WEIGHT_REF = 1000 * 10000       # 1,000 gold a day, in copper
WEIGHT_MIN, WEIGHT_MAX = 0.1, 4.0
# Blizzard hotfixes and patch notes that name items rank high in Top news: a fresh note scores
# HOT_BASE (above most single-item moves), fading by HOT_FADE a day over the 3 days notes are shown,
# plus its items' moves in the window weighted like movers. Up to HOT_STORIES notes get a story.
HOT_BASE = 6.0
HOT_FADE = 0.6
HOT_STORIES = 2
HOUSE_STORIES = 8               # stories per house (its first is the house's lead)
TOP_STORIES = 12                # Top: each house's lead plus the strongest of the rest, so a house filter
                                # still leaves several
GAP_SCORE = 0.2                 # a Blackwater cross-house route story, ranked like a small move
SUPPLY_CAP = 4                  # a supply story's size: listings x(1 + this) at most, before the weight
SALES_PACE = 0.25
SALES_GONE = 0.5
SALES_COVER = 0.5               # with fewer than half the window's hours scanned, sales can't be judged
# Buyer wording ("demand lifts", "gold rush", "buyers clear out") needs more: sales in the window at
# DEMAND_PACE x the item's usual pace or better, covering every unit that left the listings, and on the
# window's days a larger share of the units leaving were bought (not expired or cancelled) than the
# item's usual 7-day sell-through, and at least DEMAND_SHARE. Most listings in this game expire (sell-
# through is often 30-40%), so "more bought than usual" is the test, not "more bought than expired".
# Otherwise a rise or a shrinking supply is told in price-only words.
DEMAND_PACE = 1.0
# Listings that shrank by a supply story's size without buyers (the sales check failed), on days when
# more units expired than were cancelled, make an "expired" story instead: listings timing out unsold.
# Ranked like supply stories, times EXPIRE_WEIGHT; up to EXPIRE_STORIES per house.
EXPIRE_WEIGHT = 0.7
EXPIRE_STORIES = 2
DEMAND_SHARE = 0.25
SUPPLY_MIN_RATIO = 0.25
SUPPLY_MIN_UNITS = 20
CLIP = 5.0
TOP = 5


# ---------------------------------------------------------------- US Central time

def _nth_sunday(year: int, month: int, n: int) -> int:
    first = calendar.weekday(year, month, 1)            # Monday = 0
    return 1 + (6 - first) % 7 + 7 * (n - 1)


def central_offset(ts: int) -> int:
    """UTC offset in hours for America/Chicago at unix time ts (US rules since 2007)."""
    y = time.gmtime(ts).tm_year
    start = calendar.timegm((y, 3, _nth_sunday(y, 3, 2), 8, 0, 0))   # 2 AM CST
    end = calendar.timegm((y, 11, _nth_sunday(y, 11, 1), 7, 0, 0))   # 2 AM CDT
    return -5 if start <= ts < end else -6


def local(hour: int) -> time.struct_time:
    ts = hour * 3600
    return time.gmtime(ts + central_offset(ts) * 3600)


def tz_name(hour: int) -> str:
    return "CDT" if central_offset(hour * 3600) == -5 else "CST"


def _clock(t: time.struct_time) -> str:
    h = t.tm_hour % 12 or 12
    return f"{h} {'AM' if t.tm_hour < 12 else 'PM'}"


def _date(t: time.struct_time) -> str:
    return f"{time.strftime('%b', t)} {t.tm_mday}"


def due_edition(hour: int, have: set) -> tuple[str, str, int, int] | None:
    """(id, name, start hour, slot hour) of the edition this run should write, or None."""
    for late in range(MAX_LATE + 1):
        h = hour - late
        lt = local(h)
        for slot_hour, key, name in SLOTS:
            if lt.tm_hour == slot_hour:
                eid = f"{time.strftime('%Y-%m-%d', lt)}-{key}"
                if eid in have:
                    return None
                start = h - 1
                while local(start).tm_hour not in {s for s, _, _ in SLOTS} and start > h - 24:
                    start -= 1
                return eid, name, start, h
    return None


# ---------------------------------------------------------------- data access

def point_at(points: list, hour: int, slack: int = 2) -> list | None:
    """The latest hourly point at or before hour, if it is at most slack hours older."""
    best = None
    for p in points or []:
        if p[0] <= hour:
            best = p
        else:
            break
    return best if best is not None and hour - best[0] <= slack else None


def liq_cell(liq: dict, item: str, idx: int) -> tuple[float, float]:
    row = ((liq or {}).get("items") or {}).get(item)
    c = row[idx] if row and idx < len(row) else None
    if not c or c[0] is None:
        return 0.0, 0.0
    return float(c[0]), float(c[1] or 0)


def _ratio(a: float, b: float) -> float:
    return min(CLIP, max(1 / CLIP, b / a))


def _weight(gold_day: float) -> float:
    """How much a market matters, from the copper it trades a day (see WEIGHT_REF)."""
    return min(WEIGHT_MAX, max(WEIGHT_MIN, (max(gold_day, 0) / WEIGHT_REF) ** 0.5))


def mover_score(r: list) -> float:
    """A mover row [id, start mkt, end mkt, change, sold a day, ...]: the move weighted by gold traded a day."""
    return abs(r[3]) * 2 * _weight(r[4] * min(r[1], r[2]))


def supply_score(r: list) -> float:
    """A supply row [id, house, units at start, at end, gold change, sold a day, market]."""
    ratio = r[3] / max(r[2], 1)
    size = min(SUPPLY_CAP, max(ratio, 1 / max(ratio, 0.01)) - 1)
    return size * _weight((r[5] if len(r) > 5 else 0) * (r[6] if len(r) > 6 else 0))


def _hot_gold(it: list) -> float:
    """Copper a hotfix item trades a day, from its row [id, guess, change, house, sold a day, ..., market]."""
    return (it[4] or 0) * ((it[7] if len(it) > 7 else None) or 0)


def hotfix_score(note: dict, end: int) -> float:
    """A hotfix story's rank: HOT_BASE fading with the note's age in days, plus its items' window moves
    weighted by gold traded a day, like movers."""
    try:
        age = max(0, end // 24 - calendar.timegm(time.strptime(note["d"], "%Y-%m-%d")) // 86400)
    except (KeyError, TypeError, ValueError):
        age = 3
    moves = sum(abs(it[2] or 0) * 2 * _weight(_hot_gold(it)) for it in note.get("items") or [])
    return HOT_BASE * HOT_FADE ** age + moves


def _chg(a: float, b: float) -> float:
    return round(b / a - 1, 4)


# ---------------------------------------------------------------- the edition

def build_edition(history: dict, items: dict, houses: list[tuple[int, str]], liq: dict, vhours: dict,
                  dips: dict | None, patch: dict | None, start: int, end: int, say: Phraser | None = None,
                  engine: dict | None = None) -> dict:
    hids = [h for h, _ in houses]
    hname = dict(houses)
    lidx = {h: i for i, h in enumerate((liq or {}).get("houses") or hids)}
    today = end // 24

    per_house = {h: {"w": 0.0, "wm": 0.0, "wl": 0.0, "n": 0, "g0": 0, "g1": 0, "gy": 0, "gyn": 0,
                     "u0": 0, "u1": 0} for h in hids}
    sectors: dict[tuple, dict] = {}
    movers = {h: [] for h in hids}
    swings, supply, expired = [], [], []
    item_moves: dict[int, list] = {}   # for hotfix tie-ins: [sum w*ratio, sum w]
    start_low: dict[tuple, int] = {}   # (item, house) -> lowest buyout at the start, for "new dip"
    day0 = time.strftime("%Y-%m-%d", time.gmtime((start - 72) * 3600))
    hot_notes = [n for n in (patch or {}).get("notes") or [] if n.get("d", "") >= day0 and n.get("items")][:6]
    hot_ids = {str(it["id"]) for n in hot_notes for it in n["items"][:4]}
    hot_px: dict[int, list] = {}       # hotfix items, every house: [house, market at start, at end, sold a day]
    now_px: dict[int, dict] = {}       # liquid items at the end: {item: {house: (lowest, market, sold a day)}}

    scanned = {h: sum(1 for r in (vhours or {}).get(str(h)) or [] if start < r[0] <= end) for h in hids}
    held = []   # stories dropped as not sales-driven: [kind, item, house, change, sold in window, units gone]

    def sales_ok(e, h, sold_day, a_units, b_units):
        """(ok, units sold in the window, units that left the listings)."""
        ws = sum(r[1] for r in e.get("s") or [] if start < r[0] <= end)
        gone = max(0, a_units - b_units)
        if scanned[h] < SALES_COVER * (end - start):
            return True, ws, gone        # too few scans to tell: don't hold the story back
        pace = sold_day * scanned[h] / 24
        ok = ws >= SALES_MIN and ws >= SALES_PACE * pace and (gone == 0 or ws >= SALES_GONE * gone)
        return ok, ws, gone

    def demand(e, h, sold_day, thr, ws, gone):
        """1 when the window's sales prove buyers drove the move (see DEMAND_PACE), else 0."""
        if scanned[h] < SALES_COVER * (end - start) or ws < SALES_MIN:
            return 0
        days = range(start // 24, end // 24 + 1)
        rows = [r for r in e.get("v") or [] if r[0] in days]
        sold, out = sum(r[1] for r in rows), sum(r[1] + r[4] + r[5] for r in rows)
        return int(ws >= DEMAND_PACE * sold_day * scanned[h] / 24 and ws >= gone
                   and out > 0 and sold >= max(DEMAND_SHARE, thr or 0) * out)

    for shard in history.values():
        for key, entry in shard.items():
            if not key.isdigit():
                continue
            info = items.get(key) or []
            for h in hids:
                e = entry.get(str(h))
                if not e:
                    continue
                pts = e.get("h") or []
                b = point_at(pts, end)
                if not b:
                    continue
                a = point_at(pts, start)
                y = point_at(pts, end - 24, 1)
                sold, thr = liq_cell(liq, key, lidx.get(h, 99))
                if sold >= LIQ_SOLD and b[1] > 0 and b[2] >= MOVER_MIN:
                    now_px.setdefault(int(key), {})[h] = (b[1], b[2], sold)
                if key in hot_ids and a and a[2] > 0 and b[2] > 0:
                    hot_px.setdefault(int(key), []).append([h, a[2], b[2], sold])
                ph = per_house[h]
                ph["u1"] += b[3]
                if a:
                    ph["u0"] += a[3]
                    start_low[(int(key), h)] = a[1]
                if sold >= 1 and b[2] > 0:   # gold listed: items that sell at all
                    ph["g1"] += b[3] * b[2]
                    if a and a[2] > 0:
                        ph["g0"] += a[3] * a[2]
                    if y and y[2] > 0:
                        ph["gy"] += y[3] * y[2]
                        ph["gyn"] += 1
                if not a or a[2] <= 0 or b[2] <= 0 or a[1] <= 0 or b[1] <= 0:
                    continue
                if sold >= LIQ_SOLD and thr >= LIQ_THROUGH and min(a[3], b[3]) >= LIQ_UNITS:
                    w = sold * min(a[2], b[2])   # the lower price: a spike can't weight itself up
                    rm, rl = _ratio(a[2], b[2]), _ratio(a[1], b[1])
                    ph["w"] += w
                    ph["wm"] += w * rm
                    ph["wl"] += w * rl
                    ph["n"] += 1
                    if len(info) > 3 and info[2]:
                        s = sectors.setdefault((info[2], info[3] or ""), {"w": 0.0, "wm": 0.0, "n": set()})
                        s["w"] += w
                        s["wm"] += w * rm
                        s["n"].add(int(key))
                    im = item_moves.setdefault(int(key), [0.0, 0.0])
                    im[0] += w * rm
                    im[1] += w
                if sold >= MOVER_SOLD and a[3] >= MOVER_UNITS and b[3] >= MOVER_UNITS \
                        and a[2] >= MOVER_MIN and b[2] >= MOVER_MIN and 1 / CLIP <= b[2] / a[2] <= CLIP:
                    ok, ws, gone = sales_ok(e, h, sold, a[3], b[3])
                    if not ok:
                        if abs(b[2] / a[2] - 1) >= 0.1:   # only moves big enough to have made a story
                            held.append(["price", int(key), h, _chg(a[2], b[2]), ws, gone])
                    else:
                        movers[h].append([int(key), a[2], b[2], _chg(a[2], b[2]), round(sold), ws, demand(e, h, sold, thr, ws, gone)])
                        if a[1] >= MOVER_MIN and b[1] >= MOVER_MIN and abs(b[1] / a[1] - 1) >= SWING_MIN \
                                and 1 / CLIP <= b[1] / a[1] <= CLIP:
                            swings.append([int(key), h, a[1], b[1], _chg(a[1], b[1])])
                du = b[3] - a[3]
                if sold >= 1 and abs(du) >= SUPPLY_MIN_UNITS and abs(du) >= SUPPLY_MIN_RATIO * max(a[3], 1) \
                        and 1 / CLIP <= b[2] / a[2] <= CLIP:
                    # Listings shrinking is a story only when buyers took them; more listings need no check.
                    ok, ws, gone = sales_ok(e, h, sold, a[3], b[3]) if du < 0 else (True, 0, 0)
                    if ok:
                        supply.append([int(key), h, a[3], b[3], int(du * b[2]), round(sold), min(a[2], b[2]),
                                       demand(e, h, sold, thr, ws, gone) if du < 0 else 0])
                    else:
                        held.append(["supply", int(key), h, round(du / max(a[3], 1), 4), ws, gone])
                        days = range(start // 24, end // 24 + 1)
                        rows = [r for r in e.get("v") or [] if r[0] in days]
                        exp, canc = sum(r[4] for r in rows), sum(r[5] for r in rows)
                        if exp > 0 and exp >= canc:   # mostly timed out, not pulled by their sellers
                            expired.append([int(key), h, a[3], b[3], int(du * b[2]), round(sold), min(a[2], b[2]), ws])

    # Gold traded: vhours [hour, units sold, copper] cover the hour before each key.
    def traded(h, lo, hi):
        rows = [r for r in (vhours or {}).get(str(h)) or [] if lo < r[0] <= hi]
        return sum(r[2] for r in rows), len(rows)

    house_out = []
    for h in hids:
        ph = per_house[h]
        g_now, n_now = traded(h, start, end)
        g_y, n_y = traded(h, start - 24, end - 24)
        g_prev, n_prev = traded(h, start - 24, start)
        house_out.append({
            "id": h, "name": hname[h],
            "mkt": round(ph["wm"] / ph["w"] - 1, 4) if ph["w"] else None,
            "low": round(ph["wl"] / ph["w"] - 1, 4) if ph["w"] else None,
            "n": ph["n"],
            "listed": [int(ph["g0"]), int(ph["g1"]), int(ph["gy"]) if ph["gyn"] else None],
            "units": [ph["u0"], ph["u1"]],
            # gold traded in the window, the same hours yesterday, and the 24 hours before the window;
            # each with the number of scanned hours behind it
            "traded": [g_now, n_now, g_y, n_y, g_prev, n_prev],
        })

    tot = sum(s["w"] for s in sectors.values()) or 1
    sec = [{"cls": c, "sub": s, "chg": round(v["wm"] / v["w"] - 1, 4), "n": len(v["n"]), "share": round(v["w"] / tot, 4)}
           for (c, s), v in sectors.items() if len(v["n"]) >= 3 and v["w"] / tot >= 0.005]
    sec_up = sorted([s for s in sec if s["chg"] >= 0.005], key=lambda s: -s["chg"])[:3]
    sec_dn = sorted([s for s in sec if s["chg"] <= -0.005], key=lambda s: s["chg"])[:3]

    mv_out = {}
    for h in hids:
        rows = movers[h]
        mv_out[str(h)] = {"up": sorted([r for r in rows if r[3] > 0], key=lambda r: -mover_score(r))[:TOP],
                          "down": sorted([r for r in rows if r[3] < 0], key=lambda r: -mover_score(r))[:TOP]}
    swings.sort(key=lambda r: -abs(r[4]))
    supply.sort(key=lambda r: -supply_score(r))
    expired.sort(key=lambda r: -supply_score(r))

    dip_new, dip_open = [], []
    for h in hids:
        for row in (dips or {}).get(h) or (dips or {}).get(str(h)) or []:
            iid = row[0]
            if not isinstance(iid, int):
                continue
            sold, thr = liq_cell(liq, str(iid), lidx.get(h, 99))
            if sold < DIP_SOLD or thr < DIP_THROUGH or row[3] < MOVER_MIN:
                continue
            usual, off = row[3], row[4]
            out = [iid, h, round(usual * (1 + off)), usual, off, row[1], round(sold)]
            was = start_low.get((iid, h))
            (dip_new if was is not None and was > usual * 0.75 else dip_open).append(out)
    dip_new.sort(key=lambda r: r[4])
    dip_open.sort(key=lambda r: r[4])

    # Hotfix tie-ins: [id, guess, window change, house, sold a day, 3-day move, score, market]. The window change
    # is the liquid-items blend where the item is liquid, else its market value in the house where it
    # sells most (any house it was listed in at both ends); None only when no house listed it both times.
    hot = []
    for n in hot_notes:
        its = []
        for it in n["items"][:4]:
            im = item_moves.get(it["id"])
            px = max(hot_px.get(it["id"]) or [], key=lambda r: r[3], default=None)
            chg = round(im[0] / im[1] - 1, 4) if im and im[1] else round(px[2] / px[1] - 1, 4) if px else None
            its.append([it["id"], it.get("dir", 0), chg, px[0] if px else None, round(px[3], 1) if px else None,
                        it.get("net", it.get("move")), it.get("score"), px[2] if px else None])
        hot.append({"d": n["d"], "text": n["text"], "items": its})

    ed = {"start": start, "end": end, "houses": house_out, "sectors": {"up": sec_up, "down": sec_dn},
          "movers": mv_out, "swings": swings[:8], "supply": supply[:8],
          # listings that shrank by expiring unsold: [id, house, units at start, at end, gold change,
          # sold a day, market, units sold in the window]
          "expired": [r for h in hids for r in [x for x in expired if x[1] == h][:4]],
          "dips": {"new": dip_new[:8], "open": dip_open[:8], "n_new": len(dip_new), "n_open": len(dip_open)},
          "hotfix": hot,
          # biggest moves left out because sales didn't drive them (expired or pulled listings)
          "held": [r for k in ("price", "supply") for r in sorted((x for x in held if x[0] == k), key=lambda r: -abs(r[3]))[:5]]}
    ed["outlook"] = outlook(engine, liq, hids, lidx)
    say = say or Phraser(f"{start}-{end}", end)
    ed["headline"], ed["summary"] = write_up(ed, items, hname, say)
    ed["cross"] = cross_house(now_px, houses)
    hs = {str(h): house_stories(ed, h, items, hname, say, supply) for h in hids}
    top = top_stories(hs, ed.pop("_extra"))
    ed["house_stories"] = {k: [st for _, st in v] for k, v in hs.items()}
    ed["stories"] = [st for _, st in top]
    if top and top[0][0] >= 0.1:
        ed["headline"] = top[0][1][1]
    # Each story's price chart: [[hour, lowest buyout, market value, units listed], ...] over the CHART_HOURS to the end.
    done = set()   # Top shares its story lists with the house sections: chart each once
    for st in ed["stories"] + [st for v in ed["house_stories"].values() for st in v]:
        if id(st) in done:
            continue
        done.add(id(st))
        iid, h = st[2], st[3]
        if iid is None:
            continue
        if h is None:   # hotfix or sector story: the house where the item trades most
            h = max(hids, key=lambda x: liq_cell(liq, str(iid), lidx.get(x, 99))[0])
            st[3] = h
        e = (history.get(int(iid) % len(history) if history else 0) or {}).get(str(iid), {}).get(str(h)) or {}
        st.append([[p[0], p[1], p[2], p[3]] for p in e.get("h") or [] if end - CHART_HOURS <= p[0] <= end])
    return ed


# ---------------------------------------------------------------- words

def _pct(x: float, signed: bool = True) -> str:
    p = x * 100
    if abs(p) < 0.05:
        return "0.0%"
    s = f"{p:+.1f}%" if abs(p) < 10 else f"{p:+.0f}%"
    return s if signed else s.lstrip("+")


def gold_text(c: float) -> str:
    g = c / 10000
    if abs(g) >= 1_000_000:
        return f"{g / 1_000_000:.1f}M g"
    if abs(g) >= 10_000:
        return f"{g / 1000:.0f}k g"
    if abs(g) >= 1:
        return f"{g:,.0f}g" if abs(g) >= 100 else f"{g:.1f}g"
    return f"{c / 100:.0f}s"


def _tok(iid: int, items: dict) -> str:
    name = (items.get(str(iid)) or [f"Item {iid}"])[0]
    return f"[[{iid}|{name}]]"


def _times(u0: int, u1: int) -> str:
    r = u1 / max(u0, 1)
    if r >= 1.9:
        words = {2: "doubled", 3: "tripled", 4: "quadrupled"}
        k = round(r)
        return words.get(k, f"rose {r:.0f}x") if abs(r - k) < 0.25 else f"rose {r:.1f}x"
    if r <= 0.55:
        return "halved" if r >= 0.45 else f"fell {round((1 - r) * 100)}%"
    return f"{'rose' if r > 1 else 'fell'} {abs(r - 1) * 100:.0f}%"


REPEAT_HOURS = 7 * 24          # a phrasing isn't reused within this long (scheduled editions)


class Phraser:
    """Picks phrasings for one edition: its tone from the seed, then for each slot a phrasing in that
    tone not used in the last REPEAT_HOURS (used: {"kind:tone:index": hour last used}), chosen by
    hash so the same edition always reads the same. Records what it picked in self.picked."""

    def __init__(self, seed: str, hour: int, used: dict | None = None):
        self.seed, self.hour, self.used = seed, hour, used or {}
        # The tone used least lately (ties broken by the seed), so the four take turns.
        n = {t: sum(1 for k in self.used if k.split(":")[1:2] == [t]) for t in TONES}
        self.tone = min(TONES, key=lambda t: (n[t], self._h("tone" + t)))
        self.picked: dict[str, int] = {}

    def _h(self, key: str) -> int:
        return int(hashlib.sha1(f"{self.seed}|{key}".encode()).hexdigest(), 16)

    def __call__(self, kind: str, slot: str = "", **kw) -> str:
        age = lambda k: -1 if k in self.picked else self.hour - self.used.get(k, -10 ** 9)
        # This edition's tone first; when all its phrasings were used lately, a fresh one in another tone;
        # when every phrasing was used lately, the one used longest ago.
        for tones in ([self.tone], [t for t in TONES if t != self.tone]):
            fresh = [(t, i) for t in tones for i in range(len(T[kind][t])) if age(f"{kind}:{t}:{i}") >= REPEAT_HOURS]
            if fresh:
                t, i = fresh[self._h(kind + slot) % len(fresh)]
                break
        else:
            t, i = max(((t, i) for t in TONES for i in range(len(T[kind][t]))),
                       key=lambda x: (age(f"{kind}:{x[0]}:{x[1]}"), x[0] == self.tone))
        self.picked[f"{kind}:{t}:{i}"] = self.hour
        return T[kind][t][i].format(**kw)


def mover_kind(r: list) -> str:
    """Headline list for a mover row: big or not, and buyer wording only when r[6] (demand) is set."""
    up = r[3] > 0
    kind = ("rise_big" if r[3] >= 0.5 else "rise") if up else ("fall_big" if r[3] <= -0.4 else "fall")
    return kind + "_demand" if up and len(r) > 6 and r[6] else kind


def supply_kind(r: list) -> str:
    if r[3] > r[2]:
        return "supply_up"
    return "supply_down_demand" if len(r) > 7 and r[7] else "supply_down"


def write_up(ed: dict, items: dict, hname: dict, say: Phraser) -> tuple[str, list[str]]:
    """Headline and summary sentences, from the numbers alone, worded by say (tone and phrasings).
    Also sets ed["dek"] (the market mood line) and ed["stories"]: up to six [kind, headline,
    item id or None, house id or None], strongest first, for the splash page."""
    houses = [h for h in ed["houses"] if h["mkt"] is not None]
    lines = []
    nm = lambda i: (items.get(str(i)) or [f"Item {i}"])[0]

    if houses:
        lines.append(say("overall", m=", ".join(f"{h['name']} {_pct(h['mkt'])}" for h in houses),
                         l=", ".join(f"{h['name']} {_pct(h['low'])}" for h in houses)))
    for h in ed["houses"]:
        g_now, n_now, g_y, n_y, g_prev, n_prev = h["traded"]
        bits = []
        l0, l1, ly = h["listed"]
        if l0:
            s = f"gold listed {_pct(l1 / l0 - 1)} to {gold_text(l1)}"
            if ly:
                s += f" ({_pct(l1 / ly - 1)} on this hour yesterday)"
            bits.append(s)
        u0, u1 = h["units"]
        if u0:
            bits.append(f"units listed {_pct(u1 / u0 - 1)}")
        if n_now:
            rate = g_now / n_now
            if n_y >= max(1, n_now // 2) and g_y:
                bits.append(f"{gold_text(g_now)} traded, {_pct(rate / (g_y / n_y) - 1)} on the same hours yesterday")
            elif n_prev and g_prev:
                bits.append(f"{gold_text(g_now)} traded, an hourly pace {_pct(rate / (g_prev / n_prev) - 1)} "
                            f"on the {n_prev} hour{'s' if n_prev != 1 else ''} before")
            else:
                bits.append(f"{gold_text(g_now)} traded")
        if bits:
            lines.append(say("house", h["name"], h=h["name"], bits="; ".join(bits)))

    sec = ed["sectors"]
    secname = lambda s: f"{s['sub'] or s['cls']}" + (f" ({s['cls']})" if s["sub"] and s["sub"] != s["cls"] else "")
    if sec["up"] or sec["down"]:
        bits = []
        if sec["up"]:
            bits.append("up: " + ", ".join(f"{secname(s)} {_pct(s['chg'])}" for s in sec["up"]))
        if sec["down"]:
            bits.append("down: " + ", ".join(f"{secname(s)} {_pct(s['chg'])}" for s in sec["down"]))
        lines.append("Sectors " + "; ".join(bits) + ".")

    stories = []   # (score, kind, headline, item, house)
    movers = [(r, int(h)) for h, m in ed["movers"].items() for r in m["up"] + m["down"]]
    movers.sort(key=lambda x: -mover_score(x[0]))
    told = set()
    for r, h in movers[:4]:
        if r[0] in told:
            continue
        told.add(r[0])
        up = r[3] > 0
        kind = mover_kind(r)
        stories.append((mover_score(r), "rise" if up else "fall",
                        say(kind, str(r[0]), n=nm(r[0]), p=_pct(abs(r[3]), False), h=hname[h]), r[0], h))
    best_up = max((x for x in movers if x[0][3] > 0), key=lambda x: mover_score(x[0]), default=None)
    best_dn = max((x for x in movers if x[0][3] < 0), key=lambda x: mover_score(x[0]), default=None)
    for pick, kind in ((best_up, "riser"), (best_dn, "faller")):
        if pick:
            r, h = pick
            lines.append(say(kind, t2=_tok(r[0], items), h=hname[h], a=gold_text(r[1]), b=gold_text(r[2]),
                             p=_pct(r[3]), q=_pct(r[3], False).lstrip("-")))
    for i, r in enumerate(ed["supply"][:2]):
        stories.append((supply_score(r) * (1 if i == 0 else 0.6), "supply",
                        say(supply_kind(r), str(r[0]), n=nm(r[0]),
                            t=_times(r[2], r[3]), h=hname[r[1]]), r[0], r[1]))
        if i == 0:
            lines.append(say("supply", t2=_tok(r[0], items), h=hname[r[1]], a=f"{r[2]:,}", b=f"{r[3]:,}",
                             g=("+" if r[4] > 0 else "−") + gold_text(abs(r[4]))))
    d = ed["dips"]
    if d["n_new"]:
        r = d["new"][0]
        cnt = f"{d['n_new']} new dip{'s' if d['n_new'] > 1 else ''}"
        rest = f"{d['n_open']} older dip{'s' if d['n_open'] != 1 else ''} still open"
        if d["n_new"] > 1:
            stories.append((0.3 + 0.05 * d["n_new"], "dips", say("dips", c=d["n_new"], n=nm(r[0])), r[0], r[1]))
        lines.append(say("dipline", t2=_tok(r[0], items), c=cnt, h=hname[r[1]], a=gold_text(r[2]),
                         o=_pct(r[4], False).lstrip("-"), u=gold_text(r[3]), r=rest))
    elif d["n_open"]:
        lines.append(f"No new dips; {d['n_open']} still open from before.")
    if sec["up"]:
        s0 = sec["up"][0]
        stories.append((s0["chg"] * 3, "sector", say("sector", s=secname(s0), p=_pct(s0["chg"])), None, None))
    for k, n in enumerate(ed["hotfix"][:HOT_STORIES]):
        if k == 0:
            its = ", ".join(_tok(i[0], items) + (f" {_pct(i[2])}" if i[2] is not None else "") for i in n["items"])
            lines.append(say("hotfix", x=n["text"], i=its))
        lead = max(n["items"], key=_hot_gold, default=None)   # chart the item that trades the most gold
        stories.append((hotfix_score(n, ed["end"]), "hotfix", f"Hotfix: {n['text']}", lead[0] if lead else None, None))

    stories.sort(key=lambda s: -s[0])
    if houses:
        tw = sum(h["traded"][0] or 0 for h in houses)
        avg = (sum(h["mkt"] * (h["traded"][0] or 0) for h in houses) / tw) if tw else sum(h["mkt"] for h in houses) / len(houses)
        mood = say("mood_up" if avg >= 0.005 else "mood_down" if avg <= -0.005 else "mood_flat")
        ed["dek"] = f"{mood}: " + ", ".join(f"{h['name']} {_pct(h['mkt'])}" for h in houses) + " on market value."
    else:
        ed["dek"] = "Too little history for this window yet."
    ed["stories"] = [[k, t, i, h] for _, k, t, i, h in stories[:6]]
    ed["_extra"] = [(sc, [k, t, i, h]) for sc, k, t, i, h in stories if k in ("hotfix", "sector")]
    ed["tone"] = say.tone
    if stories and stories[0][0] >= 0.1:
        return stories[0][2], lines
    return say("quiet"), lines


NEUTRAL = "Blackwater"
CUT = {"Blackwater": 0.15}          # the rest: 5%
GAP_MIN = 0.10                       # profit after the sell house's cut, for a cross-house story


def cross_house(now_px: dict, houses: list[tuple[int, str]]) -> dict:
    """Blackwater against each faction house, from liquid items listed in both at the window's end:
    {"premium": {house: Blackwater's market value vs that house, gold-weighted}, "gaps": [[item, buy
    house, sell house, buy at (lowest), sell at (market), profit after the cut], ...] best first}."""
    hname = dict(houses)
    bw = next((h for h, n in houses if n == NEUTRAL), None)
    if bw is None:
        return {}
    prem, gaps = {}, []
    for f in [h for h, _ in houses if h != bw]:
        w = wr = 0.0
        for iid, per in now_px.items():
            if bw not in per or f not in per:
                continue
            (bl, bm, bs), (fl, fm, fs) = per[bw], per[f]
            wt = min(bs, fs) * fm
            w += wt
            wr += wt * _ratio(fm, bm)
            for buy, sell, (lo, _, _), (_, mk, sold) in ((f, bw, per[f], per[bw]), (bw, f, per[bw], per[f])):
                net = mk * (1 - CUT.get(hname[sell], 0.05))
                if net / lo - 1 >= GAP_MIN and mk / lo <= CLIP:
                    gaps.append([iid, buy, sell, lo, mk, round(net / lo - 1, 4), round(sold)])
        if w:
            prem[str(f)] = round(wr / w - 1, 4)
    gaps.sort(key=lambda g: -g[5] * min(g[6], 500))   # profit, weighted towards what sells
    return {"premium": prem, "gaps": gaps[:6]}


OUTLOOK_MIN_SOLD = 20     # sold a day: only items busy enough for a forecast to matter
OUTLOOK_MIN_MOVE = 0.05   # 5%+ expected over 3 days
OUTLOOK_N = 5


def outlook(engine: dict | None, liq: dict, hids: list, lidx: dict) -> dict:
    """The pricing engine's (engine.py) biggest expected 3-day moves among busy items, per house:
    {house: {"up": [[item, change, fair price now, price in 3 days, sold a day]], "down": [...]}}."""
    out = {}
    if not engine or not engine.get("items"):
        return out
    for h in hids:
        rows = []
        for iid, per in engine["items"].items():
            rec = per.get(str(h))
            if not rec:
                continue
            sold = liq_cell(liq, iid, lidx.get(h, 99))[0]
            if sold < OUTLOOK_MIN_SOLD:
                continue
            chg = round(rec[3] / rec[0] - 1, 4) if rec[0] else 0
            if abs(chg) >= OUTLOOK_MIN_MOVE:
                rows.append([int(iid), chg, rec[0], rec[3], round(sold, 1)])
        # ranked by move x a damped weight on how much it trades, like the movers
        key = lambda r: abs(r[1]) * math.log10(10 + r[4])
        out[str(h)] = {"up": sorted([r for r in rows if r[1] > 0], key=key, reverse=True)[:OUTLOOK_N],
                       "down": sorted([r for r in rows if r[1] < 0], key=key, reverse=True)[:OUTLOOK_N]}
    return out


def house_stories(ed: dict, h: int, items: dict, hname: dict, say: Phraser, supply: list | None = None,
                  n: int = HOUSE_STORIES) -> list:
    """Up to n stories for one house, strongest first, as (score, [kind, headline, item, house]), all
    about that house: its biggest movers both ways, its largest supply shifts and its new dips, ranked
    like Top (move x gold traded a day). The first is the house's lead story. Blackwater, the neutral
    house the other two trade through, also gets its best routes to and from Horde and Alliance."""
    nm = lambda i: (items.get(str(i)) or [f"Item {i}"])[0]
    m = ed["movers"].get(str(h)) or {"up": [], "down": []}
    out = []   # (score, kind, headline, item)
    for r in m["up"][:4] + m["down"][:4]:
        up = r[3] > 0
        kind = mover_kind(r)
        out.append((mover_score(r), "rise" if up else "fall",
                    say(kind, f"{h}:{r[0]}", n=nm(r[0]), p=_pct(abs(r[3]), False), h=hname[h]), r[0]))
    for r in [r for r in (supply if supply is not None else ed["supply"]) if r[1] == h][:3]:
        out.append((supply_score(r), "supply", say(supply_kind(r),
                    f"{h}:{r[0]}", n=nm(r[0]), t=_times(r[2], r[3]), h=hname[h]), r[0]))
    for r in [r for r in ed.get("expired") or [] if r[1] == h][:EXPIRE_STORIES]:
        out.append((supply_score(r) * EXPIRE_WEIGHT, "expire", say("expire", f"{h}:{r[0]}", n=nm(r[0]),
                    t=_times(r[2], r[3]), h=hname[h], c=f"{r[7]:,}"), r[0]))
    ol = (ed.get("outlook") or {}).get(str(h)) or {}
    for kind, rows in (("outlook_up", ol.get("up") or []), ("outlook_down", ol.get("down") or [])):
        if rows:   # one forecast story each way, scored below a real move of the same size
            r = rows[0]
            out.append((0.15 + min(abs(r[1]), 0.5) * 0.5, "outlook", say(kind, f"{h}:{r[0]}", n=nm(r[0]),
                        p=_pct(abs(r[1]), False), h=hname[h]), r[0]))
    dips = [r for r in ed["dips"]["new"] if r[1] == h]
    if len(dips) > 1:
        out.append((0.3 + 0.05 * len(dips), "dips", say("dips", str(h), c=len(dips), n=nm(dips[0][0])), dips[0][0]))
    seen, res = set(), []
    for sc, k, t, i in sorted(out, key=lambda x: -x[0]):
        if i not in seen:
            seen.add(i)
            res.append((sc, [k, t, i, h]))
    if hname[h] != NEUTRAL:
        return res[:n]
    cross = []
    for g in (ed.get("cross") or {}).get("gaps") or []:
        if g[0] in seen or len(cross) >= 2:
            continue
        seen.add(g[0])
        cross.append((GAP_SCORE, ["gap", say("gap", f"{g[0]}:{g[1]}", n=nm(g[0]), a=hname[g[1]], b=hname[g[2]], p=_pct(g[5], False)),
                      g[0], g[2]]))
    return res[:n - len(cross)] + cross


def top_stories(house: dict, extra: list, n: int = TOP_STORIES) -> list:
    """Top: every house's lead story, then the strongest of all the houses' stories and the edition-wide
    ones (hotfixes, sectors), as (score, story), strongest first, one story per item and house."""
    pool = [x for v in house.values() for x in v] + list(extra)
    pick, seen = [], set()
    for x in [v[0] for v in house.values() if v] + sorted(pool, key=lambda x: -x[0]):
        key = (x[1][2], x[1][3]) if x[1][2] is not None else (x[1][1],)
        if key in seen or len(pick) >= n:
            continue
        seen.add(key)
        pick.append(x)
    return sorted(pick, key=lambda x: -x[0])


PATCH_KEEP = 30                 # patch-note articles kept (newest notes that name items)


def _series_daily(entry: dict, first_day: int, end: int) -> list:
    """[[hour, lowest, market], ...]: one point a day (noon) from first_day, from the daily points and,
    where we have them, the average of that day's hourly points."""
    days = {d[0]: [d[1], d[2]] for d in entry.get("d") or [] if d[0] >= first_day}
    by: dict[int, list] = {}
    for p in entry.get("h") or []:
        if p[0] // 24 >= first_day and p[0] <= end:
            by.setdefault(p[0] // 24, []).append(p)
    for day, pts in by.items():
        days[day] = [round(sum(p[1] for p in pts) / len(pts)), round(sum(p[2] for p in pts) / len(pts))]
    return [[day * 24 + 12, v[0], v[1]] for day, v in sorted(days.items())]


def patch_articles(patch: dict | None, history: dict, items: dict, houses: list[tuple[int, str]], liq: dict,
                   hour: int, keep: int = PATCH_KEEP) -> list:
    """Short articles for the newest Blizzard notes that name auction house items (patchnotes.json):
    headline, the note, the rule's call, what the price did, and a daily price chart from a week before
    the note to now in the house where the item trades most. Worded like the editions (four tones), the
    tone and phrasings fixed per note so an article reads the same every hour."""
    hids = [h for h, _ in houses]
    hname = dict(houses)
    lidx = {h: i for i, h in enumerate((liq or {}).get("houses") or hids)}
    out = []
    for n in (patch or {}).get("notes") or []:
        if not n.get("items"):
            continue
        say = Phraser(f"patch|{n['d']}|{n['text']}", hour)
        main = n["items"][0]
        iid = main["id"]
        h = max(hids, key=lambda x: liq_cell(liq, str(iid), lidx.get(x, 99))[0])
        entry = (history.get(int(iid) % len(history)) or {}).get(str(iid), {}).get(str(h)) or {}
        try:
            nday = calendar.timegm(time.strptime(n["d"], "%Y-%m-%d")) // 86400
        except ValueError:
            continue
        chart = _series_daily(entry, nday - 7, hour)
        last = (entry.get("h") or [[0, 0, 0]])[-1]
        before = [p for p in chart if p[0] // 24 <= nday]
        since = (last[2] / before[-1][2] - 1) if before and before[-1][2] and last[2] and last[0] >= hour - 3 else None
        d = main.get("dir", 0)
        why = (main.get("why") or "no clear rule").rstrip(".").replace(": ", ", so ")
        why = "the " + why[0].lower() + why[1:] if why.lower().startswith("item") else why[0].lower() + why[1:]
        body = [say("patch_call", why=why,
                    dir="up" if d > 0 else "down" if d < 0 else "no call", conf=main.get("conf") or "low")]
        if main.get("move") is not None:
            # Scored net of the whole market's move (patchnotes.net_move), so that is the figure quoted.
            body.append(say("patch_scored", p=_pct(main.get("net", main["move"])),
                            s={"hit": "right", "miss": "wrong", "flat": "flat (under 5%)"}.get(main.get("score"), "unscored")))
        if since is not None:
            body.append(say("patch_since", p=_pct(since), h=hname[h]))
        others = [i["name"] for i in n["items"][1:4]]
        if others:
            body.append("Also named: " + ", ".join(others) + ".")
        out.append({"d": n["d"], "cat": n.get("cat", ""), "text": n["text"], "src": n.get("src", ""), "tone": say.tone,
                    "headline": say("patch_up" if d > 0 else "patch_down" if d < 0 else "patch_none", n=main["name"]),
                    "body": body, "id": iid, "house": h, "since": round(since, 4) if since is not None else None,
                    "items": [[i["id"], i.get("dir", 0), i.get("net", i.get("move")), i.get("score")] for i in n["items"][:6]],
                    "chart": chart, "mark": nday * 24})
        if len(out) >= keep:
            break
    return out


def title_for(name: str, start: int, end: int) -> str:
    a, b = local(start), local(end)
    return f"{name} edition · {_date(b)}, {_clock(a)} to {_clock(b)} {tz_name(end)}"


def index_series(history: dict, houses: list[tuple[int, str]], liq: dict, end: int, hours: int = 24) -> dict:
    """Per house, a gold-weighted market value index of liquid items over the last `hours`:
    [[hour, ratio to the first hour], ...]. Same items and weights for every hour (the items liquid
    now and priced at both the first and that hour), like a fixed-basket price index."""
    hids = [h for h, _ in houses]
    lidx = {h: i for i, h in enumerate((liq or {}).get("houses") or hids)}
    start = end - hours
    acc = {h: [[0.0, 0.0] for _ in range(hours + 1)] for h in hids}
    # Per hour, how many basket items were scanned at both that hour and the one before, and how many
    # of those moved over 10% up / down. A hour when a third or more of the basket jumps the same way
    # is a break in how prices were recorded (a collector change), not trading: the index links
    # through it (it changes level by 0 that hour) instead of showing a fake market-wide jump.
    moves = {h: [[0, 0, 0] for _ in range(hours + 1)] for h in hids}
    for shard in history.values():
        for key, entry in shard.items():
            if not key.isdigit():
                continue
            for h in hids:
                e = entry.get(str(h))
                pts = (e or {}).get("h") or []
                if not pts or pts[-1][0] < start:
                    continue
                sold, thr = liq_cell(liq, key, lidx.get(h, 99))
                if sold < LIQ_SOLD or thr < LIQ_THROUGH:
                    continue
                by = {p[0]: p for p in pts if p[0] >= start - 2}
                base = next((by[x] for x in range(start, start - 3, -1) if x in by), None)
                if not base or base[2] <= 0 or base[3] < LIQ_UNITS:
                    continue
                w = sold * base[2]
                last = base
                for k in range(hours + 1):
                    p = by.get(start + k) or last   # carry the last price over an unscanned hour
                    if k and start + k in by and last[0] == start + k - 1 and last[2] > 0 and p[2] > 0:
                        mv = moves[h][k]
                        mv[0] += 1
                        mv[1] += p[2] > last[2] * BREAK_MOVE
                        mv[2] += p[2] * BREAK_MOVE < last[2]
                    last = p
                    if p[2] > 0:
                        acc[h][k][0] += w * _ratio(base[2], p[2])
                        acc[h][k][1] += w
    out = {}
    for h in hids:
        pts, adj, prev = [], 1.0, None
        for k, (a, b) in enumerate(acc[h]):
            if not b:
                continue
            v = a / b
            n, up, dn = moves[h][k]
            if prev is not None and n >= 20 and max(up, dn) >= BREAK_SHARE * n:
                adj *= prev / v
            prev = v
            pts.append([start + k, round(v * adj, 5)])
        out[str(h)] = pts
    return out


def update(prev: dict | None, hour: int, now: int, build, index=None, patch=None) -> dict:
    """The new bulletin.json: prev carried forward, the rolling edition rebuilt, and a scheduled
    edition added when one is due. build(start, end) returns an edition's body."""
    editions = list((prev or {}).get("editions") or [])
    have = {e["id"] for e in editions}
    used = {k: v for k, v in ((prev or {}).get("used") or {}).items() if hour - v < REPEAT_HOURS}
    due = due_edition(hour, have)
    if due:
        eid, name, start, slot = due
        say = Phraser(eid, hour, used)
        ed = build(start, hour, say)
        ed.update({"id": eid, "name": name, "title": title_for(name, start, hour), "slot": slot, "at": now})
        editions.insert(0, ed)
        used.update(say.picked)   # only scheduled editions use phrasings up; the rolling one just avoids them
    rolling = build(hour - ROLLING_HOURS, hour, Phraser(f"rolling-{hour}", hour, used))
    rolling.update({"id": "rolling", "name": "Last 6 hours", "title": title_for("Rolling", hour - ROLLING_HOURS, hour)
                    .replace("Rolling edition", "Last 6 hours"), "at": now})
    return {"updatedAt": now, "hour": hour, "tz": "America/Chicago", "index": index or {}, "used": used,
            "patch": patch if patch is not None else (prev or {}).get("patch") or [],
            "schedule": [{"hour": s, "id": k, "name": n} for s, k, n in SLOTS],
            "rolling": rolling, "editions": editions[:KEEP]}


# ---------------------------------------------------------------- one-off runs

def main() -> int:
    """Build an edition from a folder of site data: python collector/bulletin.py --data site/data
    [--from HOUR --to HOUR] (UTC hour numbers, unix time // 3600). Writes bulletin.json there."""
    import argparse
    import json
    from pathlib import Path
    import dips as dips_mod

    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="site/data")
    ap.add_argument("--from", dest="start", type=int)
    ap.add_argument("--to", dest="end", type=int)
    ap.add_argument("--name", default="Special")
    args = ap.parse_args()
    d = Path(args.data)
    load = lambda n: json.loads((d / n).read_text()) if (d / n).exists() else None
    meta = load("meta.json")
    houses = [(h["id"], h["name"]) for h in meta["houses"]]
    history = {i: load(f"history/{i}.json") or {} for i in range(int(meta.get("shards", 64)))}
    items, liq, patch = load("items.json"), load("liquidity.json"), load("patchnotes.json")
    hour = max(p[0] for s in history.values() for e in s.values() for x in e.values() for p in (x.get("h") or [])[-1:])
    dp = dips_mod.build(history, [h for h, _ in houses], hour // 24)
    build = lambda s, e, say=None: build_edition(history, items, houses, liq, meta.get("vhours"), dp, patch, s, e, say)
    idx = index_series(history, houses, liq, hour)
    pa = patch_articles(patch, history, items, houses, liq, hour)
    prev = load("bulletin.json")
    if args.start is not None:
        end = args.end or hour
        ed = build(args.start, end)
        ed.update({"id": f"special-{args.start}-{end}", "name": args.name, "title": title_for(args.name, args.start, end),
                   "at": int(time.time())})
        out = update(prev, hour, int(time.time()), build, idx, pa)
        out["editions"] = [ed] + [e for e in out["editions"] if e["id"] != ed["id"]]
    else:
        out = update(prev, hour, int(time.time()), build, idx, pa)
    (d / "bulletin.json").write_text(json.dumps(out, separators=(",", ":")))
    print(f"bulletin.json: {len(out['editions'])} editions; rolling headline: {out['rolling']['headline']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
