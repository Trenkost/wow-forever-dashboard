import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import velocity_by_hour as vb


class VelocityByHour(unittest.TestCase):
    def test_hour_profile(self):
        rows = [[24 * d + h, 20 if h == 3 else 10, 0] for d in range(2) for h in range(24)]
        prof = vb.hour_profile(rows)
        self.assertAlmostEqual(prof[3] / prof[4], 2.0)

    def test_item_link_cheaper_sells_more(self):
        scanned = list(range(48, 96))
        h = [[t, 100 if t % 24 < 12 else 120, 0, 5] for t in scanned]
        s = [[t, 5] for t in scanned if t % 24 < 12]
        self.assertLess(vb.item_link({"h": h, "s": s}, scanned), -0.9)

    def test_cut_war(self):
        row = [1] + [0] * 12 + [8, 1, 0, 0, 0, 0, 1]
        self.assertTrue(vb.cut_war({"v": [row]}))
        self.assertFalse(vb.cut_war({"v": [[1] + [0] * 12 + [1, 8, 0, 0, 0, 0, 1]]}))
