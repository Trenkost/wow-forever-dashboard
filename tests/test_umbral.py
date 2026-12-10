import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collector"))
import collect as c


class UmbralRows(unittest.TestCase):
    def test_parses_rows_by_field_names(self):
        payload = {
            "fields": ["id", "bkey", "sfx", "name", "q", "icon", "cls", "sub", "ilvl", "req", "minp"],
            "rows": [
                [25, "", "", "Worn Shortsword", 1, "inv_sword_04", 2, 7, 2, 1, 900],
                [13127, "", "", "Frostreaver Crown", 4, "inv_crown_01", 4, 1, 60, 55, 9000000],
                [999, "", "", "", 1, "", 0, 0, 1, 1, 1],  # no name: skipped
            ],
        }
        out = c.umbral_rows(payload)
        self.assertEqual(out[25], ["Worn Shortsword", "COMMON", "", "",
                                   "https://wow.zamimg.com/images/wow/icons/large/inv_sword_04.jpg"])
        self.assertEqual(out[13127][1], "EPIC")
        self.assertNotIn(999, out)

    def test_prefers_english_name_and_survives_bad_payloads(self):
        payload = {"fields": ["id", "name", "name_en", "q"], "rows": [[7, "Leinenstoff", "Linen Cloth", 1]]}
        self.assertEqual(c.umbral_rows(payload)[7][0], "Linen Cloth")
        self.assertEqual(c.umbral_rows({}), {})
        self.assertEqual(c.umbral_rows({"fields": ["x"], "rows": [[1]]}), {})


if __name__ == "__main__":
    unittest.main()
