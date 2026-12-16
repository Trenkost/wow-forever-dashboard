import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collector"))
import crafting as cr


class BooksTest(unittest.TestCase):
    def test_products_and_reagents_per_house(self):
        recipes = {"1": ["Boots", "Blacksmithing", 100, 1.0, [[200, 4], [300, 2]]],
                   "2": ["Nothing", "Cooking", None, 1.0, [[400, 1]]]}
        lad = {114: {100: [[5000, 2, 1], [5100, 3, 2]], 200: [[50, 40, 2]], 999: [[1, 1, 1]]},
               111: {300: [[70, 5, 1]]}}
        out = cr.books(recipes, lad, [114, 111, 117], 42)
        self.assertEqual(out["houses"], [114, 111, 117])
        self.assertEqual(out["hour"], 42)
        self.assertEqual(out["items"]["100"], [[[5000, 2], [5100, 3]], None, None])
        self.assertEqual(out["items"]["200"], [[[50, 40]], None, None])
        self.assertEqual(out["items"]["300"], [None, [[70, 5]], None])
        self.assertNotIn("400", out["items"])  # no listings anywhere
        self.assertNotIn("999", out["items"])  # not in any recipe

    def test_levels_capped(self):
        recipes = {"1": ["X", "Alchemy", 10, 1.0, [[20, 1]]]}
        lad = {1: {10: [[p, 1, 1] for p in range(100, 140)]}}
        out = cr.books(recipes, lad, [1], 0)
        self.assertEqual(len(out["items"]["10"][0]), cr.BOOK_LEVELS)


if __name__ == "__main__":
    unittest.main()
