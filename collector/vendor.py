"""Vendor sell prices, for auction deposits.

A listing's deposit is a share of the item's vendor sell price and is lost when the
listing expires or is cancelled, so an item that needs several listings to sell costs
that much more to flip (invest.dips). Blizzard's API has the price but the collector
has fetched most items already, and about 6,500 listed items aren't in it at all, so
prices come from Umbral Market's tooltip API (the "Sell Price" money line), which covers
both. Credit in the footer.

vendor.json maps item id -> copper (0 = no sell price). It is carried forward from the
live site and topped up each run, most-listed items first; vendor_seed.json next to this
file holds 1,131 prices fetched on Dec 11 2026 so the first run has them.
"""
from __future__ import annotations

import json
from pathlib import Path

SEED_PATH = Path(__file__).with_name("vendor_seed.json")


def from_tooltip(payload: dict) -> int | None:
    """Copper from Umbral's /item/{id}/tooltip answer: the money line, else 0 (no sell price)."""
    if not isinstance(payload, dict) or not isinstance(payload.get("lines"), list):
        return None
    for ln in payload["lines"]:
        if isinstance(ln, dict) and ln.get("k") == "money":
            try:
                return int(ln.get("m") or 0)
            except (TypeError, ValueError):
                return None
    return 0


def with_seed(prev: dict | None, seed_path: Path = SEED_PATH) -> dict:
    out = {}
    try:
        out.update(json.loads(seed_path.read_text()))
    except (OSError, ValueError):
        pass
    out.update(prev or {})
    return out


def todo(prices: dict, latest_items: dict, limit: int) -> list[int]:
    """Items without a price, most units listed first (the ones worth trading)."""
    units = []
    for k, per in latest_items.items():
        if k.isdigit() and k not in prices:
            units.append((sum(p[3] for p in per if p), int(k)))
    units.sort(reverse=True)
    return [i for _, i in units[:limit]]


def fill(prices: dict, ids: list[int], fetch, sleep, delay: float) -> int:
    """fetch(item_id) -> parsed tooltip payload; raises to stop the batch. Returns prices added."""
    got = 0
    for n, i in enumerate(ids):
        if n:
            sleep(delay)
        p = from_tooltip(fetch(i))
        if p is not None:
            prices[str(i)] = p
            got += 1
    return got
