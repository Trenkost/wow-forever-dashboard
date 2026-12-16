"""Recipes from Blizzard's profession API, and crafting profit per house.

Recipes come from the static-forever namespace (checked Dec 10 2026: 12
professions, one skill tier each, about 2,500 recipes):
  /data/wow/profession/index -> /profession/{id} -> /profession/{id}/skill-tier/{tier}
  -> /recipe/{id}: reagents [{reagent: {id, name}, quantity}], crafted_item {id, name},
     crafted_quantity {value}
Fetched incrementally (a capped number of calls per run) and re-walked weekly.

recipes.json (published, read back next run):
  {"fetched": unix, "walked": unix, "ids": {recipe_id: profession},
   "recipes": {recipe_id: [name, profession, product_id | null, makes, [[reagent_id, qty], ...]]},
   "names": {item_id: name},
   "products": {item_id: [binding_type | "", purchase_price]}}

crafting.json (computed every run):
  {"houses": [...], "professions": [...], "hour": h,
   "recipes": {recipe_id: [name, profession, product, makes, [[reagent, qty], ...]]},
   "calc": {house_id: {recipe_id: [cost, sell, profit, sold_per_day, make, make_profit, flags]}},
   "reagents": {house_id: {item: unit_cost}}}
  cost  = copper to buy one craft's reagents (vendor price or cheapest listings)
  sell  = copper received for one craft's products after the house cut
  make  = suggested crafts: up to one day of this house's sales of the product,
          fewer if buying more reagents walks up the order book until a craft stops paying
  flags = bit 1: a reagent has no price; bit 2: product not listed right now; bit 8: product priced at the
          pricing engine's fair price (else 1c under the lowest listing);
          bit 4: no sales data yet
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

REFRESH_DAYS = 7
SKIP_PROFESSIONS = {"Test Profession [DNT]"}
MAX_MAKE = 200

# Reagents sold by vendors. Blizzard gives every item a purchase price, so the API
# can't tell us which ones a vendor actually sells; this list covers the common ones.
VENDOR_REAGENTS = {
    2320, 2321, 4291, 8343, 14341,              # threads
    3371, 3372, 8925, 18256,                    # vials
    2880, 3466,                                 # flux
    2324, 2325, 2604, 4340, 4341, 4342, 6260, 6261, 10290,  # bleach and dyes
    2678, 2692, 3713, 4289,                     # spices, salt
    159, 1179, 2596,                            # drinks used in recipes
    4399, 4400,                                 # wooden and heavy stock
    3857, 4470, 4471,                           # coal, simple wood, flint and tinder
    6217, 10647, 10648, 11291, 17020, 17194,    # copper rod, ink, parchment, star wood, arcane powder
    5173, 8923, 8924, 2930, 3371,               # poison reagents
}


def needs_walk(book: dict, now: int) -> bool:
    return now - (book.get("walked") or 0) > REFRESH_DAYS * 86400


def walk(api, now: int) -> dict[str, str]:
    """All recipe ids by profession name."""
    ids: dict[str, str] = {}
    index, _ = api.get("/data/wow/profession/index", "static-forever")
    for p in index.get("professions") or []:
        pname = p.get("name") or ""
        if pname in SKIP_PROFESSIONS:
            continue
        prof, _ = api.get(f"/data/wow/profession/{p['id']}", "static-forever")
        for tier in prof.get("skill_tiers") or []:
            t, _ = api.get(f"/data/wow/profession/{p['id']}/skill-tier/{tier['id']}", "static-forever")
            for cat in t.get("categories") or []:
                for r in cat.get("recipes") or []:
                    if r.get("id") is not None:
                        ids[str(r["id"])] = pname
    return ids


def parse_recipe(data: dict, profession: str) -> tuple[list, dict[int, str]]:
    names: dict[int, str] = {}
    reagents = []
    for r in data.get("reagents") or []:
        rid = (r.get("reagent") or {}).get("id")
        if rid is None:
            continue
        names[rid] = (r.get("reagent") or {}).get("name") or ""
        reagents.append([int(rid), int(r.get("quantity") or 1)])
    product = data.get("crafted_item") or {}
    pid = product.get("id")
    if pid is not None:
        names[pid] = product.get("name") or ""
    makes = float((data.get("crafted_quantity") or {}).get("value") or 1)
    return [data.get("name") or "", profession, pid, makes, reagents], names


def refresh(api, book: dict, now: int, max_calls: int, http_error) -> dict:
    """Bring recipes.json up to date, spending at most max_calls detail requests."""
    book = {"fetched": book.get("fetched", 0), "walked": book.get("walked", 0),
            "ids": book.get("ids") or {}, "recipes": book.get("recipes") or {},
            "names": book.get("names") or {}, "products": book.get("products") or {},
            "skills": book.get("skills") or {}, "skillsAt": book.get("skillsAt", 0)}
    if needs_walk(book, now):
        try:
            ids = walk(api, now)
            if len(ids) >= 0.9 * len(book["ids"]):  # never shrink on a partial walk
                book["ids"] = ids
                book["walked"] = now
                # Re-fetch details on a walk so changed recipes are picked up.
                book["recipes"] = {k: v for k, v in book["recipes"].items() if k in ids}
                book["stale"] = list(book["recipes"].keys())
        except http_error as e:
            print(f"Recipe index walk failed: {e}")
    stale = book.pop("stale", None) or []
    todo = [rid for rid in book["ids"] if rid not in book["recipes"]] + stale
    todo = todo[:max_calls]

    def fetch(rid):
        try:
            data, _ = api.get(f"/data/wow/recipe/{rid}", "static-forever")
            return rid, data
        except http_error:
            return rid, None

    if todo:
        with ThreadPoolExecutor(8) as pool:
            for rid, data in pool.map(fetch, todo):
                if data is None:
                    continue
                rec, names = parse_recipe(data, book["ids"][rid])
                book["recipes"][rid] = rec
                for k, v in names.items():
                    if v:
                        book["names"][str(k)] = v
    calls = len(todo)

    # Binding and vendor price for products and vendor reagents.
    wanted = {str(r[2]) for r in book["recipes"].values() if r[2] is not None}
    wanted |= {str(i) for r in book["recipes"].values() for i, _ in r[4] if i in VENDOR_REAGENTS}
    missing = [i for i in sorted(wanted) if i not in book["products"]][: max(0, max_calls - calls)]

    def item(iid):
        try:
            data, _ = api.get(f"/data/wow/item/{iid}", "static-forever")
            return iid, [(data.get("binding") or {}).get("type") or "", int(data.get("purchase_price") or 0)]
        except http_error as e:
            return iid, ["", 0] if getattr(e, "status", 0) == 404 else None

    if missing:
        with ThreadPoolExecutor(8) as pool:
            for iid, info in pool.map(item, missing):
                if info is not None:
                    book["products"][iid] = info
    book["fetched"] = now
    print(f"Recipes: {len(book['recipes'])} of {len(book['ids'])} known; fetched {calls} recipes and {len(missing)} items this run.")
    return book


# --------------------------------------------------------------------------
# Skill levels (not in Blizzard's API): Umbral Market's free /recipes endpoint
# gives, per Blizzard recipe id, the skill needed to learn it ("skill"; null for
# trainer recipes) and the levels where it turns yellow and grey. Needs the
# "Data by Umbral Market" credit, which the site shows.
# --------------------------------------------------------------------------

UMBRAL_RECIPES = "https://umbralmarket.com/api/forever/v1/recipes"


def parse_skills(payload: dict) -> dict[str, list]:
    """{blizzard_recipe_id: [skill | None, yellow | None, grey | None]}, plus "p<product id>" keys
    as a fallback for recipes whose id doesn't match."""
    out: dict[str, list] = {}
    for r in payload.get("recipes") or []:
        lv = [r.get("skill"), r.get("yellow"), r.get("grey")]
        if all(v is None for v in lv):
            continue
        if r.get("recipe") is not None:
            out[str(r["recipe"])] = lv
        if r.get("product") is not None:
            out.setdefault(f"p{r['product']}", lv)
    return out


