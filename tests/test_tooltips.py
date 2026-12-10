import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collector"))
import tooltips as t

ITEM = {
    "id": 13468, "name": "Black Lotus", "level": 60, "required_level": 0, "description": "",
    "inventory_type": {"type": "NON_EQUIP", "name": "Non-equippable"},
    "preview_item": {
        "binding": None, "item_subclass": {"name": "Herb"},
        "spells": [], "level": {"value": 60, "display_string": "Item Level 60"},
        "description": "",
    },
}
SWORD = {
    "id": 19019, "name": "Thunderfury", "level": 80, "required_level": 60,
    "preview_item": {
        "binding": {"type": "ON_ACQUIRE", "name": "Binds when picked up"},
        "unique_equipped": "Unique",
        "inventory_type": {"name": "One-Hand"}, "item_subclass": {"name": "Sword"},
        "weapon": {"damage": {"display_string": "44 - 115 Damage"}, "attack_speed": {"display_string": "Speed 1.90"},
                   "dps": {"display_string": "(41.8 damage per second)"}},
        "stats": [{"type": {"type": "AGILITY"}, "value": 5, "display": {"display_string": "+5 Agility"}},
                  {"type": {"type": "FIRE_RESISTANCE"}, "value": 10, "display": {"display_string": "+10 Fire Resistance"}}],
        "durability": {"display_string": "Durability 125 / 125"},
        "sockets": [{"socket_type": {"type": "RED", "name": "Red Socket"}}],
        "set": {"item_set": {"name": "Storm Set"}, "display_string": "Storm Set (0/2)",
                "items": [{"item": {"name": "Thunderfury"}}, {"item": {"name": "Storm Cloak"}}],
                "effects": [{"display_string": "(2) Set: +10 Nature Resistance.", "required_count": 2}]},
        "requirements": {"level": {"value": 60, "display_string": "Requires Level 60"}},
        "spells": [{"spell": {"id": 21992}, "description": "Chance on hit: Blasts your enemy with lightning."}],
        "description": "The legendary blade.",
    },
}


class FromBlizzard(unittest.TestCase):
    def test_weapon_lines_in_order(self):
        lines = t.from_blizzard(SWORD)
        self.assertEqual(lines[0], ["b", "Binds when picked up"])
        self.assertIn(["t", "One-Hand\tSword"], lines)
        self.assertIn(["s", "44 - 115 Damage\tSpeed 1.90"], lines)
        self.assertIn(["s", "+5 Agility"], lines)
        self.assertIn(["s", "+10 Fire Resistance"], lines)
        self.assertIn(["r", "Requires Level 60"], lines)
        self.assertIn(["sp", "Chance on hit: Blasts your enemy with lightning."], lines)
        self.assertEqual(lines[-1], ["f", "The legendary blade."])
        self.assertIn(["i", "Red Socket"], lines)
        self.assertIn(["set", "Storm Set (0/2)"], lines)
        self.assertIn(["i", "(2) Set: +10 Nature Resistance."], lines)
        self.assertEqual(sum(1 for k, x in lines if "Requires Level" in x), 1)  # no duplicate from top level

    def test_trade_good_is_short_and_skips_non_equippable(self):
        lines = t.from_blizzard(ITEM)
        self.assertEqual(lines, [["i", "Item Level 60"]])

    def test_empty_record(self):
        self.assertEqual(t.from_blizzard({}), [])


class Umbral(unittest.TestCase):
    def test_levels_fallback(self):
        payload = {"fields": ["id", "name", "ilvl", "req"], "rows": [[25, "Worn Shortsword", 2, 1], [7, "X", 60, 55]]}
        lv = t.umbral_levels(payload)
        self.assertEqual(lv[7], {"req": 55, "ilvl": 60})
        out = t.from_umbral(lv)
        self.assertEqual(out[7], [["r", "Requires Level 55"], ["i", "Item Level 60"]])
        self.assertEqual(out[25], [["i", "Item Level 2"]])
        self.assertEqual(t.umbral_levels({}), {})


if __name__ == "__main__":
    unittest.main()
