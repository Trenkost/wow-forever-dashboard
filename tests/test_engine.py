import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collector"))
import collect  # noqa: E402
import engine  # noqa: E402


def auction(item, price, qty=1):
    return {"item": {"id": item}, "unit_price": price, "quantity": qty}


class P10Test(unittest.TestCase):
    def test_p10_is_the_unit_at_ten_percent(self):
        p10 = {}
        collect.item_stats([auction(1, 100, 1), auction(1, 200, 9), auction(1, 500, 10)], p10)
        self.assertEqual(p10[1], 200)  # 2 of 20 units: the 2nd unit is priced 200

    def test_point_carries_p10_and_rolls_up(self):
        e = {}
        collect.merge_history(e, 1000, [10, 12, 13, 5, 1], p10=11)
        self.assertEqual(e["h"][-1], [1000, 10, 12, 5, 11])
        collect.merge_history(e, 1000 + collect.HOURLY_KEEP_HOURS + 1, [10, 12, 13, 5, 1])
        self.assertEqual(e["d"][0][:4], [1000 // 24, 10, 12, 5])


class TreeTest(unittest.TestCase):
    # one split on feature 0 at 1.0: left leaf -1, right leaf +1; root value 0
    TREE = [[0, 1.0, 1, 2, 1, 2, 0.0], [-1.0], [1.0]]

    def test_walk_and_attribution(self):
        c = [0.0]
        self.assertEqual(engine.predict([self.TREE], [0.5], c), -1.0)
        self.assertEqual(c, [-1.0])
        self.assertEqual(engine.predict([self.TREE], [2.0]), 1.0)

    def test_missing_goes_default_side(self):
        self.assertEqual(engine.predict([self.TREE], [None]), -1.0)
        right = [[0, 1.0, 1, 2, 0, 2, 0.0], [-1.0], [1.0]]
        self.assertEqual(engine.predict([right], [None]), 1.0)

    def test_missing_type_none_reads_zero(self):
        t = [[0, -0.5, 1, 2, 1, 0, 0.0], [-1.0], [1.0]]
        self.assertEqual(engine.predict([t], [None]), 1.0)  # 0 > -0.5


class BuildTest(unittest.TestCase):
    def history(self, cheap_now):
        now = 500000
        pts = []
        for h in range(now - 240, now + 1):
            low = 1000 + (h % 5) * 10
            if cheap_now and h == now:
                low = 300
            pts.append([h, low, 1050, 200 - (h % 7), 1040 + (h % 5) * 10])
        other = [[h, 1100, 1150, 150, 1120] for h in range(now - 240, now + 1)]
        return now, {0: {"7": {"114": {"h": pts}, "111": {"h": other}}}}

    def test_records_and_buys(self):
        now, hist = self.history(cheap_now=True)
        items = {"7": ["Thing", "COMMON", "Trade Goods", "Herb", "", 20]}
        out = engine.build(hist, 1, [(114, "Horde"), (111, "Alliance")], now, items, {"7": 10},
                           {"Horde": 0.05, "Alliance": 0.05}, spec=set())
        rec = out["items"]["7"]["114"]
        self.assertEqual(len(rec), len(out["fields"]))
        self.assertTrue(rec[1] <= rec[0] <= rec[2])
        self.assertTrue(500 < rec[0] < 2000)
        buy = out["buys"]["114"]
        self.assertEqual([b[0] for b in buy], [7])
        self.assertEqual(buy[0][1], 300)

    def test_no_buy_without_discount(self):
        now, hist = self.history(cheap_now=False)
        out = engine.build(hist, 1, [(114, "Horde")], now, {"7": ["Thing", "COMMON", "Trade Goods", "", "", 20]},
                           {"7": 10}, {"Horde": 0.05}, spec=set())
        self.assertEqual(out["buys"]["114"], [])

    def test_shock_pauses_buys_and_widens_ranges(self):
        now, hist = self.history(cheap_now=True)
        items = {"7": ["Thing", "COMMON", "Trade Goods", "Herb", "", 20]}
        args = (hist, 1, [(114, "Horde"), (111, "Alliance")], now, items, {"7": 10}, {"Horde": 0.05, "Alliance": 0.05})
        base = engine.build(*args, spec=set())
        out = engine.build(*args, spec=set(), shock={"7": [now - 20, -1, "More herbs", "note"]})
        self.assertEqual(out["buys"]["114"], [])
        self.assertEqual(out["shocks"]["7"][4], [114, 111])
        a, b = base["items"]["7"]["114"], out["items"]["7"]["114"]
        self.assertLess(b[1], b[0])
        self.assertGreater((b[2] - b[1]) / b[0], (a[2] - a[1]) / a[0])

    def test_shock_three_day_call_stays_put(self):
        now, hist = self.history(cheap_now=False)
        items = {"7": ["Thing", "COMMON", "Trade Goods", "Herb", "", 20]}
        args = (hist, 1, [(114, "Horde")], now, items, {"7": 10}, {"Horde": 0.05})
        out = engine.build(*args, spec=set(), shock={"7": [now - 100, -1, "More herbs", "note"]})
        rec = out["items"]["7"]["114"]
        self.assertEqual(rec[6], 0.0)                     # 3-day move: none
        self.assertTrue(rec[4] <= rec[3] <= rec[5])

    def test_crates_bought_only_at_grade_a(self):
        now, hist = self.history(cheap_now=True)
        args = (hist, 1, [(114, "Horde"), (111, "Alliance")], now)
        rest = ({"7": 10}, {"Horde": 0.05, "Alliance": 0.05})
        herb = engine.build(*args, {"7": ["Thing", "COMMON", "Trade Goods", "Herb", "", 20]}, *rest, spec=set())
        crate = engine.build(*args, {"7": ["Waylaid Crate: Thing", "COMMON", "Trade Goods", "Herb", "", 20]}, *rest, spec=set())
        grade = herb["buys"]["114"][0][5]
        self.assertEqual(len(crate["buys"]["114"]), 1 if grade == "A" else 0)
        b = crate["items"]["7"]["114"]
        h = herb["items"]["7"]["114"]
        self.assertGreaterEqual(b[5] - b[4], h[5] - h[4])  # wider 3-day range for crates

    def test_tomorrow_sits_between_now_and_fair(self):
        now, hist = self.history(cheap_now=False)
        out = engine.build(hist, 1, [(114, "Horde")], now, {"7": ["Thing", "COMMON", "Trade Goods", "", "", 20]},
                           {"7": 10}, {"Horde": 0.05}, spec=set())
        rec = out["items"]["7"]["114"]
        lx = engine.series(hist[0]["7"]["114"], now)[0][-1]
        lo, hi = sorted((math.exp(lx), rec[0]))
        self.assertTrue(lo - 1 <= rec[8] <= hi + 1)

    def test_bias_track_and_correction(self):
        now, hist = self.history(cheap_now=False)
        args = (hist, 1, [(114, "Horde")], now, {"7": ["Thing", "COMMON", "Trade Goods", "", "", 20]}, {"7": 10}, {"Horde": 0.05})
        raw = {}
        base = engine.build(*args, spec=set(), raw_out=raw)
        self.assertIn(("7", 114), raw)
        trk = engine.track(None, raw, now)
        self.assertEqual(len(trk["snaps"]), 1)
        self.assertEqual(len(engine.track(trk, raw, now + 5)["snaps"]), 1)    # too soon for another
        self.assertEqual(len(engine.track(trk, raw, now + 24)["snaps"]), 2)
        # a forecast that came in 10% high, across enough items and snapshots, is pulled down by the 3% cap
        snaps = [{"h": now - 30 - 24 * k, "p": {"114": {str(i): [0.0, 0.0, math.log(1100)] for i in range(150)}}} for k in range(3)]
        flat = {0: {str(i): {"114": {"h": [[h, 1000, 1000, 50, 1000] for h in range(now - 200, now + 1)]}} for i in range(150)}}
        b = engine.bias({"snaps": snaps}, flat, 1, now)
        self.assertEqual(b["24"]["114"], engine.BIAS_CAP)
        self.assertEqual(b["snaps"], 3)
        out = engine.build(*args, spec=set(), bias=b)
        self.assertAlmostEqual(out["items"]["7"]["114"][0] / base["items"]["7"]["114"][0], math.exp(-engine.BIAS_CAP), places=2)
        self.assertEqual(engine.bias(None, flat, 1, now)["24"], {})

    def test_shock_reads_only_hours_after_the_change(self):
        now = 500000
        pts = [[h, 2000 if h < now - 30 else 1000, 2000, 100, 2000 if h < now - 30 else 1000] for h in range(now - 240, now + 1)]
        e = {"h": pts}
        lx, lmin, lq, Qf = engine.series(e, now)
        self.assertLess(engine.base_features(lx, lmin, lq, Qf)["dev7d"], -0.5)   # half its 7-day price: "cheap"
        f = engine.base_features(*engine.series(e, now, since=now - 30), post=31)
        self.assertAlmostEqual(f["dev7d"], 0.0)                                   # typical since the change

    def test_shocks_from_notes_and_products(self):
        now = 500000
        pn = {"notes": [
            {"d": "2026-12-17", "seen": now - 10, "items": [
                {"id": 1, "name": "Herb", "role": "group", "dir": -1, "conf": "medium", "why": "More herbs"},
                {"id": 2, "name": "Food", "role": "group", "dir": 1, "conf": "low", "why": "Less food"}]},
            {"d": "2026-11-01", "seen": now - 24 * 30, "items": [
                {"id": 3, "name": "Old", "role": "item", "dir": 1, "conf": "medium", "why": "x"}]}]}
        recipes = {"recipes": {"9": ["Flask", "Alchemy", 5, 1, [[1, 10], [4, 1]]]}}
        got = engine.shocks(pn, recipes, now, lambda i: 10)
        self.assertEqual(sorted(got), ["1", "5"])          # low-confidence and old notes don't reset
        self.assertEqual(got["5"][3], "product")
        self.assertEqual(engine.note_hour({"d": "2026-12-17"}), 20804 * 24 + 24)
        self.assertIn("3", engine.shocks(pn, recipes, now, lambda i: 10, days=None))

    def test_rsi_matches_known_values(self):
        self.assertIsNone(engine._rsi([0.0] * 5))
        up = engine._rsi([i * 0.01 for i in range(40)])
        self.assertGreater(up, 90)


if __name__ == "__main__":
    unittest.main()


class ReadersTest(unittest.TestCase):
    def test_bulletin_outlook_ranks_busy_items(self):
        import bulletin
        eng = {"items": {"1": {"114": [100, 90, 110, 130, 0, 0, 0.3, []]},
                         "2": {"114": [100, 90, 110, 80, 0, 0, -0.2, []]},
                         "3": {"114": [100, 90, 110, 200, 0, 0, 0.7, []]},     # too few sales
                         "4": {"114": [100, 90, 110, 102, 0, 0, 0.02, []]}}}   # under 5%
        liq = {"houses": [114], "items": {"1": [[50, 0.8]], "2": [[40, 0.7]], "3": [[2, 0.5]], "4": [[90, 0.9]]}}
        out = bulletin.outlook(eng, liq, [114], {114: 0})
        self.assertEqual([r[0] for r in out["114"]["up"]], [1])
        self.assertEqual([r[0] for r in out["114"]["down"]], [2])
        self.assertAlmostEqual(out["114"]["up"][0][1], 0.3)

    def test_crafting_sells_at_fair_price(self):
        import crafting
        rec = ["Thing", "Alchemy", 9, 1, [[5, 2]]]
        lad = {5: [[100, 50, 5]], 9: [[1000, 10, 2]]}
        plain = crafting.calc_recipe(rec, lad, {}, 0.05, 10.0, False)
        fair = crafting.calc_recipe(rec, lad, {}, 0.05, 10.0, False, fair=1200)
        self.assertEqual(plain[1], int(999 * 0.95))
        self.assertEqual(fair[1], int(1200 * 0.95))
        self.assertTrue(fair[6] & 8)

    def test_fair_prices_map(self):
        self.assertEqual(engine.fair_prices({"items": {"7": {"114": [55, 1, 2, 3, 4, 5, 0, []]}}}), {114: {7: 55}})
