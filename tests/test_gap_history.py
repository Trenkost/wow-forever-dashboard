import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "collector"))
import gap_history as gh  # noqa: E402

HOUSES = [(1, "Horde"), (2, "Alliance"), (3, "Blackwater")]
CUTS = {1: 0.05, 2: 0.05, 3: 0.15}
NOW = 24 * 1000 + 9   # hour 9 of day 1000


def pts(prices, start=NOW - 9):
    """Hourly points from a list of lowest buyouts (None = not listed that hour)."""
    return [[start + i, p, p, 5] for i, p in enumerate(prices) if p is not None]


class EpisodesTest(unittest.TestCase):
    def test_runs_of_open_hours(self):
        hours = list(range(10, 20))
        op = {h: h in (11, 12, 15, 18, 19) for h in hours}
        self.assertEqual(gh.episodes(hours, op, 19), [[11, 2, 0], [15, 1, 0], [18, 2, 1]])

    def test_open_at_first_scan_is_at_least(self):
        hours = [10, 11, 12]
        self.assertEqual(gh.episodes(hours, {10: True, 11: False, 12: False}, 12), [[10, 1, 2]])
        self.assertEqual(gh.episodes(hours, {10: True, 11: True, 12: True}, 12), [[10, 3, 3]])

    def test_unscanned_hour_does_not_close_a_gap(self):
        # Hour 12 wasn't scanned: 11 and 13 are one run, two hours of clock apart.
        self.assertEqual(gh.episodes([10, 11, 13, 14], {10: False, 11: True, 13: True, 14: False}, 14), [[11, 3, 0]])


class BuildTest(unittest.TestCase):
    def history(self, horde, blackwater):
        return {0: {"7": {"1": {"h": pts(horde), "d": []}, "3": {"h": pts(blackwater), "d": []}},
                    # Another item keeps every hour scanned in both houses.
                    "8": {"1": {"h": pts([1] * 10)}, "3": {"h": pts([1] * 10)}}}}

    def test_horde_to_blackwater_open_now(self):
        # Blackwater sells at 200 × 0.85 = 170: open while Horde is under 170.
        horde = [100, 100, 300, 300, 100, 100, 100, 300, 100, 100]
        out = gh.build(self.history(horde, [200] * 10), None, HOUSES, CUTS, NOW)
        low, mkt = out["items"]["7"]["1-3"]
        since, at_least, closed, typical, longest, h_open, h_seen, d_open, d_seen, eps = low
        self.assertEqual(since, NOW - 1)        # opened 2 scans ago
        self.assertEqual(at_least, 0)
        self.assertEqual(closed, 1)             # the 3-hour run; the first one was open at the first scan
        self.assertEqual(typical, 3)
        self.assertEqual(longest, 3)
        self.assertEqual((h_open, h_seen), (7, 10))
        self.assertEqual((d_open, d_seen), (1, 1))
        self.assertEqual(eps[0], [NOW - 9, 2, 2])
        self.assertEqual(mkt, low)              # market value column is the same here
        # Blackwater → Horde opens the other way, while Horde is at 300 (× 0.95 > 200).
        self.assertEqual(out["items"]["7"]["3-1"][0][9], [[NOW - 7, 2, 0], [NOW - 2, 1, 0]])
        self.assertEqual(out["hours"]["1"], 10)

    def test_no_listing_closes_but_unscanned_hour_skips(self):
        horde = [100, None, 100, 100, 100, 100, 100, 100, 100, 100]   # not listed at hour 1
        out = gh.build(self.history(horde, [200] * 10), None, HOUSES, CUTS, NOW)
        eps = out["items"]["7"]["1-3"][0][9]
        self.assertEqual(eps, [[NOW - 9, 1, 2], [NOW - 7, 8, 1]])
        # Hour 1 wasn't scanned anywhere: it's skipped, so the run is unbroken.
        hist = self.history(horde, [200] * 10)
        hist[0]["8"]["1"]["h"].pop(1)
        eps = gh.build(hist, None, HOUSES, CUTS, NOW)["items"]["7"]["1-3"][0][9]
        self.assertEqual(eps, [[NOW - 9, 10, 3]])

    def test_daily_points_count_days(self):
        hist = self.history([300] * 10, [200] * 10)
        hist[0]["7"]["1"]["d"] = [[990, 100, 100, 5, 24], [991, 300, 300, 5, 24], [960, 100, 100, 5, 24]]
        hist[0]["7"]["3"]["d"] = [[990, 200, 200, 5, 24], [991, 200, 200, 5, 24], [960, 200, 200, 5, 24]]
        low = gh.build(hist, None, HOUSES, CUTS, NOW)["items"]["7"]["1-3"][0]
        self.assertIsNone(low[0])
        self.assertEqual((low[7], low[8]), (1, 3))   # day 960 is over 30 days old; today counts from hourly

    def test_horde_and_alliance_never_paired(self):
        hist = {0: {"7": {"1": {"h": pts([100] * 10)}, "2": {"h": pts([999] * 10)}}}}
        self.assertEqual(gh.build(hist, None, HOUSES, CUTS, NOW)["items"], {})


if __name__ == "__main__":
    unittest.main()
