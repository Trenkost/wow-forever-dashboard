import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "collector"))
import gaps  # noqa: E402

NAMES = {1: "Horde", 2: "Alliance", 3: "Blackwater"}
CUTS = {1: 0.05, 2: 0.05, 3: 0.15}


class GapsTest(unittest.TestCase):
    def test_keeps_levels_under_best_trade_partner(self):
        lad = {1: {7: [[50, 10, 2], [80, 5, 1], [90, 3, 1]]}, 3: {7: [[100, 4, 1]]}}
        stats = {1: {7: [50, 60]}, 3: {7: [100, 100]}}
        out = gaps.build(lad, stats, NAMES, CUTS, [1, 2, 3], 5)["items"]
        # Horde sells into Blackwater at 100 × 0.85 = 85: levels under 85 only.
        self.assertEqual(out["7"]["1"], [[50, 10], [80, 5]])
        # Blackwater sells into Horde at 60 × 0.95 = 57: nothing under it.
        self.assertNotIn("3", out["7"])

    def test_horde_and_alliance_dont_trade(self):
        lad = {1: {7: [[10, 1, 1]]}, 2: {7: [[100, 1, 1]]}}
        stats = {1: {7: [10, 10]}, 2: {7: [100, 100]}}
        self.assertEqual(gaps.build(lad, stats, NAMES, CUTS, [1, 2], 5)["items"], {})


if __name__ == "__main__":
    unittest.main()
