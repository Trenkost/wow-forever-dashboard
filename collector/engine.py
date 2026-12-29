"""Pricing engine: fair price, 1-day and 3-day forecasts with a likely range, and engine-picked buys.

Standard library only. The models are gradient-boosted trees fitted offline (tools/engine_fit/,
see README "Pricing engine") on Forever AH's hourly listing snapshots, Nov 13 - Dec 16 2026,
and exported to engine_model.json. Each hourly run computes the same inputs from this site's
own hourly history and walks the trees.

What a forecast means: where the item's price settles, as the median over the 24 hours ending
1 or 3 days from now of the 10th-percentile unit buyout. "Fair price" is the 1-day value: what a
unit realistically sells for over the next day. q20/q80 models give a likely range (in the
held-out test about 6 in 10 outcomes fell inside it).

Backtest (fitted on Nov 13-30, scored on Dec 1-12): rank correlation with the outcome about
0.62 at 1 day against 0.46 for the best single indicator; engine-picked buys (10%+ expected
profit after cut and deposit) won 89-90% in Horde and Alliance under a strict sold test.

Hourly points are [hour, min, market, units, p10]; p10 was added Dec 16 2026, so older points
fall back to the market value.
"""

from __future__ import annotations

import datetime
import json
import math
import os
from pathlib import Path

MODEL_PATH = Path(__file__).with_name("engine_model.json")
NOTES_PATH = Path(__file__).with_name("invest_notes.json")

WINDOW = 264           # hours of history read per item: 7-day windows, 3 days back, plus smoothing
FFILL = 6              # an hour without a point keeps the last price for up to 6 hours (as in training)
RESET_HOUR = 135       # weekly reset: Tuesday 15:00 UTC, in hours from Thursday 00:00 (epoch hour 0)
HOUSE_CODE = {114: 0, 111: 1, 117: 2}
CATS = ["consumable", "material", "speculative", "recipe", "gear", "cosmetic", "vendor trash",
        "crates & writs", "quest", "bags", "other"]
QUALITY = {"POOR": 0, "COMMON": 1, "UNCOMMON": 2, "RARE": 3, "EPIC": 4, "LEGENDARY": 5}
DEPOSIT = {"faction": 0.60, "neutral": 3.00}   # 24-hour deposit as a share of vendor price (spreads.py)

# Engine buys: the rule that was backtested (Dec 1-12, held out).
BUY_MARGIN = 0.10      # expected profit after cut and one deposit, as a share of the buy price
BUY_MIN_UNITS = 20     # average units listed over the last 24 hours
BUY_MIN_LEAVE = 20     # units leaving the book per day (sold, cancelled or expired), last 7 days
BUY_MIN_PRICE = 100    # copper: 1s or more
BUY_MAX = 300          # rows kept per house

# Supply shocks: a hotfix or patch note the rules (patchnotes.py) call as changing an item's supply or
# demand. For SHOCK_DAYS after it, the engine reads that item (and what is crafted from it) only from
# the hours after the change, makes no buy calls until units listed settle, and widens its ranges.
# Dec 17 2026 is why: "more herbs" crashed herbs 30-50% in a day while the 7-day inputs still called
# them cheap and the engine listed Swiftthistle, Dreamfoil and Rosecap as buys.
SHOCK_DAYS = 7
SHOCK_SETTLE = 48      # hours before buy calls can come back
SHOCK_STILL = 0.15     # ...and then only once units listed moved under 15% and price under 5% in 24 hours
SHOCK_STILL_PRICE = 0.05
SHOCK_WIDEN = 0.20     # ranges widen by up to 20% each side, shrinking to nothing over SHOCK_DAYS
SHOCK_ROLES = ("item", "material", "group", "recipe")
SHOCK_BLANK = ("dev24", "dev7d", "bb7d", "bb20h", "rsi_h", "mom7d")
SHOCK_P24 = 0.5        # after a hotfix the next-day call runs at half strength, and the 3-day call is
                       # "stays put" (live week Dec 17-23: 3-day error 27.1% for stays put vs 28.1% for the model)
