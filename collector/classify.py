"""Item class and subclass for items Blizzard's Forever item data doesn't have.

Many items listed on WoW Forever are missing from Blizzard's "static-forever" item data, so the
dashboard names them from Umbral Market's lists, which carry no category. Those items used to
land in one "Other" sector. Two sources fill the category:

1. Blizzard's item data: Forever's own again (items added since the first lookup missed them),
   then Classic Era's ("static-classic1x"), with the same item_class and item_subclass
   (Weapon › Sword, Miscellaneous › Junk, ...).
2. Wowhead's Classic item XML (<class id=..>, <subclass id=..>), for items Blizzard has in neither
   (Wowhead refuses GitHub's runners today, so this rarely adds any).
   Class names are mapped to Blizzard's by class id so sectors don't split by spelling.

Before both: Umbral Market's item lists do carry the class and subclass as ids ("cls", "sub"), which
from_ids turns into Blizzard's names. Forever-only items (ids above 200000) are in neither Blizzard
nor Wowhead, so this is the only source for them: 292 items had no category on Dec 11 2026.
"""

import re

# Blizzard item class names by id (Classic): Wowhead uses the same ids, with plural names.
CLASS_NAMES = {
    0: "Consumable", 1: "Container", 2: "Weapon", 3: "Gem", 4: "Armor", 5: "Reagent", 6: "Projectile",
    7: "Trade Goods", 8: "Item Enhancement", 9: "Recipe", 10: "Money", 11: "Quiver", 12: "Quest", 13: "Key",
    14: "Permanent", 15: "Miscellaneous", 16: "Glyph",
}
# Subclass names by (class id, subclass id), spelled as Blizzard's Classic item data spells them, so
# items named from Umbral Market's lists (which carry these ids as "cls" and "sub") join the same
# sectors as items Blizzard names. Built from every item that has both, Dec 11 2026: each id pair
# mapped to one Blizzard name. Blizzard names one- and two-handed axes, maces and swords alike.
SUBCLASS_NAMES = {
    (0, 0): "Explosives", (0, 1): "Potions", (0, 2): "Elixirs", (0, 3): "Flasks", (0, 4): "Scrolls",
    (0, 5): "Food & Drink", (0, 6): "Permanent", (0, 7): "Bandages", (0, 8): "Other", (0, 14): "Device",
    (1, 0): "Bag", (1, 1): "Soul Bag", (1, 2): "Herb Bag", (1, 3): "Enchanting Bag", (1, 11): "Reagent Bag",
    (2, 0): "Axe", (2, 1): "Axe", (2, 2): "Bow", (2, 3): "Gun", (2, 4): "Mace", (2, 5): "Mace",
    (2, 6): "Polearm", (2, 7): "Sword", (2, 8): "Sword", (2, 10): "Staff", (2, 13): "Fist Weapon",
    (2, 14): "Miscellaneous", (2, 15): "Dagger", (2, 16): "Thrown", (2, 18): "Crossbow", (2, 19): "Wand",
    (2, 20): "Fishing Pole",
    (4, 0): "Miscellaneous", (4, 1): "Cloth", (4, 2): "Leather", (4, 3): "Mail", (4, 4): "Plate",
    (4, 6): "Shield", (4, 7): "Libram", (4, 8): "Idol", (4, 9): "Totem",
    (5, 0): "Reagent", (6, 2): "Arrow", (6, 3): "Bullet",
    (7, 1): "Parts", (7, 5): "Cloth", (7, 6): "Leather", (7, 7): "Metal & Stone", (7, 8): "Cooking",
    (7, 9): "Herb", (7, 10): "Elemental", (7, 11): "Other", (7, 12): "Enchanting",
    (9, 0): "Book", (9, 1): "Leatherworking", (9, 2): "Tailoring", (9, 3): "Engineering",
    (9, 4): "Blacksmithing", (9, 5): "Cooking", (9, 6): "Alchemy", (9, 7): "First Aid",
    (9, 8): "Enchanting", (9, 9): "Fishing",
    (11, 2): "Quiver", (11, 3): "Ammo Pouch", (12, 0): "Quest", (13, 0): "Key",
    (15, 0): "Junk", (15, 1): "Reagent", (15, 2): "Pet", (15, 3): "Holiday", (15, 4): "Other",
}
WOWHEAD_XML = "https://www.wowhead.com/classic/item={}&xml"
_TAG = r"<{0}\s+id=\"(-?\d+)\"\s*>\s*(?:<!\[CDATA\[(.*?)\]\]>|([^<]*))\s*</{0}>"


def from_blizzard(item: dict) -> tuple[str, str] | None:
    cls = (item.get("item_class") or {}).get("name") or ""
    sub = (item.get("item_subclass") or {}).get("name") or ""
    return (cls, sub) if cls else None


def from_ids(cls, sub) -> tuple[str, str] | None:
    """(class, subclass) names from numeric ids (Umbral Market's "cls" and "sub"), or None.
    An unknown subclass id keeps the class with an empty subclass."""
    if not isinstance(cls, int) or cls not in CLASS_NAMES:
        return None
    return CLASS_NAMES[cls], SUBCLASS_NAMES.get((cls, sub), "") if isinstance(sub, int) else ""


def from_wowhead_xml(text: str) -> tuple[str, str] | None:
    m = re.search(_TAG.format("class"), text, re.S)
    if not m:
        return None
    cid = int(m.group(1))
    cls = CLASS_NAMES.get(cid) or (m.group(2) or m.group(3) or "").strip()
    s = re.search(_TAG.format("subclass"), text, re.S)
    sub = (s.group(2) or s.group(3) or "").strip() if s else ""
    return (cls, sub) if cls else None


def lookup(item_id: int, blizzard_get, http_get) -> tuple[tuple[str, str] | None, str]:
    """(class, subclass) and its source ("b" Blizzard, "w" Wowhead), or (None, "")."""
    try:
        item = blizzard_get(item_id)
        got = from_blizzard(item) if item else None
        if got:
            return got, "b"
    except Exception:
        pass
    try:
        body, _ = http_get(WOWHEAD_XML.format(item_id), timeout=30)
        got = from_wowhead_xml(body.decode("utf-8", "replace"))
        if got:
            return got, "w"
    except Exception:
        pass
    return None, ""
