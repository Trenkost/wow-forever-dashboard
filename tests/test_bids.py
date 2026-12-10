import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "collector"))

import bids  # noqa: E402


class BidsTest(unittest.TestCase):
    def test_house_collects_gear_bids_highest_first(self):
        auctions = [
            {"id": 1, "item": {"id": 9}, "bid": 500, "buyout": 900, "quantity": 1, "time_left": "SHORT"},
            {"id": 2, "item": {"id": 9}, "bid": 700, "quantity": 1, "time_left": "VERY_LONG"},
            {"id": 3, "item": {"id": 9}, "buyout": 800, "quantity": 1, "time_left": "LONG"},   # no bid
            {"id": 4, "item": {"id": 7}, "unit_price": 50, "quantity": 20},                     # commodity
            {"id": 5, "item": {"id": 8}, "bid": 1000, "buyout": 2000, "quantity": 4, "time_left": "MEDIUM"},
        ]
        out = bids.house(auctions)
        self.assertEqual(out[9], [[700, 1, 0, 3], [500, 1, 900, 0]])
        self.assertEqual(out[8], [[250, 4, 500, 1]])
        self.assertNotIn(7, out)

    def test_point(self):
        self.assertEqual(bids.point(100, [[700, 1, 0, 3], [500, 2, 900, 0], [300, 1, 0, 1]]), [100, 700, 500, 3, 4])
        self.assertEqual(bids.point(100, [[700, 1, 0, 3], [500, 1, 0, 0]]), [100, 700, 600, 2, 2])

    def test_store_replaces_current_and_keeps_history(self):
        shard_of = lambda k: int(str(k).split(":")[0]) % 64  # noqa: E731
        history = {i: {} for i in range(64)}
        history[9]["9"] = {"114": {"b": [[1, 1, 0, 0]], "bh": [[10, 1, 1, 1, 1], [400, 5, 5, 1, 1]]}}
        history[1]["1"] = {"114": {"b": [[1, 1, 0, 0]]}}
        bids.store(history, {114: {9: [[700, 1, 0, 3]]}}, 420, shard_of)
        self.assertEqual(history[9]["9"]["114"]["b"], [[700, 1, 0, 3]])
        self.assertEqual(history[9]["9"]["114"]["bh"], [[400, 5, 5, 1, 1], [420, 700, 700, 1, 1]])  # hour 10 aged out
        self.assertNotIn("b", history[1]["1"]["114"])  # no bids this scan


if __name__ == "__main__":
    unittest.main()