def refresh_skills(book: dict, now: int, http_get, user_agent: str) -> None:
    if book.get("skills") and now - (book.get("skillsAt") or 0) < REFRESH_DAYS * 86400:
        return
    import json
    try:
        body, _ = http_get(UMBRAL_RECIPES, {"User-Agent": user_agent}, retries=2, timeout=60)
        skills = parse_skills(json.loads(body))
    except Exception as e:  # optional data: never break the run
        print(f"Umbral Market recipe skills failed: {e}")
        return
    if skills:
        book["skills"] = skills
        book["skillsAt"] = now
        print(f"Recipe skill levels: {len(skills)} entries from Umbral Market.")


def skill_for(book: dict, rid: str, product) -> list | None:
    s = book.get("skills") or {}
    return s.get(rid) or (s.get(f"p{product}") if product is not None else None)


# --------------------------------------------------------------------------
# Profit
# --------------------------------------------------------------------------

def ladders(auctions: list[dict]) -> dict[int, list[list[int]]]:
    """{item: [[unit_price, units, listings], ...]} cheapest first, from raw listings."""
    by: dict[int, dict[int, list[int]]] = {}
    for a in auctions:
        item = (a.get("item") or {}).get("id")
        if item is None:
            continue
        qty = max(int(a.get("quantity") or 1), 1)
        if a.get("unit_price"):
            price = int(a["unit_price"])
        elif a.get("buyout"):
            price = int(round(a["buyout"] / qty))
        else:
            continue
        lvl = by.setdefault(item if isinstance(item, str) else int(item), {}).setdefault(price, [0, 0])
        lvl[0] += qty
        lvl[1] += 1
    return {item: [[p, u, n] for p, (u, n) in sorted(levels.items())] for item, levels in by.items()}


