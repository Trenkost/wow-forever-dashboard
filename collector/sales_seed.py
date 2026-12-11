"""Outside sales figures that stand in for our own velocity data until it has built up.

Our own sales come from diffing hourly snapshots (velocity.py), so a house needs a
few days of tracking before sold per day, sell-through, sale prices and gold traded
mean much. Until then the features that read sales use one of these, labelled by
source:

  "wa"   WoWAuctions.net, per house (Alliance and Horde only): units sold and expired
         over the last 7 days, from each item's public page. No API carries these, so
         only a few tracked items are fetched per run (WA_PER_RUN, a few seconds apart),
         each at most once a day. robots.txt allows these pages.
  "tsm"  TradeSkillMaster's US region figures as served by Umbral Market's free /items
         API (same call as the item-name fallback, one per house): sold per day (the
         average for one house), sale rate and average sale price. Needs the visible
         "Data by Umbral Market" credit, which is in the site footer.

Each item's history entry gets one seed row per house:
  "sd": [day, sold_per_day, through, expired_share, avg_sale, source(, tsm_region_sold)]
through / expired_share are fractions (None when unknown), avg_sale is copper (None
when unknown). A "wa" row is kept for up to WA_KEEP_DAYS and wins over "tsm".

A "tsm" row's sold per day is split between houses by our own observed sales
(split_tsm), since TSM's figure is the same for every house; the region figure is
then kept in a 7th field.

Once a house has OWN_MIN_HOURS of diffed snapshots in the last 7 days, our own
numbers take over everywhere (see effective()).
"""

from __future__ import annotations

import json
import re
import time

OWN_MIN_HOURS = 72          # hours of our own tracking (last 7 days) before seeds stop being used
WA_PER_RUN = 25             # WoWAuctions pages per hourly run
WA_DELAY = 3.0              # seconds between WoWAuctions requests
WA_KEEP_DAYS = 2
WA_BASE = "https://www.wowauctions.net/auctionHouse/forever-{region}/{realm}/{faction}/item-{item}"
WA_REALMS = {1: "pvp-forever", 2: "pve-forever", 3: "rp-forever", 15: "rppvp-forever"}
WA_FACTIONS = {"Alliance": "alliance", "Horde": "horde"}  # no Blackwater pages

NEXT_DATA = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)


# --------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------

def tsm_rows(payload: dict) -> dict[int, list]:
    """Umbral /items -> {item: [sold_per_day, sale_rate, avg_sale]} (plain items only)."""
    fields = payload.get("fields") or []
    need = ("id", "bkey", "sold_per_day", "sale_rate", "avg_sale")
    if not all(f in fields for f in need):
        return {}
    i_id, i_b, i_s, i_r, i_a = (fields.index(f) for f in need)
    out = {}
    for row in payload.get("rows") or []:
        if not isinstance(row, list) or len(row) <= max(i_id, i_b, i_s, i_r, i_a) or row[i_b]:
            continue
        spd, rate, avg = row[i_s], row[i_r], row[i_a]
        if spd is None and rate is None:
            continue
        out[int(row[i_id])] = [spd, rate, avg]
    return out


def wa_sales(html: str) -> dict | None:
    """WoWAuctions item page -> {"sold": units/7d, "expired": units/7d, "spd": units/day,
    "through": 0..1, "mkt": copper} or None when the page has no sales block."""
    m = NEXT_DATA.search(html)
    if not m:
        return None
    try:
        props = json.loads(m.group(1))["props"]["pageProps"]
    except (ValueError, KeyError):
        return None
    row = ((props.get("v2") or {}).get("row")) or {}
    s = row.get("sales_7d")
    if not isinstance(s, dict) or s.get("sold_units") is None:
        return None
    sold, expired = float(s.get("sold_units") or 0), float(s.get("expired_units") or 0)
    spd = s.get("sold_per_day")
    through = s.get("sell_through_pct")
    return {
        "sold": sold, "expired": expired,
        "spd": float(spd) if spd is not None else sold / 7,
        "through": float(through) / 100 if through is not None else (sold / (sold + expired) if sold + expired else None),
        "mkt": row.get("market_value"),
    }


# --------------------------------------------------------------------------
# Seed rows
# --------------------------------------------------------------------------

def seed_row(entry: dict) -> list | None:
    return entry.get("sd")


def set_tsm(history: dict, shards: int, hid: int, rows: dict[int, list], today: int) -> int:
    """Store TSM figures as each item's seed for this house, unless a fresh "wa" row is there."""
    n = 0
    for item_id, (spd, rate, avg) in rows.items():
        entry = history[item_id % shards].get(str(item_id))
        if entry is None:
            continue  # never listed here: nothing on the site reads it
        e = entry.setdefault(str(hid), {})
        old = e.get("sd")
        if old and old[5] == "wa" and old[0] > today - WA_KEEP_DAYS:
            continue
        e["sd"] = [today, round(float(spd or 0), 2), None if rate is None else round(float(rate), 3),
                   None, None if avg is None else int(avg), "tsm"]
        n += 1
    return n


