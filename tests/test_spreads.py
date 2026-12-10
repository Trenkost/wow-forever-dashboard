import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "collector"))

import spreads  # noqa: E402


def stat(market, sold=50):
    return [market, market, market, 100, 10, market, market, sold]


class BestLayerTest(unittest.TestCase):
    def test_buys_cheap_layer_and_relists_under_wall(self):
        # market 100; 10 units at 50 and 5 at 60 sit far under it, wall at 95
        lad = [[50, 10, 2], [60, 5, 1], [95, 100, 20]]
        units, avg, relist, profit, listings = spreads.best_layer(lad, 100, 0.05)
        self.assertEqual((units, relist, listings), (15, 94, 3))
        self.assertEqual(avg, round((500 + 300) / 15))
        self.assertEqual(profit, round(94 * 0.95 - 800 / 15))

    def test_relist_capped_at_market(self):
        got = spreads.best_layer([[40, 3, 1], [500, 1, 1]], 100, 0.05)
        self.assertEqual(got[2], 100)

    def test_nothing_under_market(self):
        self.assertIsNone(spreads.best_layer([[90, 5, 1], [100, 5, 1]], 100, 0.05))

    def test_blackwater_cut_can_kill_a_thin_gap(self):
        lad = [[80, 5, 1], [90, 5, 1]]
        self.assertIsNotNone(spreads.best_layer(lad, 100, 0.05))
        self.assertIsNone(spreads.best_layer(lad, 100, 0.15))


class HouseTest(unittest.TestCase):
    def test_commodity_undercut(self):
        auctions = [
            {"id": 1, "item": {"id": 7}, "unit_price": 50, "quantity": 10},
            {"id": 2, "item": {"id": 7}, "unit_price": 95, "quantity": 100},
        ]
        out = spreads.house(auctions, {7: stat(100)}, {}, 0.05)
        self.assertEqual(out["under"][0][:2], [7, 10])
        self.assertEqual(out["under"][0][-1], 1)  # commodity
        self.assertEqual(out["bids"], [])

    def test_needs_sales(self):
        auctions = [{"id": 1, "item": {"id": 7}, "unit_price": 50, "quantity": 10},
                    {"id": 2, "item": {"id": 7}, "unit_price": 95, "quantity": 100}]
        self.assertEqual(spreads.house(auctions, {7: stat(100, sold=0)}, {}, 0.05)["under"], [])

    def test_gear_bid_with_little_time_left(self):
        auctions = [
            {"id": 1, "item": {"id": 9}, "bid": 400, "buyout": 2000, "quantity": 1, "time_left": "MEDIUM"},
            {"id": 2, "item": {"id": 9}, "bid": 400, "buyout": 2000, "quantity": 1, "time_left": "VERY_LONG"},
            {"id": 3, "item": {"id": 9}, "bid": 950, "quantity": 1, "time_left": "SHORT"},  # too close to market
        ]
        out = spreads.house(auctions, {9: stat(1000)}, {}, 0.05)
        self.assertEqual(out["bids"], [[9, 420, 2000, 1000, 530, 1, 1]])

    def test_bid_skipped_when_buyout_is_cheaper(self):
        auctions = [{"id": 1, "item": {"id": 9}, "bid": 400, "buyout": 300, "quantity": 1, "time_left": "SHORT"}]
        self.assertEqual(spreads.house(auctions, {9: stat(1000)}, {}, 0.05)["bids"], [])

    def test_suffix_gear_uses_variant_market(self):
        auctions = [
            {"id": 1, "item": {"id": 9, "bonus_lists": [5]}, "bid": 100, "quantity": 1, "time_left": "SHORT"},
            {"id": 2, "item": {"id": 9, "bonus_lists": [6]}, "bid": 100, "quantity": 1, "time_left": "SHORT"},
        ]
        out = spreads.house(auctions, {9: stat(1000)}, {"9:5": stat(500)}, 0.05)
        # 9:6 has no variant market of its own, so it's skipped rather than priced as the base item
        self.assertEqual([r[0] for r in out["bids"]], ["9:5"])
        self.assertEqual(out["bids"][0][3], 500)


if __name__ == "__main__":
    unittest.main()
