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
"""

import re

# Blizzard item class names by id (Classic): Wowhead uses the same ids, with plural names.
CLASS_NAMES = {
    0: "Consumable", 1: "Container", 2: "Weapon", 3: "Gem", 4: "Armor", 5: "Reagent", 6: "Projectile",
    7: "Trade Goods", 8: "Item Enhancement", 9: "Recipe", 10: "Money", 11: "Quiver", 12: "Quest", 13: "Key",
    14: "Permanent", 15: "Miscellaneous", 16: "Glyph",
}
WOWHEAD_XML = "https://www.wowhead.com/classic/item={}&xml"
_TAG = r"<{0}\s+id=\"(-?\d+)\"\s*>\s*(?:<!\[CDATA\[(.*?)\]\]>|([^<]*))\s*</{0}>"


def from_blizzard(item: dict) -> tuple[str, str] | None:
    cls = (item.get("item_class") or {}).get("name") or ""
    sub = (item.get("item_subclass") or {}).get("name") or ""
    return (cls, sub) if cls else None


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
