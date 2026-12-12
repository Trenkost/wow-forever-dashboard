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


class Trend(unittest.TestCase):
    def test_change_and_spark(self):
        now = 10_000
        horde = {"h": [[now - 167 + i, 90, 100 + i, 5] for i in range(168)]}
        alli = {"h": [[now - 24, 0, 200, 1], [now, 0, 220, 1]]}
        stale = {"h": [[now - 30, 0, 50, 1], [now - 5, 0, 60, 1]]}
        changes, best, spark = c.item_trend({"114": horde, "111": alli, "117": stale}, [114, 111, 117], now)
        self.assertEqual(changes[1], 100)              # 200 -> 220 is +10.0%
        self.assertEqual(changes[0], round((267 / 243 - 1) * 1000))
        self.assertIsNone(changes[2])                  # last point too old
        self.assertEqual(best, 0)                      # Horde has the most points
        self.assertEqual(len(spark), c.SPARK_BUCKETS)
        self.assertEqual((spark[0], spark[-1]), (0, 99))

    def test_sparse_and_flat(self):
        now = 500
        one = {"h": [[now, 0, 10, 1]]}
        self.assertEqual(c.item_trend({"114": one}, [114], now), [[None], 0, []])
        flat = {"h": [[now - 100, 0, 10, 1], [now, 0, 10, 1]]}
        _, _, spark = c.item_trend({"114": flat}, [114], now)
        self.assertEqual([v for v in spark if v is not None], [50, 50])
        self.assertIsNone(c.item_trend({}, [114], now))


if __name__ == "__main__":
    unittest.main()


class WeekChangeTest(unittest.TestCase):
    def test_week_change_uses_hourly_or_daily(self):
        import collect as c
        now = 24 * 1000 + 10
        hourly = {"h": [[now - 7 * 24 - 2, 100, 1000, 5], [now, 100, 1100, 5]]}
        daily = {"h": [[now - 1, 100, 900, 5]], "d": [[(now - 7 * 24) // 24, 100, 1200, 5, 1]]}
        stale = {"h": [[now - 50, 100, 900, 5]]}
        self.assertEqual(c.week_changes({"114": hourly, "111": daily, "117": stale}, [114, 111, 117], now), [100, -250, None])


class HourChangeTest(unittest.TestCase):
    def test_hour_change_uses_previous_scan(self):
        import collect as c
        now = 24 * 1000 + 10
        ok = {"h": [[now - 5, 100, 900, 5], [now - 1, 100, 1000, 5], [now, 100, 1020, 5]]}
        gap = {"h": [[now - 6, 100, 1000, 5], [now, 100, 1100, 5]]}
        one = {"h": [[now, 100, 1000, 5]]}
        stale = {"h": [[now - 10, 100, 1000, 5], [now - 9, 100, 1100, 5]]}
        self.assertEqual(c.hour_changes({"1": ok, "2": gap, "3": one, "4": stale}, [1, 2, 3, 4, 5], now), [20, None, None, None, None])
