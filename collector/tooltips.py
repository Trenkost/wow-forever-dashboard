"""In-game tooltip text for items, for the item window.

Source: Blizzard's Forever item endpoint (/data/wow/item/{id}, static-forever),
whose preview_item block carries the tooltip as display strings: binding,
armor, weapon damage, stats, spells (Use:/Equip:/Chance on hit:), required
level, classes and the flavour text. Items Blizzard has no record of get the
full tooltip from Umbral Market's documented, free tooltip API (credit in the
footer); for items Blizzard's API lacks, Umbral builds it from the Forever game
client and marks it as an estimate ("e": 1). Until then they show the item level
and required level from Umbral's item list.

tooltips.json maps item id -> {"l": [[kind, text], ...], "s": source, "e": 1 if estimated}.
Sources: b Blizzard, ut Umbral tooltip, u Umbral levels only, n none yet. Kinds:
  b  binding / unique         (white)
  t  slot and type            (white, two columns joined by a tab)
  s  armor, damage, stats     (white)
  sp spell effect             (green, like in game)
  r  requirements             (white)
  i  item level, durability   (grey)
  set item set name          (gold), then its pieces and bonuses (grey)
  f  flavour text             (gold, quoted)
"""
from __future__ import annotations

SOURCE_BLIZZARD = "b"
SOURCE_UMBRAL = "u"
SOURCE_UMBRAL_TIP = "ut"


def _disp(x) -> str:
    """display_string of a block, wherever Blizzard put it."""
    if isinstance(x, str):
        return x.strip()
    if not isinstance(x, dict):
        return ""
    for key in ("display_string",):
        if isinstance(x.get(key), str):
            return x[key].strip()
    d = x.get("display")
    if isinstance(d, dict) and isinstance(d.get("display_string"), str):
        return d["display_string"].strip()
    if isinstance(d, str):
        return d.strip()
    return ""


def from_blizzard(item: dict) -> list[list[str]]:
    """Tooltip lines from a Blizzard item response, in in-game order."""
    p = item.get("preview_item") or {}
    lines: list[list[str]] = []

    def add(kind: str, text) -> None:
        text = (text or "").strip() if isinstance(text, str) else ""
        if text and [kind, text] not in lines:
            lines.append([kind, text])

    add("b", (p.get("binding") or {}).get("name"))
    add("b", p.get("unique_equipped") if isinstance(p.get("unique_equipped"), str) else "")
    slot = (p.get("inventory_type") or item.get("inventory_type") or {}).get("name") or ""
    sub = (p.get("item_subclass") or {}).get("name") or ""
    if slot and slot.lower() not in ("non-equippable", "none"):
        add("t", f"{slot}\t{sub}" if sub and sub != slot else slot)
    add("s", _disp(p.get("armor")))
    weapon = p.get("weapon") or {}
    if weapon:
        dmg, spd = _disp(weapon.get("damage")), _disp(weapon.get("attack_speed"))
        add("s", f"{dmg}\t{spd}" if dmg and spd else dmg or spd)
        add("s", _disp(weapon.get("dps")))
    add("s", _disp(p.get("shield_block")))
    for st in p.get("stats") or []:  # primary stats, resistances; equip bonuses read green as in game
        add("sp" if st.get("is_equip_bonus") else "s", _disp(st))
    for so in p.get("sockets") or []:
        add("i", _disp(so) or (so.get("socket_type") or {}).get("name"))
    add("i", p.get("socket_bonus") if isinstance(p.get("socket_bonus"), str) else _disp(p.get("socket_bonus")))
    add("s", _disp(p.get("container_slots")))
    add("i", _disp(p.get("durability")))
    req = p.get("requirements") or {}
    add("r", _disp(req.get("playable_classes")))
    add("r", _disp(req.get("playable_races")))
    add("r", _disp(req.get("level")))
    add("r", _disp(req.get("skill")))
    add("r", _disp(req.get("reputation")))
    add("i", _disp(p.get("level")))
    for sp in p.get("spells") or []:
        add("sp", sp.get("description"))
    st = p.get("set") or {}
    set_name = _disp(st) or (st.get("item_set") or {}).get("name")
    if set_name:
        add("set", set_name)
        for piece in st.get("items") or []:
            add("i", "  " + ((piece.get("item") or {}).get("name") or ""))
        for eff in st.get("effects") or []:
            add("i", _disp(eff))
    # Older or thinner records: fall back to the top-level fields.
    if not any(k == "r" and "Level" in t for k, t in lines) and (item.get("required_level") or 0) > 1:
        add("r", f"Requires Level {item['required_level']}")
    if not any(k == "i" and t.startswith("Item Level") for k, t in lines) and item.get("level"):
        add("i", f"Item Level {item['level']}")
    flavour = p.get("description") or item.get("description")
    if isinstance(flavour, str) and flavour.strip():
        add("f", flavour)
    return lines


