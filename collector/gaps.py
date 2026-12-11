"""Listings to buy for faction gaps: the cheap end of each house's listings, per item.

The F4 Faction gaps tab works out how many units to buy in the source house: it walks these
price levels from the cheapest up while each still sells at a profit in a house it can trade
with (market value there after that house's cut), then caps the total by what the sell house
can take. Only the levels that could profit somewhere are kept, so the file stays small.

Horde and Alliance can't trade with each other: every route runs through neutral Blackwater.
Suffix gear is keyed per variant ("<item>:<bonus>"), like the rest of the site.
"""

MAX_LEVELS = 30    # price levels kept per item and house


def can_trade(a: str, b: str) -> bool:
    return a != b and "Blackwater" in (a, b)


def build(ladders_by_house: dict, stats_by_house: dict, names: dict, cuts: dict,
          house_ids: list, hour: int) -> dict:
    """{houses, hour, items: {key: {house id: [[unit price, units], ...]}}} cheapest first.

    ladders_by_house: {hid: {key: [[price, units, listings], ...]}} (crafting.ladders)
    stats_by_house:   {hid: {key: [min, market, ...]}} (item_stats after blend_market)
    """
    items: dict = {}
    for b, lad in ladders_by_house.items():
        sells = [s for s in ladders_by_house if can_trade(names.get(b, ""), names.get(s, ""))]
        for key, levels in lad.items():
            limit = 0
            for s in sells:
                st = (stats_by_house.get(s) or {}).get(key)
                if st and st[1]:
                    limit = max(limit, st[1] * (1 - cuts.get(s, 0.05)))
            keep = [[p, u] for p, u, *_ in levels if p < limit][:MAX_LEVELS]
            if keep:
                items.setdefault(str(key), {})[str(b)] = keep
    return {"houses": house_ids, "hour": hour, "items": items}
