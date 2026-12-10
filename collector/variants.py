"""Random-suffix gear ("Woven Pants of the Bear") tracked as its own items.

Forever gear auctions carry the rolled suffix as a single bonus id, e.g.
  {"id": 8212, "bonus_lists": [12722]}   -> Wild Leather Leggings of the Bear
(Horde, Dec 10 2026: 42k of 146k listings, 92 distinct bonus ids, up to 34
suffixes per base item.) Blizzard's item endpoint has no suffix data, so the
bonus id -> suffix name map comes from Umbral Market's per-item prices
("bkey" -> "sfx"), seeded below and topped up for ids we haven't seen.

A variant's key is "<item id>:<bonus id>". Its stats, velocity and listings
are computed exactly like an item's, from the same raw listings with the item
id replaced by that key, and stored in their own history shards
(vhistory/{base item id % SHARDS}.json) so nothing that reads the item
history (crafting, invest, heatmap, market totals) counts a listing twice.
"""

from __future__ import annotations

import json
import sys

UMBRAL_ITEM = "https://umbralmarket.com/api/forever/v1/item/{}?region={}"
MAX_NAME_CALLS = 5  # per run, only for bonus ids not yet named

# From Umbral Market, Dec 10 2026. Ids 129xx repeat 127xx names (a second roll table).
SUFFIX_NAMES = {
    12718: "of the Eagle", 12719: "of the Whale", 12720: "of the Owl", 12721: "of the Monkey",
    12722: "of the Bear", 12723: "of the Gorilla", 12724: "of the Falcon", 12725: "of the Boar",
    12726: "of the Wolf", 12727: "of the Tiger", 12728: "of Agility", 12729: "of Intellect",
    12730: "of Spirit", 12731: "of Stamina", 12732: "of Strength", 12733: "of Power",
    12734: "of Magic", 12735: "of Healing", 12736: "of Defense",
    12740: "of Arcane Protection", 12741: "of Fire Protection", 12742: "of Frost Protection",
    12743: "of Nature Protection", 12744: "of Shadow Protection", 12745: "of the Sorcerer",
    12746: "of the Elder", 12747: "of the Channeler", 12748: "of the Physician",
    12749: "of the Prophet", 12750: "of the Hierophant", 12751: "of the Bandit",
    12752: "of the Beast", 12753: "of the Champion", 12754: "of the Defender",
    12755: "of the Knight", 12756: "of Arcane Wrath", 12757: "of Fiery Wrath",
    12758: "of Frozen Wrath", 12759: "of Holy Wrath", 12760: "of Nature's Wrath",
    12761: "of Shadow Wrath",
    12905: "of the Sorcerer", 12906: "of the Sorcerer", 12907: "of the Elder", 12908: "of the Elder",
    12909: "of the Channeler", 12910: "of the Channeler", 12911: "of the Physician",
    12912: "of the Physician", 12913: "of the Prophet", 12914: "of the Prophet",
    12915: "of the Hierophant", 12916: "of the Hierophant", 12917: "of Magic", 12918: "of Magic",
    12919: "of Healing", 12920: "of Healing",
}

# Which stats a suffix adds. Amounts scale with the item's level, and the
# auction data doesn't carry them, so only the stat types are listed. Suffixes
# missing here (the three-stat ones) are shown by name only.
SUFFIX_STATS = {
    "of the Eagle": ["Stamina", "Intellect"], "of the Whale": ["Stamina", "Spirit"],
    "of the Owl": ["Intellect", "Spirit"], "of the Monkey": ["Agility", "Stamina"],
    "of the Bear": ["Strength", "Stamina"], "of the Gorilla": ["Strength", "Intellect"],
    "of the Falcon": ["Agility", "Intellect"], "of the Boar": ["Strength", "Spirit"],
    "of the Wolf": ["Agility", "Spirit"], "of the Tiger": ["Strength", "Agility"],
    "of Agility": ["Agility"], "of Intellect": ["Intellect"], "of Spirit": ["Spirit"],
    "of Stamina": ["Stamina"], "of Strength": ["Strength"], "of Power": ["Attack Power"],
    "of Magic": ["Spell damage and healing"], "of Healing": ["Healing"], "of Defense": ["Defense"],
    "of Arcane Protection": ["Arcane Resistance"], "of Fire Protection": ["Fire Resistance"],
    "of Frost Protection": ["Frost Resistance"], "of Nature Protection": ["Nature Resistance"],
    "of Shadow Protection": ["Shadow Resistance"], "of Arcane Wrath": ["Arcane spell damage"],
    "of Fiery Wrath": ["Fire spell damage"], "of Frozen Wrath": ["Frost spell damage"],
    "of Holy Wrath": ["Holy spell damage"], "of Nature's Wrath": ["Nature spell damage"],
    "of Shadow Wrath": ["Shadow spell damage"],
}


