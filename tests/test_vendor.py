import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collector"))
import vendor


class Vendor(unittest.TestCase):
    def test_from_tooltip(self):
        tip = {"lines": [{"t": "Crafting Reagent", "c": "b"}, {"k": "money", "t": "Sell Price:", "m": 13}]}
        self.assertEqual(vendor.from_tooltip(tip), 13)
        self.assertEqual(vendor.from_tooltip({"lines": [{"t": "Quest Item"}]}), 0)  # no sell price
        self.assertIsNone(vendor.from_tooltip({"error": "x"}))

    def test_todo_and_fill(self):
        latest = {"1": [[5, 5, 5, 10, 1], None], "2": [[5, 5, 5, 500, 9], [5, 5, 5, 5, 1]], "3": [None, [1, 1, 1, 50, 2]], "4:9": [[1, 1, 1, 999, 1]]}
        prices = {"3": 7}
        self.assertEqual(vendor.todo(prices, latest, 5), [2, 1])
        tips = {2: {"lines": [{"k": "money", "m": 40}]}, 1: {"lines": []}}
        waits = []
        self.assertEqual(vendor.fill(prices, [2, 1], tips.get, waits.append, 0.4), 2)
        self.assertEqual(prices, {"3": 7, "2": 40, "1": 0})
        self.assertEqual(waits, [0.4])

    def test_seed_loads_and_live_wins(self):
        p = vendor.with_seed({"2589": 99})
        self.assertEqual(p["2589"], 99)
        self.assertGreater(len(p), 1000)


if __name__ == "__main__":
    unittest.main()