GRADE_A_ONLY = ("crates & writs",)   # types bought only at grade A (live week: 72% won at any grade)
RANGE_STRETCH72 = {"crates & writs": 1.35}  # 3-day range stretch: 48% of outcomes landed inside, vs ~60%
TOMORROW_W = 0.35      # "tomorrow" (display only): the next-day move at 35% strength. The full move ranks
                       # items well but overshoots the level (live week: error 5.2% vs 5.8% at full strength)
# Bias self-correction from the engine's own recent misses (track() / bias()). ENGINE_BIAS=0 turns it off.
BIAS_ON = os.environ.get("ENGINE_BIAS", "1") != "0"
BIAS_CAP = 0.03        # at most a 3% shift
BIAS_DAYS = 7          # snapshots of the last 7 days
BIAS_MIN_SNAPS = 2
BIAS_MIN_ITEMS = 100   # per snapshot and house
TRACK_EVERY = 24       # hours between snapshots
TRACK_KEEP = 11 * 24   # long enough for 72-hour outcomes of 7 days of snapshots
TRACK_ITEMS = 1000     # most-listed items per house in a snapshot

LABELS = {
    "dev24": "vs its 24h typical", "dev7d": "vs its 7-day typical", "bb7d": "7-day Bollinger",
    "bb20h": "20-hour Bollinger", "rsi_h": "hourly RSI", "mom24": "24h move", "mom72": "3-day move",
    "mom7d": "trend of the weekly price", "min_gap": "lowest listing vs the rest", "supply": "supply vs its 7-day norm",
    "supply24": "24h supply change", "turnover24": "units leaving per day", "lqty": "units listed",
    "vol7d": "volatility", "lprice": "price level", "vs_vendor": "price vs vendor", "xhouse": "vs the other houses",
    "sec_mom24": "its item type's 24h move", "sec_dev7d": "its item type vs 7 days", "quality": "quality",
    "ilvl": "item level", "hod": "hour of day", "since_reset": "time since weekly reset",
    "cat_code": "item type", "house_code": "house",
}

_model = None


def load_model(path: Path = MODEL_PATH) -> dict:
    global _model
    if _model is None or path != MODEL_PATH:
        _model = json.loads(path.read_text())
    return _model


def spec_ids(path: Path = NOTES_PATH) -> set:
    try:
        notes = json.loads(path.read_text())
    except (OSError, ValueError):
        return set()
    return {int(i["id"]) for i in notes.get("items", []) if i.get("group") in ("cooldown", "raid", "endgame")}


def category(info: list | None, item_id: int, spec: set) -> str:
    """Same buckets as the backtests (indicator-test/load.py)."""
    if item_id in spec:
        return "speculative"
    info = info or []
    name = info[0] if len(info) > 0 else ""
    q = info[1] if len(info) > 1 else ""
    c = info[2] if len(info) > 2 else ""
    s = info[3] if len(info) > 3 else ""
    if c in ("Armor", "Weapon"):
        return "gear"
    if name.startswith("Craftsman's Writ") or name.startswith("Waylaid Crate"):
        return "crates & writs"
    if c == "Miscellaneous" and q == "POOR":
        return "vendor trash"
    if (c == "Miscellaneous" and s != "Reagent") or "Firework" in name:
        return "cosmetic"
    if c in ("Consumable", "Projectile"):
        return "consumable"
    if c in ("Trade Goods", "Reagent") or (c == "Miscellaneous" and s == "Reagent"):
        return "material"
    if c == "Recipe":
        return "recipe"
    if c in ("Container", "Quiver"):
        return "bags"
    if c in ("Quest", "Key"):
        return "quest"
    return "other"


# ---------------------------------------------------------------- pandas-equivalent helpers

def _ffill(xs: list, limit: int = FFILL) -> list:
    out, last, gap = [], None, 0
    for x in xs:
        if x is None:
            gap += 1
            out.append(last if last is not None and gap <= limit else None)
        else:
            last, gap = x, 0
            out.append(x)
    return out


def _median(vals: list) -> float:
    v = sorted(vals)
    n = len(v)
    return v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2


