import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collector"))
import collect as c


class Stats(unittest.TestCase):
    def test_unit_price_and_bid_only(self):
        self.assertEqual(c.unit_price({"unit_price": 50, "quantity": 3}), 50)
        self.assertEqual(c.unit_price({"buyout": 300, "quantity": 3}), 100)
        self.assertIsNone(c.unit_price({"bid": 100, "quantity": 1}))

    def test_item_stats(self):
        auctions = [
            {"item": {"id": 2589}, "unit_price": 100, "quantity": 10},
            {"item": {"id": 2589}, "unit_price": 200, "quantity": 10},
            {"item": {"id": 2589}, "buyout": 10000, "quantity": 1},
            {"item": {"id": 7}, "bid": 5, "quantity": 1},  # bid-only: ignored
        ]
        s = c.item_stats(auctions)
        self.assertNotIn(7, s)
        mn, mkt, med, units, n = s[2589]
        self.assertEqual((mn, units, n), (100, 21, 3))
        self.assertEqual(mkt, 100)   # cheapest 15% of 21 units = 3 units, all at 100
        self.assertEqual(med, 200)   # 11th of 21 units


class History(unittest.TestCase):
    def test_append_replace_and_rollup(self):
        e = {}
        c.merge_history(e, 1000, [1, 2, 3, 4, 5])
        c.merge_history(e, 1000, [9, 9, 9, 9, 9])  # same hour replaces
        self.assertEqual(e["h"], [[1000, 9, 9, 9]])
        for h in range(1001, 1001 + c.HOURLY_KEEP_HOURS + 2):
            c.merge_history(e, h, [10, 20, 30, 40, 1])
        self.assertTrue(all(p[0] > 1000 + 1 + 1 for p in e["h"][:1]))
        self.assertLessEqual(len(e["h"]), c.HOURLY_KEEP_HOURS)
        self.assertTrue(e["d"], "old hourly points roll into daily")
        day = e["d"][0]
        self.assertEqual(day[0], 1000 // 24)


if __name__ == "__main__":
    unittest.main()
