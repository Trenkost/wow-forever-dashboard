"""How long faction gaps last: past runs of hours when a route made a profit, per item and route.

The F3 Faction gaps tab shows gaps open right now. This looks back over the stored history for
how long each one has been open, how long it usually lasts and how often it comes back, so you can
skip gaps that close before you can cross over.

A route (buy house -> sell house) is "open" at an hour when the sell house's price after its cut is
above the buy house's lowest buyout, the same test as F3. "Sell at" has two settings, so both are
kept: index 0 sells at the sell house's lowest buyout, index 1 at its market value.

Hours count only when both houses were scanned (an hour a house wasn't scanned is skipped, not
counted as closed). An item with no listing in either house at a scanned hour is closed there:
there's nothing to buy, or nothing to price the sale against.

A run of open hours is an episode. It lasts from its first open scan to the first closed scan
(still open: to the last scan, plus one hour). An episode already open at the first scan we have
started earlier than we can see, so it is marked "at least" and kept out of the typical length.

Days: days with any open hour, from hourly scans, plus the daily points (rolled-up hours, and the
Umbral Market backfill before our own tracking), over the last DAYS days.

gap_history.json:
  {"hour": last scan, "from": {house: first scanned hour}, "hours": {house: scanned hours},
   "days": DAYS,
   "items": {key: {"<buy>-<sell>": [low, mkt]}}}
  low / mkt = [open_since, at_least, closed, typical, longest, hours_open, hours_seen,
               days_open, days_seen, episodes]
    open_since  hour the current episode started, or None when closed now
    at_least    1 when open_since is the first scan we have (it may have opened earlier)
    closed      episodes seen to close (not counting "at least" ones)
    typical     median length of those, in hours (None until one has closed)
    longest     longest episode in hours, any kind
    episodes    up to MAX_EPISODES latest [start hour, hours, flags]: flags 1 = still open,
                2 = at least (open at the first scan)
Only routes with at least one open hour or day are kept.
"""
from statistics import median

DAYS = 30
MAX_EPISODES = 12


def can_trade(a: str, b: str) -> bool:
    return a != b and "Blackwater" in (a, b)


def scanned_hours(history: dict, house_ids: list[int]) -> dict[int, list[int]]:
    """Hours each house was scanned: every hour any item has a point for it."""
    seen = {h: set() for h in house_ids}
    for shard in history.values():
        for entry in shard.values():
            for hid in house_ids:
                for p in (entry.get(str(hid)) or {}).get("h") or ():
                    seen[hid].add(p[0])
    return {h: sorted(s) for h, s in seen.items()}


def episodes(hours: list[int], is_open: dict[int, bool], last: int) -> list[list[int]]:
    """[[start, length, flags]] from the scanned hours in order (see module doc)."""
    out, start = [], None
    for i, h in enumerate(hours):
        if is_open.get(h):
            if start is None:
                start = h
                flags = 2 if i == 0 else 0
        elif start is not None:
            out.append([start, h - start, flags])
            start = None
    if start is not None:
        out.append([start, last - start + 1, flags | 1])
    return out


def route_summary(hours: list[int], open_h: dict[int, bool], day_open: dict[int, bool]) -> list | None:
    if not any(open_h.values()) and not any(day_open.values()):
        return None
    eps = episodes(hours, open_h, hours[-1]) if hours else []
    cur = eps[-1] if eps and eps[-1][2] & 1 else None
    closed = [e[1] for e in eps if not e[2]]
    return [cur[0] if cur else None, 1 if cur and cur[2] & 2 else 0, len(closed),
            round(median(closed), 1) if closed else None, max((e[1] for e in eps), default=0),
            sum(1 for h in hours if open_h.get(h)), len(hours),
            sum(1 for v in day_open.values() if v), len(day_open), eps[-MAX_EPISODES:]]


def _route(b: dict, s: dict, hb: list[int], hs_set: set, cut: float, today: int, at: int, keep_from: int):
    """One item, route and Sell at index (1 = lowest buyout column, 2 = market value column)."""
    bh = {p[0]: p for p in b.get("h") or ()}
    sh = {p[0]: p for p in s.get("h") or ()}
    hours = [h for h in hb if h in hs_set and h >= keep_from]
    open_h = {}
    for h in hours:
        pb, ps = bh.get(h), sh.get(h)
        open_h[h] = bool(pb and ps and pb[1] > 0 and ps[at] * (1 - cut) > pb[1])
    day_open: dict[int, bool] = {}
    bd = {p[0]: p for p in b.get("d") or ()}
    for p in s.get("d") or ():
        q = bd.get(p[0])
        if q and today - DAYS < p[0] <= today and q[1] > 0:
            day_open[p[0]] = day_open.get(p[0], False) or p[at] * (1 - cut) > q[1]
    for h in hours:
        d = h // 24
        if today - DAYS < d <= today:
            day_open[d] = day_open.get(d, False) or open_h[h]
    return route_summary(hours, open_h, day_open)


def build_into(items: dict, history: dict, houses: list[tuple[int, str]], cuts: dict, hours: dict,
               now_hour: int, keep_from: int = 0) -> None:
    today = now_hour // 24
    sets = {h: set(v) for h, v in hours.items()}
    routes = [(b, s) for b, bn in houses for s, sn in houses if can_trade(bn, sn)]
    for shard in history.values():
        for key, entry in shard.items():
            for b, s in routes:
                eb, es = entry.get(str(b)), entry.get(str(s))
                if not eb or not es:
                    continue
                pair = [_route(eb, es, hours.get(b, []), sets.get(s, set()), cuts.get(s, 0.05), today, at, keep_from)
                        for at in (1, 2)]
                if any(pair):
                    items.setdefault(str(key), {})[f"{b}-{s}"] = pair


def build(history: dict, vhistory: dict | None, houses: list[tuple[int, str]], cuts: dict,
          now_hour: int, variant_keep_hours: int = 48) -> dict:
    """history / vhistory: {shard: {key: {house id: {"h": [[hour, min, market, units]], "d": [...]}}}}."""
    house_ids = [h for h, _ in houses]
    hours = scanned_hours(history, house_ids)
    items: dict = {}
    build_into(items, history, houses, cuts, hours, now_hour)
    if vhistory:  # suffix variants keep hourly points for variant_keep_hours only
        build_into(items, vhistory, houses, cuts, hours, now_hour, now_hour - variant_keep_hours + 1)
    return {"hour": now_hour, "from": {str(h): (v[0] if v else None) for h, v in hours.items()},
            "hours": {str(h): len(v) for h, v in hours.items()}, "days": DAYS, "items": items}