def buy_cost(ladder: list[list[int]] | None, units: int) -> int | None:
    """Copper to buy `units` from the cheapest listings, or None if not enough are listed."""
    if not ladder:
        return None
    cost = 0
    left = units
    for price, avail, _ in ladder:
        take = min(avail, left)
        cost += take * price
        left -= take
        if left <= 0:
            return cost
    return None


def reagent_cost(item: int, units: int, ladder, vendor: dict) -> int | None:
    if item in VENDOR_REAGENTS and vendor.get(item):
        return vendor[item] * units
    return buy_cost(ladder, units)


def calc_recipe(rec: list, book_ladders: dict, vendor: dict, cut: float, sold_per_day: float | None,
                bop: bool, fair: int | None = None) -> list | None:
    name, prof, product, makes, reagents = rec
    if product is None or bop or not reagents:
        return None
    flags = 0
    cost1 = 0
    for item, qty in reagents:
        c = reagent_cost(item, qty, book_ladders.get(item), vendor)
        if c is None:
            flags |= 1
        else:
            cost1 += c
    plad = book_ladders.get(product)
    if not plad:
        flags |= 2
        sale_unit = None
    elif fair:
        # The pricing engine's fair price: where the product settles over the next day (engine.py). Listing
        # there sold in about 12 hours in its backtest; the lowest listing can be a lone dip or a spike.
        sale_unit = fair
        flags |= 8
    else:
        sale_unit = max(plad[0][0] - 1, 1)   # undercut the lowest listing by 1 copper
    if sold_per_day is None:
        flags |= 4
    sell1 = int(sale_unit * makes * (1 - cut)) if sale_unit else None
    profit1 = sell1 - cost1 if (sell1 is not None and not flags & 1) else None

    make = make_profit = None
    if profit1 is not None and sold_per_day is not None:
        cap = min(MAX_MAKE, int(sold_per_day // makes))

        def cost_n(n: int) -> int | None:
            total = 0
            for item, qty in reagents:
                c = reagent_cost(item, qty * n, book_ladders.get(item), vendor)
                if c is None:
                    return None
                total += c
            return total

        def pays(n: int) -> bool:
            # The n-th craft still pays: reagents for it are buyable and cost less than it sells for.
            a, b = cost_n(n - 1), cost_n(n)
            return a is not None and b is not None and sell1 > b - a

        # Each extra craft buys higher up the order book, so "the n-th craft pays"
        # is true up to some n and false after: binary search for that n.
        lo, hi = 0, cap
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if pays(mid):
                lo = mid
            else:
                hi = mid - 1
        make = lo
        make_profit = make * sell1 - cost_n(make) if make else 0
    return [cost1, sell1, profit1, None if sold_per_day is None else round(sold_per_day, 1), make, make_profit, flags]


def build(book: dict, ladders_by_house: dict, sold_by_house: dict, cuts: dict, house_ids: list[int], hour: int,
          fair: dict | None = None) -> dict:
    """fair: {house: {item: engine fair price}} (engine.fair_prices); products sell there when given."""
    recipes = {rid: r for rid, r in book.get("recipes", {}).items() if r[2] is not None}
    products = book.get("products", {})
    vendor = {int(i): p[1] for i, p in products.items() if int(i) in VENDOR_REAGENTS and p[1]}
    calc = {}
    reagent_prices = {}
    for hid in house_ids:
        lad = ladders_by_house.get(hid)
        if lad is None:
            continue
        sold = sold_by_house.get(hid)
        out = {}
        for rid, rec in recipes.items():
            bop = (products.get(str(rec[2])) or [""])[0] == "ON_ACQUIRE"
            spd = None if sold is None else sold.get(rec[2], 0.0)
            row = calc_recipe(rec, lad, vendor, cuts.get(hid, 0.05), spd, bop, ((fair or {}).get(hid) or {}).get(rec[2]))
            if row:
                out[rid] = row
        calc[str(hid)] = out
        prices = {}
        for rec in recipes.values():
            for item, _ in rec[4]:
                c = reagent_cost(item, 1, lad.get(item), vendor)
                if c is not None:
                    prices[str(item)] = c
        reagent_prices[str(hid)] = prices
    profs = sorted({r[1] for r in recipes.values()})
    skills = {rid: skill_for(book, rid, r[2]) for rid, r in recipes.items()}
    return {"houses": house_ids, "hour": hour, "professions": profs, "recipes": recipes,
            "skills": {rid: s for rid, s in skills.items() if s},
            "names": {k: v for k, v in book.get("names", {}).items()},
            "vendor": sorted(VENDOR_REAGENTS), "calc": calc, "reagents": reagent_prices}


# --------------------------------------------------------------------------
# Order books for F5's Best Use view
# --------------------------------------------------------------------------

BOOK_LEVELS = 25  # cheapest price levels per item and house, as the item window's listings


def books(recipes: dict, ladders_by_house: dict, house_ids: list[int], hour: int) -> dict:
    """crafting-books.json: the cheapest listings of every recipe product and reagent, per house.

    {"houses": [ids], "hour": h, "items": {item: [[[unit_price, units], ...] | null per house]}}
    Best Use buys other materials up these books and sizes each product's market from the units
    listed near its lowest price. Loaded only when Best Use opens.
    """
    want = set()
    for rec in recipes.values():
        if rec[2] is not None:
            want.add(rec[2])
        want.update(i for i, _ in rec[4])
    items = {}
    for item in sorted(want, key=str):
        row = []
        for hid in house_ids:
            lad = (ladders_by_house.get(hid) or {}).get(item)
            row.append([[p, u] for p, u, _ in lad[:BOOK_LEVELS]] if lad else None)
        if any(row):
            items[str(item)] = row
    return {"houses": house_ids, "hour": hour, "items": items}
