import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collector"))
import flip_fills as ff


class Fills(unittest.TestCase):
    def setUp(self):
        # Bought at 50, relisting at 100. Hour 3: the lowest other listing climbs to 120 because
        # listings ran out (units fall, nothing sold). Hour 5: someone buys while it's still 120+.
        self.hours = list(range(0, 60))
        self.low = [80, 80, 80, 120, 120, 120] + [120] * 54
        self.units = [100, 100, 100, 60, 60, 59] + [59] * 54
        self.sold = {5: 1}
        self.scanned = set(self.hours)

    def sim(self, test):
        return ff.simulate(self.hours, self.low, self.units, self.sold, self.scanned, 0, 50, 100, "114", 0, test)

    def test_old_counts_the_expiry_as_a_fill(self):
        self.assertEqual(self.sim("old")[1], 3)

    def test_new_waits_for_a_recorded_sale(self):
        profit, hours = self.sim("new")
        self.assertEqual(hours, 5)
        self.assertAlmostEqual(profit, 100 * 0.95 - 50)

    def test_new_ignores_the_hour_the_floor_climbs_past_you(self):
        self.sold = {3: 40}                 # sales that bought out the cheaper listings
        self.assertIsNone(self.sim("new")[1])

    def test_unsold_after_48h_is_dumped_and_loses_deposits(self):
        self.sold = {}
        profit, hours = ff.simulate(self.hours, self.low, self.units, self.sold, self.scanned, 0, 50, 100, "114", 100, "new")
        self.assertIsNone(hours)
        # Two 24 h postings ran out (60 each lost) plus the one pulled at 48 h; dumped at 0.99 x 120.
        self.assertAlmostEqual(profit, 120 * 0.99 * 0.95 - 50 - 3 * 60)


if __name__ == "__main__":
    unittest.main()