def _win(xs: list, end: int, w: int) -> list:
    return [x for x in xs[max(0, end - w + 1): end + 1] if x is not None]


def _rmed(xs: list, end: int, w: int, minp: int):
    v = _win(xs, end, w)
    return _median(v) if len(v) >= minp else None


def _rmean_std(xs: list, end: int, w: int, minp: int):
    v = _win(xs, end, w)
    if len(v) < max(minp, 2):
        return None, None
    m = sum(v) / len(v)
    return m, math.sqrt(sum((x - m) ** 2 for x in v) / (len(v) - 1))


def _sub(a, b):
    return None if a is None or b is None else a - b


def _rsi(lx: list, n: int = 14):
    """Wilder RSI on log price (the dashboard's formula), at the last hour."""
    cush = 0.005 / n
    a = 1 / n
    ag = al = None
    count = 0
    prev = None
    for x in lx:
        d = 0.0 if (x is None or prev is None) else x - prev
        prev = x
        g, l = max(d, 0.0), max(-d, 0.0)
        ag = g if ag is None else (1 - a) * ag + a * g
        al = l if al is None else (1 - a) * al + a * l
        count += 1
    if count < n:
        return None
    return 100 - 100 / (1 + (ag + cush) / (al + cush))


# ---------------------------------------------------------------- features

def series(entry: dict, now_hour: int, window: int = WINDOW, since: int | None = None):
    """Dense hourly lists ending at now_hour: smoothed log price lx, log lowest, log1p units, raw units.
    since: ignore points before this hour (a hotfix changed supply then; the old prices are another market)."""
    start = now_hour - window + 1
    P = [None] * window
    MN = [None] * window
    Q = [None] * window
    for p in entry.get("h") or ():
        i = p[0] - start
        if 0 <= i < window and (since is None or p[0] >= since):
            ref = p[4] if len(p) > 4 and p[4] else p[2]
            if ref and ref > 0 and p[1] and p[1] > 0:
                P[i], MN[i], Q[i] = ref, p[1], p[3]
    if P[-1] is None and all(x is None for x in P[-FFILL:]):
        return None
    Pf, MNf, Qf = _ffill(P), _ffill(MN), _ffill(Q)
    lraw = [math.log(x) if x else None for x in Pf]
    lx = [_rmed(lraw, i, 6, 3) for i in range(window)]
    lmin = [math.log(x) if x else None for x in MNf]
    lq = [math.log1p(x) if x is not None else None for x in Qf]
    return lx, lmin, lq, Qf


