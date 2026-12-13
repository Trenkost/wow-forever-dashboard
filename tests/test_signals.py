import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collector"))
import signals
import spreads

HOUR = 500000


def entry(lows, levels, qty=100):
    """Hourly lows for the hours before HOUR (oldest first), plus price levels now."""
    n = len(lows)
    return {"h": [[HOUR - n + i, lo, lo, qty] for i, lo in enumerate(lows)], "l": levels}


class Signals(unittest.TestCase):
    def test_med24_uses_the_24_hours_before_this_scan(self):
        e = entry([1000] * 20, [])
        e["h"].append([HOUR, 1, 1, 100])                        # this scan's own low is left out
        self.assertEqual(signals.med24(e, HOUR), 1000)
        self.assertIsNone(signals.med24(entry([1000] * 10, []), HOUR))   # too few hours

    def test_p10(self):
        self.assertEqual(signals.p10([[100, 1, 1], [200, 9, 1], [300, 90, 1]]), 200)
        self.assertIsNone(signals.p10([]))

    def test_lone_snipe(self):
        # One cheap listing, the rest near the median: lone; 20% under relists at 0.95x.
        e = entry([1000] * 24, [[800, 2, 1], [990, 50, 5], [1000, 100, 10]])
        self.assertEqual(signals.item_snipe(e, HOUR), [2, 800, 1000, 950, 1, 1])
        # 30% under: relist at 0.90x.
        e = entry([1000] * 24, [[700, 2, 1], [990, 50, 5], [1000, 100, 10]])
        self.assertEqual(signals.item_snipe(e, HOUR)[3], 900)

    def test_whole_book_and_misses(self):
        e = entry([1000] * 24, [[800, 30, 3], [820, 30, 3], [1000, 40, 4]])
        self.assertEqual(signals.item_snipe(e, HOUR)[4], 0)                          # bottom fell: not lone
        self.assertIsNone(signals.item_snipe(entry([1000] * 24, [[900, 2, 1]]), HOUR))  # only 10% under
        self.assertIsNone(signals.item_snipe(entry([1000] * 24, [[800, 2, 1]], qty=5), HOUR))  # thin
        self.assertIsNone(signals.item_snipe(entry([50] * 24, [[30, 2, 1]]), HOUR))   # under 1s

    def test_build(self):
        hist = {0: {"30": {"1": entry([1000] * 24, [[800, 2, 1], [1000, 100, 10]])}, "30:5": {"1": entry([1000] * 24, [[1, 1, 1]])}}}
        got = signals.build(hist, [1, 2], HOUR)
        self.assertEqual(got["snipes"], {1: [[30, 2, 800, 1000, 950, 1, 1]], 2: []})
        self.assertEqual(got["refs"], {"30": [[1000, 1000], None]})
        out = spreads.build({1: {"under": [], "bids": []}}, [1, 2], HOUR, None, got["snipes"])
        self.assertEqual(out["items"]["1"]["snipes"], got["snipes"][1])


if __name__ == "__main__":
    unittest.main()