def set_wa(entry: dict, sales: dict, tsm_avg: int | None, today: int) -> None:
    gone = sales["sold"] + sales["expired"]
    entry["sd"] = [today, round(sales["spd"], 2),
                   None if sales["through"] is None else round(sales["through"], 3),
                   round(sales["expired"] / gone, 3) if gone else None,
                   tsm_avg if tsm_avg else sales.get("mkt"), "wa"]


def wa_due(history: dict, shards: int, hid: int, candidates: list[int], today: int, limit: int) -> list[int]:
    """Tracked items whose WoWAuctions row for this house is missing or from an earlier day."""
    out = []
    for item_id in candidates:
        e = (history[item_id % shards].get(str(item_id)) or {}).get(str(hid)) or {}
        sd = e.get("sd")
        if sd and sd[5] == "wa" and sd[0] >= today:
            continue
        if e.get("wa_try", -1) >= today:
            continue  # tried today and the page had no sales
        out.append(item_id)
        if len(out) >= limit:
            break
    return out


SPLIT_MIN_UNITS = 10   # own sales (all houses, 7 days) needed before a TSM figure is split by house
SPLIT_DAYS = 7


def split_tsm(history: dict, house_ids: list[int], today: int) -> int:
    """Give each house its own share of a TSM figure, in place. Returns items split.

    TSM's US numbers are one figure for the whole region (the average for one house),
    so as stored every house gets the same sold per day: Blackwater looks as busy as
    Horde. Our own hourly diffs, though short, are per house. Once they hold
    SPLIT_MIN_UNITS sales of an item across the houses, a house's TSM figure becomes
        TSM x number of houses x this house's share of our own sales
    The untouched TSM figure is kept as a 7th field (sd[6]), so this can rerun every
    hour without compounding; a split row is recognisable by that field.
    """
    n = 0
    for shard in history.values():
        for entry in shard.values():
            rows = {h: (entry.get(str(h)) or {}).get("sd") for h in house_ids}
            tsm = {h: sd for h, sd in rows.items() if sd and sd[5] == "tsm"}
            if not tsm:
                continue
            own = {h: sum(r[1] for r in (entry.get(str(h)) or {}).get("v") or [] if r[0] > today - SPLIT_DAYS)
                   for h in house_ids}
            total = sum(own.values())
            for h, sd in tsm.items():
                raw = sd[6] if len(sd) > 6 else sd[1]
                if total >= SPLIT_MIN_UNITS:
                    sd[1:] = [round(raw * len(house_ids) * own[h] / total, 2)] + sd[2:6] + [raw]
                else:
                    sd[1:] = [raw] + sd[2:6]
            if total >= SPLIT_MIN_UNITS:
                n += 1
    return n


def effective(entry: dict | None, own_hours: int, today: int) -> list | None:
    """The seed row to use for one item and house, or None when our own data should be used."""
    if own_hours >= OWN_MIN_HOURS or not entry:
        return None
    sd = entry.get("sd")
    if not sd or sd[0] < today - 3:
        return None
    return sd


# --------------------------------------------------------------------------
# Fetching (network; called from collect.py)
# --------------------------------------------------------------------------

def refresh(history: dict, shards: int, houses: list[tuple[int, str]], umbral_payloads: dict[int, dict],
            candidates: list[int], region: str, ruleset: int, today: int, http_get, user_agent: str,
            own_hours: dict[int, int], log=print, sleep=time.sleep) -> None:
    """Update seed rows in `history` in place. Houses with enough of our own data are skipped."""
    for hid, name in houses:
        if own_hours.get(hid, 0) >= OWN_MIN_HOURS:
            continue
        payload = umbral_payloads.get(hid)
        tsm = tsm_rows(payload) if payload else {}
        if tsm:
            log(f"Sales seed: TSM figures for {set_tsm(history, shards, hid, tsm, today):,} items in house {hid}.")
        faction = WA_FACTIONS.get(name)
        realm = WA_REALMS.get(ruleset)
        if not faction or not realm:
            continue
        due = wa_due(history, shards, hid, candidates, today, WA_PER_RUN)
        got = 0
        for i, item_id in enumerate(due):
            if i:
                sleep(WA_DELAY)
            url = WA_BASE.format(region=region, realm=f"{realm}-{region}", faction=faction, item=item_id)
            try:
                body, _ = http_get(url, {"User-Agent": user_agent, "Accept": "text/html"}, retries=1, timeout=30)
            except Exception as e:
                log(f"Sales seed: WoWAuctions {item_id} in house {hid} failed ({e}); stopping for this run.")
                break
            sales = wa_sales(body.decode("utf-8", "replace"))
            e = history[item_id % shards].setdefault(str(item_id), {}).setdefault(str(hid), {})
            if not sales:
                e["wa_try"] = today
                continue
            e.pop("wa_try", None)
            set_wa(e, sales, (tsm.get(item_id) or [None, None, None])[2], today)
            got += 1
        if due:
            log(f"Sales seed: WoWAuctions sales for {got} of {len(due)} tracked items in house {hid}.")