def from_umbral(payload_rows: dict[int, dict]) -> dict[int, list[list[str]]]:
    """Fallback lines (required level, item level) from Umbral rows {id: {"req": n, "ilvl": n}}."""
    out = {}
    for item_id, row in payload_rows.items():
        lines = []
        if (row.get("req") or 0) > 1:
            lines.append(["r", f"Requires Level {row['req']}"])
        if row.get("ilvl"):
            lines.append(["i", f"Item Level {row['ilvl']}"])
        if lines:
            out[item_id] = lines
    return out


def umbral_levels(payload: dict) -> dict[int, dict]:
    """{item id: {"req": n, "ilvl": n}} from one Umbral /items payload."""
    fields = payload.get("fields") or []
    if "id" not in fields:
        return {}
    i_id = fields.index("id")
    i_req = fields.index("req") if "req" in fields else None
    i_ilvl = fields.index("ilvl") if "ilvl" in fields else None
    if i_req is None and i_ilvl is None:
        return {}
    rows = payload.get("rows") or payload.get("items") or payload.get("data") or []
    out: dict[int, dict] = {}
    for row in rows:
        if isinstance(row, dict):
            row = [row.get(f) for f in fields]
        if not isinstance(row, list) or len(row) <= i_id:
            continue
        get = lambda i: row[i] if i is not None and i < len(row) and isinstance(row[i], int) else None
        try:
            out.setdefault(int(row[i_id]), {"req": get(i_req), "ilvl": get(i_ilvl)})
        except (TypeError, ValueError):
            continue
    return out


def from_umbral_tooltip(payload: dict) -> tuple[list[list[str]], bool]:
    """(lines, estimated) from Umbral's /item/{id}/tooltip answer.

    Umbral lines: t text, r right-hand text, c colour (y yellow, g green, gr grey,
    r red, b blue), k kind (sp spell, hr rule, money, desc flavour, set). The
    item name and sell price are left out: the item window shows both already.
    """
    lines: list[list[str]] = []
    for ln in payload.get("lines") or []:
        if not isinstance(ln, dict):
            continue
        text = str(ln.get("t") or "").strip()
        right = str(ln.get("r") or "").strip()
        k, c = ln.get("k"), ln.get("c")
        if not text or k in ("money", "hr"):
            continue
        if k == "desc":
            kind = "f"
            text = text.strip('"\u201c\u201d')
        elif k == "set":
            kind = "set"
        elif k == "sp" or c == "g":
            kind = "sp"
        elif text.startswith(("Item Level", "Durability")) or c == "gr":
            kind = "i"
        elif text.startswith(("Binds", "Unique", "Quest Item", "Soulbound")):
            kind = "b"
        elif text.startswith(("Requires", "Classes:", "Races:")) or c == "r":
            kind = "r"
        elif right and not any(ch.isdigit() for ch in text):
            kind = "t"  # slot and type, two columns
        else:
            kind = "s"
        if right:
            text = f"{text}\t{right}"
        if [kind, text] not in lines:
            lines.append([kind, text])
    return lines, payload.get("src") == "client"
