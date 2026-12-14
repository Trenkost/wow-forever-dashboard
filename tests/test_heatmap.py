import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collector"))
import heatmap as hm


class MarketHeatmap(unittest.TestCase):
    def test_change_per_hour(self):
        now = 1000
        history = {0: {}}
        # 25 items: price rises 10% into the last hour, flat before that.
        for i in range(25):
            history[0][str(i)] = {"114": {"h": [[now - 2, 0, 100, 9], [now - 1, 0, 100, 9], [now, 0, 110, 9]],
                                          "d": [[40, 0, 90, 9, 24]]}}
        out = hm.market_heatmap(history, [114, 111], now)
        self.assertEqual(out["from"], now - hm.HEAT_HOURS + 1)
        horde = out["pct"][0]
        self.assertEqual(horde[-1], 1000)     # +10.00%
        self.assertEqual(horde[-2], 0)        # flat
        self.assertIsNone(horde[-3])          # no previous hour
        self.assertTrue(all(v is None for v in out["pct"][1]))  # Alliance has no data

    def test_mostly_flat_hour_still_shows_drift(self):
        # Most items don't move in a given hour. The old median read 0 here; the trimmed mean sees the drift.
        now = 1000
        history = {0: {}}
        for i in range(40):
            end = 99 if i < 15 else 100     # 15 of 40 items dip 1%, the rest stay flat
            history[0][str(i)] = {"114": {"h": [[now - 1, 0, 100, 9], [now, 0, end, 9]]}}
        history[0]["spike"] = {"114": {"h": [[now - 1, 0, 100, 9], [now, 0, 500, 9]]}}  # trimmed away
        out = hm.market_heatmap(history, [114], now)
        self.assertEqual(out["unit"], 10000)
        self.assertLess(out["pct"][0][-1], 0)
        self.assertEqual(out["pct"][0][-1], round(-0.01 * 11 / 33 * 10000))  # 4 trimmed each end: 11 dips in 33

    def test_thin_and_gappy_hours_skipped(self):
        now = 1000
        history = {0: {}}
        for i in range(25):
            history[0][str(i)] = {"114": {"h": [[now - 3, 0, 100, 9], [now - 1, 0, 120, 9], [now, 0, 130, 2]]}}
        horde = hm.market_heatmap(history, [114], now)["pct"][0]
        self.assertIsNone(horde[-2])   # gap: now-3 to now-1 is not hour over hour
        self.assertIsNone(horde[-1])   # under MIN_UNITS listed

    def test_jump_and_reversal_dropped(self):
        # An overwritten snapshot: every item jumps 5% one hour and falls back the next.
        now = 1000
        history = {0: {str(i): {"114": {"h": [[now - 3, 0, 100, 9], [now - 2, 0, 100, 9], [now - 1, 0, 105, 9], [now, 0, 100, 9]]}}
                       for i in range(25)}}
        horde = hm.market_heatmap(history, [114], now)["pct"][0]
        self.assertEqual(horde[-3], 0)
        self.assertIsNone(horde[-2])
        self.assertIsNone(horde[-1])

    def test_lasting_jump_kept(self):
        self.assertEqual(hm.drop_glitches([0.0, 0.05, 0.001]), [0.0, 0.05, 0.001])

    def test_too_few_items(self):
        now = 1000
        history = {0: {str(i): {"114": {"h": [[now - 1, 0, 100, 9], [now, 0, 110, 9]]}} for i in range(hm.MIN_ITEMS - 1)}}
        self.assertIsNone(hm.market_heatmap(history, [114], now)["pct"][0][-1])


if __name__ == "__main__":
    unittest.main()
