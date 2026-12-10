import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collector"))
import backfill as b

D = 86400


class ParseHistory(unittest.TestCase):
    def test_parses_days_and_skips_empty(self):
        payload = {"days": [20400 * D, 20401 * D, 20402 * D], "fields": ["minp", "mkt", "med", "qty"],
                   "items": {"2589": [[20, 25, 30, 57.4], None, [22, 26, 31, 60]], "7": [None, None, None]}}
        out = b.parse_house_history(payload)
        self.assertEqual(out[2589], [[20400, 20, 25, 57], [20402, 22, 26, 60]])
        self.assertNotIn(7, out)
        self.assertEqual(b.parse_house_history({}), {})


class MergeBackfill(unittest.TestCase):
    def test_only_fills_days_before_our_own_data(self):
        entry = {"h": [[20402 * 24 + 5, 1, 2, 3]], "d": []}
        added = b.merge_backfill(entry, [[20400, 20, 25, 57], [20401, 21, 26, 58], [20402, 9, 9, 9]])
        self.assertEqual(added, 2)
        self.assertEqual(entry["d"], [[20400, 20, 25, 57, 24], [20401, 21, 26, 58, 24]])
        self.assertEqual(entry["h"], [[20402 * 24 + 5, 1, 2, 3]])
        self.assertEqual(b.merge_backfill(entry, [[20400, 1, 1, 1]]), 0)  # idempotent

    def test_new_entry_and_existing_daily(self):
        entry = {}
        self.assertEqual(b.merge_backfill(entry, [[5, 1, 2, 3]]), 1)
        self.assertEqual(entry, {"h": [], "d": [[5, 1, 2, 3, 24]]})
        entry = {"h": [], "d": [[10, 1, 1, 1, 24]]}
        b.merge_backfill(entry, [[8, 2, 2, 2], [10, 9, 9, 9]])
        self.assertEqual([p[0] for p in entry["d"]], [8, 10])
        self.assertEqual(entry["d"][1][1], 1)


if __name__ == "__main__":
    unittest.main()
