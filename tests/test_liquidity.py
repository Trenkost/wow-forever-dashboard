import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collector"))
import liquidity as L

TODAY = 20000


class Liquidity(unittest.TestCase):
    def test_own_stats_sold_per_day_and_sell_through(self):
        # [day, sold, value, sure, expired, cancelled, ...]
        entry = {"v": [[TODAY, 30, 0, 0, 10, 20, 0], [TODAY - 1, 18, 0, 0, 2, 0, 0], [TODAY - 9, 999, 0, 0, 0, 0, 0]]}
        self.assertEqual(L.own_stats(entry, 48, TODAY), [24.0, 0.6, "own"])  # 48 sold in 48 h; 48 of 80 left by sale
        few = {"v": [[TODAY, 2, 0, 0, 5, 1] + [0] * 14]}
        self.assertEqual(L.own_stats(few, 9, TODAY), [None, None, "few", 2])  # 2 sales: too few for a rate
        self.assertIsNone(L.own_stats(entry, 0, TODAY))
        self.assertIsNone(L.own_stats({}, 48, TODAY))

    def test_build_uses_seed_until_enough_own_hours(self):
        history = {i: {} for i in range(64)}
        history[5]["69"] = {"114": {"v": [[TODAY, 10, 0, 0, 0, 10, 0]], "sd": [TODAY, 3.5, 0.4, 0.2, 100, "tsm"]},
                            "117": {"v": [[TODAY, 12, 0, 0, 4, 0, 0]]}}
        seed = lambda e, hrs: e.get("sd")
        out = L.build(history, {114: 10, 117: 100}, [114, 117], ["69", "70"], TODAY, 72, seed)
        self.assertEqual(out["items"]["69"][0], [3.5, 0.4, "tsm"])      # 10 h < 72: seed
        self.assertEqual(out["items"]["69"][1], [2.88, 0.75, "own"])    # 12 sold in 100 h
        self.assertNotIn("70", out["items"])
        self.assertEqual((out["share"], out["min_through"], out["min_sold_day"]), (0.1, 0.5, 100))

    def test_build_recent_recorded_sales(self):
        history = {i: {} for i in range(64)}
        history[5]["69"] = {"114": {"s": [[500, 4], [520, 6], [523, 7], [524, 2]]},
                            "117": {"s": [[524, 9]]}}
        history[6]["70"] = {"114": {"s": [[400, 5]]}}                   # sold, but not in the last 24 h
        vh = {"114": [[h, 1, 1] for h in range(490, 525)], "117": [[h, 1, 1] for h in range(510, 520)]}
        out = L.build(history, {114: 50, 117: 50}, [114, 117], ["69", "70"], TODAY, 72, lambda e, h: None,
                      vhours=vh, hour=525)
        rec = out["recent"]
        self.assertEqual(rec["hours"], [524, None])                      # 117's last scan is 6 h old: stale
        self.assertEqual(rec["scanned"], [24, 0])
        self.assertEqual(rec["items"]["69"], [[2, 15], None])            # 2 in hour 524; 6+7+2 since 501
        self.assertNotIn("70", rec["items"])
        self.assertEqual(out["own_hours"], [50, 50])


if __name__ == "__main__":
    unittest.main()
