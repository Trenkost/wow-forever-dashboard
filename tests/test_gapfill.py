import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collector"))
import gapfill as g


def hist(points_by_house):
    return {1: {"65": {str(h): {"h": pts, "d": []} for h, pts in points_by_house.items()}}}


class PairsToFill(unittest.TestCase):
    def test_needs_points_on_both_sides_and_a_missing_hour(self):
        h = {1: {
            "65": {"114": {"h": [[19, 1, 1, 5], [22, 1, 1, 5]]},      # gap 20-21: fill
                   "111": {"h": [[19, 1, 1, 5], [20, 1, 1, 5], [21, 1, 1, 5], [22, 1, 1, 5]]},  # complete
                   "117": {"h": [[22, 1, 1, 5]]}},                      # nothing before: skip
        }}
        self.assertEqual(g.pairs_to_fill(h, [114, 111, 117], [20, 21]), [(65, 114)])


class ParseAndMerge(unittest.TestCase):
    def test_parse_shifts_hour(self):
        payload = {"fields": ["ts", "minp", "mkt", "med", "qty"],
                   "points": [[19 * 3600 + 1740, 90, 100, 110, 12.4], [20 * 3600, 0, 0, 0, 0]]}
        self.assertEqual(g.parse_item_history(payload, 1), [[20, 90, 100, 12]])

    def test_merge_only_adds_missing_hours(self):
        h = hist({114: [[19, 1, 1, 1], [22, 4, 4, 4]]})
        added = g.merge_gapfill(h, {"65:114": [[20, 2, 2, 2], [21, 3, 3, 3], [22, 9, 9, 9]],
                                    "999:114": [[20, 1, 1, 1]]}, 64)
        self.assertEqual(added, 2)
        self.assertEqual([p[0] for p in h[1]["65"]["114"]["h"]], [19, 20, 21, 22])
        self.assertEqual(h[1]["65"]["114"]["h"][3][1], 4)  # our own point kept
        self.assertEqual(g.merge_gapfill(h, {"65:114": [[20, 2, 2, 2]]}, 64), 0)


if __name__ == "__main__":
    unittest.main()
