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

import json
import math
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

def series(entry: dict, now_hour: int, window: int = WINDOW):
    """Dense hourly lists ending at now_hour: smoothed log price lx, log lowest, log1p units, raw units."""
    start = now_hour - window + 1
    P = [None] * window
    MN = [None] * window
    Q = [None] * window
    for p in entry.get("h") or ():
        i = p[0] - start
        if 0 <= i < window:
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


def base_features(lx, lmin, lq, Qf) -> dict | None:
    t = len(lx) - 1
    if lx[t] is None:
        return None
    f = {}
    f["dev24"] = _sub(lx[t], _rmed(lx, t, 24, 12))
    med7 = _rmed(lx, t, 168, 72)
    f["dev7d"] = _sub(lx[t], med7)
    m, s = _rmean_std(lx, t, 168, 84)
    f["bb7d"] = (lx[t] - m) / (2 * s) if s and s > 1e-4 else None
    m, s = _rmean_std(lx, t, 20, 10)
    f["bb20h"] = (lx[t] - m) / (2 * s) if s and s > 1e-4 else None
    f["rsi_h"] = _rsi(lx)
    f["mom24"] = _sub(lx[t], lx[t - 24])
    f["mom72"] = _sub(lx[t], lx[t - 72])
    f["mom7d"] = _sub(med7, _rmed(lx, t - 72, 168, 72))
    f["min_gap"] = _sub(lmin[t], lx[t])
    f["supply"] = _sub(lq[t], _rmed(lq, t, 168, 72))
    f["supply24"] = _sub(lq[t], lq[t - 24])
    leave = [None] + [None if (Qf[i - 1] is None or Qf[i] is None) else max(0, Qf[i - 1] - Qf[i]) for i in range(1, len(Qf))]
    lv = _win(leave, t, 24)
    qv = _win(Qf, t, 24)
    qm = sum(qv) / len(qv) if len(qv) >= 12 else None
    f["turnover24"] = sum(lv) / qm if len(lv) >= 12 and qm else None
    f["lqty"] = lq[t]
    d = [None if (lx[i] is None or lx[i - 1] is None) else lx[i] - lx[i - 1] for i in range(1, len(lx))]
    dv = _win(d, len(d) - 1, 168)
    if len(dv) >= 72:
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


# ---------------------------------------------------------------- run

def build(history: dict, shards: int, houses: list, now_hour: int, items: dict, vendor: dict,
          cuts: dict, spec: set | None = None, model: dict | None = None) -> dict:
    """houses: [(hid, name)]. Returns engine.json: per item and house the forecasts, plus engine buys."""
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
                ser = series(e, now_hour)
                if not ser:
                    continue
                f = base_features(*ser)
                if f is None:
                    continue
                rows[(key, hid)] = f
                lxs.setdefault(key, {})[hid] = f["lprice"]
    # type-level moves per house, and cross-house gap
    cats = {}
    by = {}
    for (key, hid), f in rows.items():
        c = cats.get(key)
        if c is None:
            c = cats[key] = category(items.get(key), int(key), spec)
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
    buys = {str(h): [] for h in hids}
    for (key, hid), f in rows.items():
        info = items.get(key) or []
        c = cats[key]
        others = [v for h, v in lxs[key].items() if h != hid and v is not None]
        vend = vendor.get(key) or 0
        f["vs_vendor"] = max(-1.0, min(8.0, f["lprice"] - math.log(vend))) if vend > 0 else None
        f["xhouse"] = f["lprice"] - sum(others) / len(others) if others else None
        f["sec_mom24"] = sec[(hid, c)]["mom24"]
        f["sec_dev7d"] = sec[(hid, c)]["dev7d"]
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
        price = lambda r: int(round(math.exp(lx + r)))
        lo24, hi24 = sorted((price(q["q20_24"]), price(q["q80_24"])))
        lo72, hi72 = sorted((price(q["q20_72"]), price(q["q80_72"])))
        fair, f72 = price(p24), price(p72)
        rec = [fair, min(lo24, fair), max(hi24, fair), f72, min(lo72, f72), max(hi72, f72),
               round(p72, 3), _why(c72)]
        out.setdefault(key, {})[str(hid)] = rec
        # engine buy: the backtested rule
        low = int(round(math.exp(lmin))) if (lmin := _lmin_now(f, lx)) is not None else None
        if (low and low >= BUY_MIN_PRICE and c != "gear" and f["_units24"] >= BUY_MIN_UNITS
                and f["_leave_day"] >= BUY_MIN_LEAVE):
            name = next((n for h, n in houses if h == hid), "")
            cut = cuts.get(name, 0.05)
            dep = (DEPOSIT["neutral"] if cut >= 0.1 else DEPOSIT["faction"]) * vend
            net = (fair * (1 - cut) - dep - low) / low
            if net >= BUY_MARGIN:
                safe = (lo24 * (1 - cut) - dep - low) / low >= 0
                buys[str(hid)].append([int(key), low, fair, lo24, round(net, 3), "A" if safe else "B",
                                       int(round(f["_leave_day"]))])
    for h in buys:
        buys[h].sort(key=lambda r: -(r[2] - r[1]))
        buys[h] = buys[h][:BUY_MAX]
    return {"hour": now_hour, "features": feats, "labels": [LABELS.get(n, n) for n in feats],
            "fields": ["fair", "lo24", "hi24", "f72", "lo72", "hi72", "r72", "why72"],
            "buyFields": ["item", "low", "fair", "lo24", "net", "grade", "leavePerDay"],
            "rule": {"margin": BUY_MARGIN, "minUnits": BUY_MIN_UNITS, "minLeavePerDay": BUY_MIN_LEAVE,
                     "minPrice": BUY_MIN_PRICE, "deposit": DEPOSIT},
            "items": out, "buys": buys}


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
