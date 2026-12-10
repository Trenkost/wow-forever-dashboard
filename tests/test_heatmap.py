import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collector"))
import heatmap as hm


class MarketHeatmap(unittest.TestCase):
    def test_median_change_per_hour(self):
        now = 1000
        history = {0: {}}
        # 25 items: price rises 10% into the last hour, flat before that.
        for i in range(25):
            history[0][str(i)] = {"114": {"h": [[now - 2, 0, 100, 9], [now - 1, 0, 100, 9], [now, 0, 110, 9]],
                                          "d": [[40, 0, 90, 9, 24]]}}
        out = hm.market_heatmap(history, [114, 111], now)
        self.assertEqual(out["from"], now - hm.HEAT_HOURS + 1)
        horde = out["pct"][0]
        self.assertEqual(horde[-1], 100)      # +10.0%
        self.assertEqual(horde[-2], 0)        # flat
        self.assertIsNone(horde[-3])          # no previous hour
        self.assertTrue(all(v is None for v in out["pct"][1]))  # Alliance has no data

    def test_thin_and_gappy_hours_skipped(self):
        now = 1000
        history = {0: {}}
        for i in range(25):
            history[0][str(i)] = {"114": {"h": [[now - 3, 0, 100, 9], [now - 1, 0, 120, 9], [now, 0, 130, 2]]}}
        horde = hm.market_heatmap(history, [114], now)["pct"][0]
        self.assertIsNone(horde[-2])   # gap: now-3 to now-1 is not hour over hour
        self.assertIsNone(horde[-1])   # under MIN_UNITS listed

    def test_too_few_items(self):
        now = 1000
        history = {0: {str(i): {"114": {"h": [[now - 1, 0, 100, 9], [now, 0, 110, 9]]}} for i in range(hm.MIN_ITEMS - 1)}}
        self.assertIsNone(hm.market_heatmap(history, [114], now)["pct"][0][-1])


if __name__ == "__main__":
    unittest.main()
