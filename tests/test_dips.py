import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collector"))
import dips
import spreads

TODAY = 20430


def entry(lows, levels, qty=100):
    """Daily points with these lowest buyouts for the days before today, plus price levels now."""
    n = len(lows)
    return {"d": [[TODAY - n + i, lo, lo * 2, qty, 24] for i, lo in enumerate(lows)], "h": [], "l": levels}


class Dips(unittest.TestCase):
    def test_usual_low_prefers_own_hourly_points(self):
        e = entry([1000] * 7, [])
        self.assertEqual(dips.usual_low(e, TODAY), 1000)
        e["h"] = [[(TODAY - 1) * 24 + i, 600, 900, 100] for i in range(4)] + [[(TODAY - 2) * 24, 400, 900, 100]]
        self.assertEqual(dips.usual_low(e, TODAY), 1000)   # two low days out of seven: median holds
        self.assertIsNone(dips.usual_low(entry([1000] * 3, []), TODAY))

    def test_item_dip_takes_the_layer_under_the_line(self):
        e = entry([1000] * 7, [[600, 5, 1], [700, 10, 2], [760, 3, 1], [990, 50, 4]])
        self.assertEqual(dips.item_dip(e, TODAY), [15, round((600 * 5 + 700 * 10) / 15), 1000, -0.4, 3, 1])
        self.assertIsNone(dips.item_dip(entry([1000] * 7, [[800, 5, 1]]), TODAY))          # only 20% under
        self.assertIsNone(dips.item_dip(entry([1000] * 7, [[600, 5, 1]], qty=10), TODAY))  # thin market

    def test_first_day_flag(self):
        lv = [[600, 5, 1]]
        self.assertEqual(dips.item_dip(entry([1000] * 7, lv), TODAY)[-1], 1)          # yesterday at usual: day one
        self.assertEqual(dips.item_dip(entry([1000] * 6 + [700], lv), TODAY)[-1], 0)  # already 30% under yesterday
        e = entry([1000] * 7, lv)
        e["h"] = [[(TODAY - 1) * 24 + i, 650, 900, 100] for i in range(3)]          # own hourly lows beat the daily point
        self.assertEqual(dips.item_dip(e, TODAY)[-1], 0)

    def test_build_and_spreads(self):
        hist = {0: {"30": {"1": entry([1000] * 7, [[500, 2, 1]])}, "30:5": {"1": entry([1000] * 7, [[1, 1, 1]])}}}
        got = dips.build(hist, [1, 2], TODAY)
        self.assertEqual(got, {1: [[30, 2, 500, 1000, -0.5, 1, 1]], 2: []})
        out = spreads.build({1: {"under": [], "bids": []}}, [1, 2], TODAY * 24, got)
        self.assertEqual(out["items"]["1"]["dips"], got[1])
        self.assertIsNone(out["items"]["2"])
        self.assertEqual(out["deposit"], {"faction": 0.6, "neutral": 3.0})


if __name__ == "__main__":
    unittest.main()