def base_features(lx, lmin, lq, Qf, post: int | None = None) -> dict | None:
    """post: hours of history since a supply shock. The 7-day inputs then use what there is
    (12 hours at least), so "typical" means typical since the change."""
    t = len(lx) - 1
    if lx[t] is None:
        return None
    m7 = 72 if post is None else max(12, min(72, post // 2))
    f = {}
    f["dev24"] = _sub(lx[t], _rmed(lx, t, 24, 12))
    med7 = _rmed(lx, t, 168, m7)
    f["dev7d"] = _sub(lx[t], med7)
    m, s = _rmean_std(lx, t, 168, 84 if post is None else m7)
    f["bb7d"] = (lx[t] - m) / (2 * s) if s and s > 1e-4 else None
    m, s = _rmean_std(lx, t, 20, 10)
    f["bb20h"] = (lx[t] - m) / (2 * s) if s and s > 1e-4 else None
    f["rsi_h"] = _rsi(lx)
    f["mom24"] = _sub(lx[t], lx[t - 24])
    f["mom72"] = _sub(lx[t], lx[t - 72])
    f["mom7d"] = _sub(med7, _rmed(lx, t - 72, 168, 72))
    f["min_gap"] = _sub(lmin[t], lx[t])
    f["supply"] = _sub(lq[t], _rmed(lq, t, 168, m7))
    f["supply24"] = _sub(lq[t], lq[t - 24])
    leave = [None] + [None if (Qf[i - 1] is None or Qf[i] is None) else max(0, Qf[i - 1] - Qf[i]) for i in range(1, len(Qf))]
    lv = _win(leave, t, 24)
    qv = _win(Qf, t, 24)
    qm = sum(qv) / len(qv) if len(qv) >= 12 else None
    f["turnover24"] = sum(lv) / qm if len(lv) >= 12 and qm else None
    f["lqty"] = lq[t]
    d = [None if (lx[i] is None or lx[i - 1] is None) else lx[i] - lx[i - 1] for i in range(1, len(lx))]
    dv = _win(d, len(d) - 1, 168)
    if len(dv) >= m7:
        dm = sum(dv) / len(dv)
        f["vol7d"] = math.sqrt(sum((x - dm) ** 2 for x in dv) / (len(dv) - 1))
    else:
        f["vol7d"] = None
    f["lprice"] = lx[t]
    # extras used by the buy rule, not by the model
    lv7 = _win(leave, t, 168)
    f["_leave_day"] = sum(lv7) / len(lv7) * 24 if lv7 else 0
    f["_units24"] = qm or 0
    return f


# ---------------------------------------------------------------- trees

def _walk(tree: list, x: list, contrib: list | None = None) -> float:
    node = tree[0]
    k = 0
    while len(node) > 1:
        fi, thr, left, right, dleft, mtype, ival = node
        v = x[fi]
        if v is None or v != v:
            if mtype == 2 or mtype == 1:
                go = left if dleft else right
            else:
                go = left if 0.0 <= thr else right
        elif mtype == 1 and v == 0.0:
            go = left if dleft else right
        else:
            go = left if v <= thr else right
        child = tree[go]
        if contrib is not None:
            cval = child[0] if len(child) == 1 else child[6]
            contrib[fi] += cval - ival
        node = child
    return node[0]


def predict(trees: list, x: list, contrib: list | None = None) -> float:
    return sum(_walk(t, x, contrib) for t in trees)


def _why(contrib: list, n: int = 3) -> list:
    """Top inputs behind a forecast: [[feature index, effect on log price], ...] (Saabas path attribution)."""
    top = sorted(range(len(contrib)), key=lambda i: -abs(contrib[i]))[:n]
    return [[i, round(contrib[i], 2)] for i in top if abs(contrib[i]) >= 0.01]


# ---------------------------------------------------------------- supply shocks

def note_hour(note: dict) -> int:
    """When a note took effect, in epoch hours: when the collector first saw it, else the start of
    the next day (Blizzard dates hotfixes by the US day; Dec 17's went live at 01:00 UTC Dec 18)."""
    if note.get("seen"):
        return int(note["seen"])
    y, m, d = (int(x) for x in note["d"][:10].split("-"))
    return (datetime.date(y, m, d) - datetime.date(1970, 1, 1)).days * 24 + 24


def shocks(patch: dict | None, recipes: dict | None, now_hour: int, price=None, days: int | None = SHOCK_DAYS) -> dict:
    """{item id (str): [hour, dir, why, source]} for items a recent note changes. source "note" for
    items the note calls (medium confidence, or any product call), "product" for items crafted
    from them (patchnotes.downstream, no cap). The latest note wins when two touch one item.
    days=None returns every note's shocks, for dropping them from training (tools/engine_fit/final.py)."""
    out: dict[str, list] = {}
    for n in (patch or {}).get("notes") or ():
        try:
            h = note_hour(n)
        except (KeyError, ValueError):
            continue
        if h > now_hour or (days is not None and h <= now_hour - days * 24):
            continue
        calls = {}
        for it in n.get("items") or ():
            if not it.get("dir"):
                continue
            if (it.get("conf") == "medium" and it.get("role") in SHOCK_ROLES) or it.get("role") == "product":
                k = str(it["id"])
                if k not in out or out[k][0] < h:
                    out[k] = [h, it["dir"], it.get("why", ""), "product" if it.get("role") == "product" else "note"]
                if it.get("role") != "product":
                    calls[int(it["id"])] = (it["dir"], it.get("name", ""))
        if calls and recipes:
            try:
                from patchnotes import downstream
            except Exception:  # pragma: no cover
                continue
            for pid, (d, why) in downstream(calls, recipes, price or (lambda i: None)).items():
                k = str(pid)
                if k not in out or out[k][0] < h:
                    out[k] = [h, d, why, "product"]
    return out


def _settled(f: dict, post: int) -> bool:
    s24, m24 = f.get("supply24"), f.get("mom24")
    return (post >= SHOCK_SETTLE and s24 is not None and m24 is not None
            and abs(s24) < SHOCK_STILL and abs(m24) < SHOCK_STILL_PRICE)


# ---------------------------------------------------------------- run

def build(history: dict, shards: int, houses: list, now_hour: int, items: dict, vendor: dict,
          cuts: dict, spec: set | None = None, model: dict | None = None, shock: dict | None = None,
          bias: dict | None = None, raw_out: dict | None = None) -> dict:
    """houses: [(hid, name)]. Returns engine.json: per item and house the forecasts, plus engine buys.
    shock: shocks() output; those items are read from the change on, get no buy calls until they
    settle, wider ranges, and stay out of their item type's sector inputs.
    bias: bias() output, {"24": {hid: b}, "72": {hid: b}} in log units, taken off every forecast.
    raw_out: filled with {(item, hid): (p24, p72, lx, units)} raw model moves of liquid, unshocked items, for track()."""
    shock = shock or {}
    bias = bias if BIAS_ON else None
    model = model or load_model()
    feats = model["features"]
    M = model["models"]
    spec = spec_ids() if spec is None else spec
    hids = [h for h, _ in houses]
    rows = {}                       # (item, hid) -> features
    lxs = {}                        # item -> {hid: lx now}
    for s in range(shards):
        for key, per in (history.get(s) or history.get(str(s)) or {}).items():
            if ":" in key:
                continue
            for hid in hids:
                e = per.get(str(hid))
                if not e:
                    continue
                sh = shock.get(key)
                post = now_hour - sh[0] + 1 if sh else None
                ser = series(e, now_hour, since=sh[0] if sh else None)
                if not ser:
                    continue
                f = base_features(*ser, post=post)
                if f is None:
                    continue
                f["_post"] = post
                f["_settled"] = post is None or _settled(f, post)
                if not f["_settled"]:
                    # Mid-slide there is no "typical" price to revert to: hours after the change are
                    # still moving. Leave those inputs blank (the trees' missing-value path) until it settles.
                    for nm in SHOCK_BLANK:
                        f[nm] = None
                rows[(key, hid)] = f
                lxs.setdefault(key, {})[hid] = f["lprice"]
    # type-level moves per house, and cross-house gap
    cats = {}
    by = {}
    for (key, hid), f in rows.items():
        c = cats.get(key)
        if c is None:
            c = cats[key] = category(items.get(key), int(key), spec)
        if key not in shock:  # a hotfix crash in herbs would drag every material's sector inputs
            by.setdefault((hid, c), []).append(f)
    sec = {}
    for k, fs in by.items():
        sec[k] = {}
        for nm in ("mom24", "dev7d"):
            v = [f[nm] for f in fs if f[nm] is not None]
            sec[k][nm] = _median(v) if v else None
    hod = now_hour % 24
    since = (now_hour - RESET_HOUR) % 168
    out = {}
    paused: dict[str, list] = {}
    buys = {str(h): [] for h in hids}
    for (key, hid), f in rows.items():
        info = items.get(key) or []
        c = cats[key]
        others = [v for h, v in lxs[key].items() if h != hid and v is not None]
        vend = vendor.get(key) or 0
        f["vs_vendor"] = max(-1.0, min(8.0, f["lprice"] - math.log(vend))) if vend > 0 else None
        f["xhouse"] = f["lprice"] - sum(others) / len(others) if others else None
        f["sec_mom24"] = sec.get((hid, c), {}).get("mom24")
        f["sec_dev7d"] = sec.get((hid, c), {}).get("dev7d")
        f["quality"] = QUALITY.get(info[1]) if len(info) > 1 else None
        f["ilvl"] = info[5] if len(info) > 5 and info[5] else None
        f["hod"], f["since_reset"] = hod, since
        f["cat_code"], f["house_code"] = CATS.index(c), HOUSE_CODE.get(hid, 0)
        x = [f.get(n) for n in feats]
        c72 = [0.0] * len(feats)
        lx = f["lprice"]
        p24 = predict(M["p_24"], x)
        p72 = predict(M["p_72"], x, c72)
        q = {k: predict(M[k], x) for k in ("q20_24", "q80_24", "q20_72", "q80_72")}
        if raw_out is not None and key not in shock and f["_units24"] >= BUY_MIN_UNITS:
            raw_out[(key, hid)] = (p24, p72, lx, f["_units24"])
        post = f["_post"]
        b24 = ((bias or {}).get("24") or {}).get(str(hid), 0.0)
        b72 = ((bias or {}).get("72") or {}).get(str(hid), 0.0)
        if post is not None:
            # After a hotfix: half-strength next-day call; for 3 days assume it stays put.
            d24, d72 = p24 * SHOCK_P24 - p24, -p72
        else:
            d24 = d72 = 0.0
        d24 -= b24
        d72 -= b72
        price = lambda r: int(round(math.exp(lx + r)))
        lo24, hi24 = sorted((price(q["q20_24"] + d24), price(q["q80_24"] + d24)))
        c72r = p72 + d72
        k72 = RANGE_STRETCH72.get(c, 1.0)
        lo72, hi72 = sorted((price(c72r + (q["q20_72"] - p72) * k72), price(c72r + (q["q80_72"] - p72) * k72)))
        fair, f72 = price(p24 + d24), price(c72r)
        tomorrow = price((p24 + d24) * TOMORROW_W)
        if post is not None:
            w = math.exp(SHOCK_WIDEN * max(0.0, 1 - post / (SHOCK_DAYS * 24)))
            lo24, lo72 = int(lo24 / w), int(lo72 / w)
            hi24, hi72 = int(round(hi24 * w)), int(round(hi72 * w))
            if not f["_settled"]:
                paused.setdefault(key, []).append(hid)
        rec = [fair, min(lo24, fair), max(hi24, fair), f72, min(lo72, f72), max(hi72, f72),
               round(c72r, 3), _why(c72), tomorrow]
        out.setdefault(key, {})[str(hid)] = rec
        # engine buy: the backtested rule
        low = int(round(math.exp(lmin))) if (lmin := _lmin_now(f, lx)) is not None else None
        if (low and low >= BUY_MIN_PRICE and c != "gear" and hid not in paused.get(key, ()) and f["_units24"] >= BUY_MIN_UNITS
                and f["_leave_day"] >= BUY_MIN_LEAVE):
            name = next((n for h, n in houses if h == hid), "")
            cut = cuts.get(name, 0.05)
            dep = (DEPOSIT["neutral"] if cut >= 0.1 else DEPOSIT["faction"]) * vend
            net = (fair * (1 - cut) - dep - low) / low
            safe = (lo24 * (1 - cut) - dep - low) / low >= 0
            if net >= BUY_MARGIN and (safe or c not in GRADE_A_ONLY):
                buys[str(hid)].append([int(key), low, fair, lo24, round(net, 3), "A" if safe else "B",
                                       int(round(f["_leave_day"]))])
    for h in buys:
        buys[h].sort(key=lambda r: -(r[2] - r[1]))
        buys[h] = buys[h][:BUY_MAX]
    return {"hour": now_hour, "features": feats, "labels": [LABELS.get(n, n) for n in feats],
            "fields": ["fair", "lo24", "hi24", "f72", "lo72", "hi72", "r72", "why72", "tomorrow"],
            "buyFields": ["item", "low", "fair", "lo24", "net", "grade", "leavePerDay"],
            "rule": {"margin": BUY_MARGIN, "minUnits": BUY_MIN_UNITS, "minLeavePerDay": BUY_MIN_LEAVE,
                     "minPrice": BUY_MIN_PRICE, "deposit": DEPOSIT, "gradeAOnly": list(GRADE_A_ONLY)},
            "bias": {"on": BIAS_ON, **({k: v for k, v in bias.items() if k in ("24", "72", "snaps")} if bias else {})},
            "items": out, "buys": buys,
            "shockFields": ["since", "dir", "why", "source", "pausedHouses"],
            "shocks": {k: v + [paused.get(k, [])] for k, v in shock.items() if k in out}}


def _lmin_now(f: dict, lx: float):
    g = f.get("min_gap")
    return None if g is None else lx + g


def fair_prices(eng: dict) -> dict:
    """{house id: {item id: fair price}} from engine.build's output, for crafting and other readers."""
    out = {}
    for key, per in (eng.get("items") or {}).items():
        for hid, rec in per.items():
            out.setdefault(int(hid), {})[int(key)] = rec[0]
    return out


# ---------------------------------------------------------------- bias self-correction
# engine_track.json keeps a daily snapshot of the raw forecasts (before any correction) for the
# most-listed items per house. Once a snapshot's day (or third day) has passed, its misses against
# where the price actually settled give the engine's recent bias per house, which build() takes off.

def track(prev: dict | None, raw: dict, now_hour: int) -> dict:
    """Add this run's raw forecasts (build's raw_out) as a snapshot when the last one is TRACK_EVERY hours
    old; drop old ones. {"snaps": [{"h": hour, "p": {hid: {item: [p24, p72, lx]}}}]}."""
    snaps = [s for s in (prev or {}).get("snaps") or () if s.get("h", 0) > now_hour - TRACK_KEEP]
    if raw and (not snaps or now_hour - max(s["h"] for s in snaps) >= TRACK_EVERY):
        per: dict[str, list] = {}
        for (key, hid), (p24, p72, lx, units) in raw.items():
            per.setdefault(str(hid), []).append((units, key, p24, p72, lx))
        snap = {"h": now_hour, "p": {}}
        for hid, rows in per.items():
            rows.sort(key=lambda r: -r[0])
            snap["p"][hid] = {k: [round(a, 3), round(b, 3), round(c, 3)] for _, k, a, b, c in rows[:TRACK_ITEMS]}
        snaps.append(snap)
    return {"snaps": snaps}


def _settle(entry: dict | None, a: int, b: int):
    """log of the median 10th-percentile price over hours a..b, or None with under 12 points."""
    v = sorted(p[4] for p in (entry or {}).get("h") or () if a <= p[0] <= b and len(p) > 4 and p[4])
    return math.log(v[len(v) // 2]) if len(v) >= 12 else None


def bias(trk: dict | None, history: dict, shards: int, now_hour: int) -> dict:
    """{"24": {hid: b}, "72": {hid: b}, "snaps": n}: mean over recent snapshots of the median
    (forecast - settled) per house, in log units, capped at +-BIAS_CAP. 0 without enough evidence."""
    out = {"24": {}, "72": {}, "snaps": 0}
    by = {"24": {}, "72": {}}
    used = set()
    for s in (trk or {}).get("snaps") or ():
        h0 = s["h"]
        for hz, a, b, i in (("24", 1, 24, 0), ("72", 49, 72, 1)):
            if h0 + b > now_hour or h0 < now_hour - BIAS_DAYS * 24 - b:
                continue
            for hid, items in s["p"].items():
                errs = []
                for key, rec in items.items():
                    sh = history.get(int(key) % shards) or history.get(str(int(key) % shards)) or {}
                    act = _settle((sh.get(key) or {}).get(hid), h0 + a, h0 + b)
                    if act is not None:
                        errs.append(rec[2] + rec[i] - act)
                if len(errs) >= BIAS_MIN_ITEMS:
                    by[hz].setdefault(hid, []).append(_median(errs))
                    used.add(h0)
    for hz in by:
        for hid, v in by[hz].items():
            if len(v) >= BIAS_MIN_SNAPS:
                out[hz][hid] = round(max(-BIAS_CAP, min(BIAS_CAP, sum(v) / len(v))), 4)
    out["snaps"] = len(used)
    return out