def variant_key(item: dict) -> str | None:
    """"<item id>:<bonus id>" for a listing carrying exactly one bonus id, else None."""
    bonus = item.get("bonus_lists") or []
    if len(bonus) != 1 or item.get("id") is None:
        return None
    return f"{int(item['id'])}:{int(bonus[0])}"


def base_id(key) -> int:
    return int(str(key).split(":")[0])


def variant_auctions(auctions: list[dict], known: set[int] | None = None) -> list[dict]:
    """Listings of gear that rolls suffixes, each with its item id replaced by the variant key.
    Suffixed listings key as "<item>:<bonus>"; listings of the same items without a suffix key
    as "<item>:0", so every listing of a suffix item belongs to exactly one variant. An item
    counts as suffix gear when it has a suffixed listing now or is in `known` (earlier runs),
    so a plain listing doesn't flip between keys hour to hour."""
    suffix_items = set(known or ())
    for a in auctions:
        if variant_key(a.get("item") or {}):
            suffix_items.add(int(a["item"]["id"]))
    out = []
    for a in auctions:
        item = a.get("item") or {}
        key = variant_key(item)
        if key is None and item.get("id") is not None and int(item["id"]) in suffix_items \
                and not item.get("bonus_lists"):
            key = f"{int(item['id'])}:0"
        if key:
            out.append({**a, "item": {"id": key}})
    return out


def known_items(published: dict | None) -> set[int]:
    """Base items with suffix variants in the published variants.json."""
    return {base_id(k) for k in ((published or {}).get("items") or {}) if not str(k).endswith(":0")}


def item_level(tip: dict | None) -> int | None:
    """Item level from an item's tooltip lines ("Item Level 50"), if there is one."""
    for kind, text in (tip or {}).get("l") or []:
        if kind == "i" and str(text).startswith("Item Level "):
            try:
                return int(str(text).split()[2])
            except (IndexError, ValueError):
                return None
    return None


def names_from_umbral(payload: dict) -> dict[int, str]:
    out = {}
    for p in payload.get("prices") or []:
        try:
            out.setdefault(int(p.get("bkey")), str(p.get("sfx") or "").strip())
        except (TypeError, ValueError):
            continue
    return {k: v for k, v in out.items() if v}


def refresh_names(names: dict[int, str], keys, region: str, http_get, user_agent: str,
                  max_calls: int = MAX_NAME_CALLS) -> int:
    """Fill names for bonus ids we see but can't name yet: one Umbral item lookup names
    every suffix that item has been listed with. Returns the number of names added."""
    carriers: dict[int, int] = {}
    for key in keys:
        item, bonus = (int(x) for x in str(key).split(":"))
        if bonus not in names:
            carriers.setdefault(bonus, item)
    added = calls = 0
    for bonus, item in carriers.items():
        if bonus in names:
            continue  # named by an earlier lookup this run
        if calls >= max_calls:
            break
        calls += 1
        try:
            body, _ = http_get(UMBRAL_ITEM.format(item, region), {"User-Agent": user_agent}, retries=1, timeout=30)
            found = names_from_umbral(json.loads(body))
        except Exception as e:  # a missing name is cosmetic: never stop the run
            print(f"Suffix names for item {item} failed: {e}", file=sys.stderr)
            continue
        for k, v in found.items():
            if k not in names:
                names[k] = v
                added += 1
    return added


def load_names(published: dict | None) -> dict[int, str]:
    names = dict(SUFFIX_NAMES)
    for k, v in ((published or {}).get("names") or {}).items():
        try:
            names.setdefault(int(k), v[0] if isinstance(v, list) else v)
        except ValueError:
            pass
    return names


def name_table(names: dict[int, str]) -> dict:
    """{bonus id: [suffix name, [stat names]]} for the site."""
    return {str(k): [v, SUFFIX_STATS.get(v, [])] for k, v in sorted(names.items())}
