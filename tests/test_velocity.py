import sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collector"))
import velocity as v
import crafting as cr

SOLD, VALUE, SURE, EXPIRED, CANCELLED, ADDED = range(6)
SELL0 = 6
CUT0 = 6 + v.N_SELL


def com(aid, item, price, qty, tl="LONG"):
    return {"id": aid, "item": {"id": item}, "unit_price": price, "quantity": qty, "time_left": tl}


def gear(aid, item, buyout, tl="LONG"):
    return {"id": aid, "item": {"id": item}, "buyout": buyout, "quantity": 1, "time_left": tl}


class Diff(unittest.TestCase):
    def run_two(self, first, second, gap=1):
        s0, f0 = v.diff(None, v.compact(first), 100)
        self.assertEqual(f0, {})
        return v.diff(s0, v.compact(second), 100 + gap)

    def test_commodity_rules(self):
        first = [
            com(1, 5, 10, 20),                # shrinks to 7: 13 sold for certain
            com(2, 5, 12, 5, "VERY_LONG"),    # vanishes, at/below cheapest survivor (10)? no, 12 > 10
            com(3, 5, 9, 4),                  # vanishes, cheaper than survivor: sold
            com(4, 5, 30, 5, "SHORT"),        # vanishes from SHORT: expired
            com(5, 6, 50, 2, "MEDIUM"),       # vanishes from MEDIUM: expired
        ]
        second = [com(1, 5, 10, 7), com(6, 5, 11, 3)]
        state, flows = self.run_two(first, second)
        f = flows[5]
        self.assertEqual(f[SOLD], 13 + 4)
        self.assertEqual(f[VALUE], 13 * 10 + 4 * 9)
        self.assertEqual(f[SURE], 13)
        self.assertEqual(f[EXPIRED], 5)
        self.assertEqual(f[CANCELLED], 5)
        self.assertEqual(f[ADDED], 3)
        self.assertEqual(flows[6][EXPIRED], 2)
        self.assertEqual(state[6][5], 101)          # first seen this hour
        self.assertEqual(state[1][5], -1)           # first seen unknown (before tracking)

    def test_gear_rules(self):
        first = [gear(1, 7, 1000), gear(2, 7, 1200), gear(3, 7, 900_000), gear(4, 8, 500)]
        # 1 sells; 2 reposted cheaper as 9; 3 is an outlier (> 3x median) so cancelled; 4 sells
        second = [gear(9, 7, 1100)]
        _, flows = self.run_two(first, second)
        self.assertEqual(flows[7][SOLD], 1)          # only auction 1 (1000 is not above 1100)
        self.assertEqual(flows[7][CANCELLED], 2)
        self.assertEqual(flows[8][SOLD], 1)

    def test_time_to_sell_and_undercut(self):
        s, _ = v.diff(None, v.compact([com(1, 5, 50, 10)]), 100)
        # Hour 101: a new cheapest listing appears and is watched.
        s, _ = v.diff(s, v.compact([com(1, 5, 50, 10), com(2, 5, 40, 10)]), 101)
        self.assertEqual(s[2][6], 1)
        # Hour 103: undercut by a newer listing at 35 (2 hours after posting).
        s, f = v.diff(s, v.compact([com(1, 5, 50, 10), com(2, 5, 40, 10), com(3, 5, 35, 10)]), 103)
        self.assertEqual(f[5][CUT0 + v.hist_index(2)], 1)
        self.assertEqual(s[2][6], 0)
        # Hour 104: listing 3 sells (gone with time left, cheapest); 3 sold in 1 hour.
        s, f = v.diff(s, v.compact([com(1, 5, 50, 10), com(2, 5, 40, 10)]), 104)
        self.assertEqual(f[5][SOLD], 10)
        self.assertEqual(f[5][SELL0 + v.hist_index(1)], 1)
        self.assertEqual(f[5][CUT0 + v.N_CUT - 1], 1)  # it left without being undercut

    def test_rows_coverage_and_cache(self):
        e = {}
        flow = [1] * (v.ROW_LEN - 1)
        v.merge_rows(e, 10, flow)
        v.merge_rows(e, 10, flow)
        v.merge_rows(e, 11, flow)
        self.assertEqual(e["v"][0][:3], [10, 2, 2])
        v.merge_rows(e, 10 + v.KEEP_DAYS, flow)
        self.assertEqual([r[0] for r in e["v"]], [11, 18])
        cov = {}
        v.add_coverage(cov, 114, 10)
        v.add_coverage(cov, 114, 10)
        self.assertEqual(cov, {"114": [[10, 2]]})
        with tempfile.TemporaryDirectory() as d:
            p = str(Path(d) / "c.json.gz")
            cache = {114: {"hour": 5, "lm": "x", "state": {7: [1, 2, 3, 2, 1, -1, 0]}}}
            v.save_cache(p, cache)
            self.assertEqual(v.load_cache(p), cache)
        self.assertEqual(v.load_cache(None), {})

    def test_lone_troll_listing_not_a_sale(self):
        # Only one listing of item 9 is left after the others sold; a later troll-priced
        # listing that vanishes with nothing left to compare is cancelled, not sold.
        first = [com(1, 9, 100, 1), com(2, 9, 110, 1), com(3, 9, 120, 1), com(4, 9, 99999, 1)]
        _, flows = self.run_two(first, [])
        self.assertEqual(flows[9][SOLD], 3)
        self.assertEqual(flows[9][CANCELLED], 1)

    def test_pulled_expensive_stack_not_a_sale(self):
        # The cheap end is reposted under new ids and an expensive stack is pulled in the same
        # hour, with one dearer stack left up: the pulled stack is far above where the item
        # traded, so it was cancelled, not bought (Mote of Magic, Dec 10 2026).
        first = [com(1, 9, 5, 1000), com(2, 9, 6, 1000), com(3, 9, 2560, 1778), com(4, 9, 3000, 200)]
        second = [com(4, 9, 3000, 200), com(5, 9, 4, 2000)]
        _, flows = self.run_two(first, second)
        self.assertEqual(flows[9][SOLD], 2000)          # the 5c and 6c stacks
        self.assertEqual(flows[9][VALUE], 5 * 1000 + 6 * 1000)
        self.assertEqual(flows[9][CANCELLED], 1778)

    def test_market_totals_and_top_sellers(self):
        m = {}
        flows = {5: [3, 300, 1, 0, 0, 0] + [0] * (v.ROW_LEN - 7), 6: [1, 50, 0, 0, 0, 0] + [0] * (v.ROW_LEN - 7)}
        v.add_market(m, 114, 20, flows)
        v.add_market(m, 114, 20, flows)
        self.assertEqual(m, {"114": [[20, 2, 8, 700, 2]]})
        hist = {5: {"5": {"114": {"v": [[20, 6, 600] + [0] * (v.ROW_LEN - 3)]}}},
                6: {"6": {"114": {"v": [[20, 2, 100] + [0] * (v.ROW_LEN - 3)]}}}}
        top = v.top_sellers(hist, 114, 12, 20)
        self.assertEqual(top, [[5, 1200, 12.0], [6, 200, 4.0]])
        self.assertEqual(v.top_sellers(hist, 114, 0, 20), [])

    def test_hourly_sales_rows(self):
        e = {}
        v.merge_hourly(e, 100, 0)                       # nothing sold: no row
        self.assertNotIn("s", e)
        v.merge_hourly(e, 100, 3)
        v.merge_hourly(e, 101, 2)
        v.merge_hourly(e, 101, 4)                       # same hour again: replaced, not added
        self.assertEqual(e["s"], [[100, 3], [101, 4]])
        v.merge_hourly(e, 100 + v.SALES_KEEP_HOURS, 1)  # hour 100 falls out of the window
        self.assertEqual(e["s"], [[101, 4], [100 + v.SALES_KEEP_HOURS, 1]])
        v.prune_hourly(e, 101 + 2 * v.SALES_KEEP_HOURS)
        self.assertNotIn("s", e)
        e = {}
        v.merge_hourly(e, 100, 2, 5, 0)                 # sold and expired
        v.merge_hourly(e, 101, 0, 0, 3)                 # only cancelled: an "x" row, no "s" row
        v.merge_hourly(e, 102, 1)                       # only sold: no "x" row
        v.merge_hourly(e, 102, 1, 4, 1)                 # same hour again: replaced
        self.assertEqual(e["s"], [[100, 2], [102, 1]])
        self.assertEqual(e["x"], [[100, 5, 0], [101, 0, 3], [102, 4, 1]])
        v.prune_hourly(e, 102 + v.SALES_KEEP_HOURS)
        self.assertNotIn("x", e)
        hours = {}
        flows = {5: [3, 300, 1, 0, 0, 0] + [0] * (v.ROW_LEN - 7), 6: [1, 50, 0, 0, 0, 0] + [0] * (v.ROW_LEN - 7)}
        v.add_hour(hours, 114, 200, flows)
        v.add_hour(hours, 114, 201, {})                 # scanned, nothing sold: still listed
        self.assertEqual(hours, {"114": [[200, 4, 350], [201, 0, 0]]})

    def test_track_velocity_records_hours(self):
        import collect
        hist = {i: {} for i in range(collect.SHARDS)}
        cache, cov, hours = {}, {}, {}
        lm = lambda h: f"Thu, 10 Dec 2026 {h}:29:51 GMT"
        collect.track_velocity(hist, cache, cov, 114, [com(1, 5, 10, 20), com(2, 5, 12, 4, "SHORT")], lm(15), 0, hours=hours)
        collect.track_velocity(hist, cache, cov, 114, [com(1, 5, 10, 7)], lm(16), 0, hours=hours)
        snap = v.snapshot_hour(lm(16), 0)
        self.assertEqual(hist[5]["5"]["114"]["s"], [[snap, 13, 130]])   # units, copper paid
        self.assertEqual(hist[5]["5"]["114"]["x"], [[snap, 4, 0]])   # the SHORT stack ran out
        self.assertEqual(hours["114"], [[snap, 13, 130]])
        # A two-hour gap still counts for the day but not for the hour of day.
        collect.track_velocity(hist, cache, cov, 114, [com(1, 5, 10, 2)], lm(18), 0, hours=hours)
        self.assertEqual(hist[5]["5"]["114"]["s"], [[snap, 13, 130]])
        self.assertEqual(len(hours["114"]), 1)
        self.assertEqual(hist[5]["5"]["114"]["v"][0][1], 18)

    def test_snapshot_hour(self):
        self.assertEqual(v.snapshot_hour("Thu, 10 Dec 2026 15:29:51 GMT", 0), 1796916591 // 3600)
        self.assertEqual(v.snapshot_hour(None, 42), 42)


class Blend(unittest.TestCase):
    def test_market_value_is_sales_weighted(self):
        import collect
        hist = {i: {} for i in range(collect.SHARDS)}
        row = lambda day, sold, value: [day, sold, value] + [0] * (v.ROW_LEN - 3)
        hist[5 % collect.SHARDS]["5"] = {"114": {"v": [row(100, 15, 1500), row(101, 5, 500), row(90, 99, 1)]}}
        stats = {5: [80, 120, 130, 40, 4], 6: [10, 12, 12, 3, 1]}
        collect.blend_market(stats, hist, 114, 101)
        # 20 sold at 100 each in the last 7 days (day 90 is too old): half sales, half listings.
        self.assertEqual(stats[5], [80, 110, 130, 40, 4, 120, 100, 20])
        self.assertEqual(stats[6], [10, 12, 12, 3, 1, 12, None, 0])     # no sales: listing value

    def test_market_value_capped_at_listing_value(self):
        # Deviate Scale, Horde, Dec 12 2026: sold at 2.62s then 1.60s, now listed from 92c with
        # the cheapest 15% at 1.09s. Old sales must not hold market value above what it costs now.
        import collect
        hist = {i: {} for i in range(collect.SHARDS)}
        row = lambda day, sold, value: [day, sold, value] + [0] * (v.ROW_LEN - 3)
        hist[6470 % collect.SHARDS]["6470"] = {"114": {"v": [row(100, 298, 78216), row(101, 3724, 594812)]}}
        stats = {6470: [92, 109, 175, 1699, 245]}
        collect.blend_market(stats, hist, 114, 101)
        self.assertEqual(stats[6470][1], 109)
        self.assertEqual(stats[6470][5:], [109, 167, 4022])

    def test_busy_items_weight_recent_sales(self):
        import collect
        row = lambda day, sold, value, exp=0: [day, sold, value, 0, exp, 0] + [0] * (v.ROW_LEN - 6)
        rows = [row(99, 10, 2000), row(100, 10, 1000)]       # 200 each two days ago, 100 yesterday
        price, sold, through = collect.sale_price(rows, 101, None, 101 * 24)
        self.assertEqual((price, sold, through), (133, 20, 1.0))  # yesterday counts twice as much
        # A rising price: market value follows the recent sales, still under the listings.
        hist = {i: {} for i in range(collect.SHARDS)}
        hist[7] = {"7": {"114": {"v": [row(95, 100, 10000), row(100, 100, 20000)]}}}
        stats = {7: [210, 220, 230, 50, 5]}
        collect.blend_market(stats, hist, 114, 101, hour=101 * 24 + 6)
        self.assertEqual(stats[7][6], 150)                    # plain 7-day average, as shown
        self.assertEqual(stats[7][1], 199)                    # flat average would give 152

    def test_slow_items_average_every_kept_day(self):
        import collect
        row = lambda day, sold, value, exp=0: [day, sold, value, 0, exp, 0] + [0] * (v.ROW_LEN - 6)
        # 4 sales: 3 at 100 eight days ago... only the 7-day ones count as volume, but the price
        # uses all 8 kept days, with no recency, so the last odd sale doesn't set it.
        rows = [row(93, 3, 300), row(97, 2, 200), row(100, 1, 400)]
        price, sold, through = collect.sale_price(rows, 100, None, 100 * 24 + 20)
        self.assertEqual((price, sold), (150, 3))

    def test_low_sell_through_trusts_sales_more(self):
        import collect
        self.assertAlmostEqual(collect.sales_weight(20, 0.9), 0.5)
        self.assertAlmostEqual(collect.sales_weight(20, None), 0.5)
        self.assertAlmostEqual(collect.sales_weight(20, 0.05), 0.8)   # 20 sold vs 5, not 20
        self.assertAlmostEqual(collect.sales_weight(40, 0.25), 0.8)   # 40 vs 10
        self.assertAlmostEqual(collect.sales_weight(6, 0.05), 6 / 26)  # thin sample: still k = 20
        row = lambda day, sold, value, exp=0: [day, sold, value, 0, exp, 0] + [0] * (v.ROW_LEN - 6)
        # Listed at 40s, but 120 sold at 80c and 3 of 4 listings expire: k = 10.
        hist = {i: {} for i in range(collect.SHARDS)}
        hist[9] = {"9": {"114": {"v": [row(100, 120, 9600, 360)]}}}
        stats = {9: [4000, 4000, 4000, 10, 10]}
        collect.blend_market(stats, hist, 114, 100)
        self.assertEqual(stats[9][1], round(120 / 130 * 80 + 10 / 130 * 4000))  # flat k = 20: 641


    def test_day_far_above_listing_left_out(self):
        import collect
        hist = {i: {} for i in range(collect.SHARDS)}
        row = lambda day, sold, value: [day, sold, value] + [0] * (v.ROW_LEN - 3)
        # Day 100: 10,000 units at 25s each (misread); day 101: 500 units at 5c. Listed at 6c.
        hist[7 % collect.SHARDS]["7"] = {"114": {"v": [row(100, 10000, 25_000_000), row(101, 500, 2500)]}}
        stats = {7: [5, 6, 6, 9000, 10]}
        collect.blend_market(stats, hist, 114, 101)
        self.assertEqual(stats[7][6:8], [5, 500])
        self.assertEqual(stats[7][1], 5)                # 500/(500+20) of 5c + the rest of 6c


class Crafting(unittest.TestCase):
    def test_ladder_and_buy_cost(self):
        lad = cr.ladders([com(1, 5, 10, 3), com(2, 5, 10, 2), com(3, 5, 20, 10), gear(4, 6, 500)])
        self.assertEqual(lad[5], [[10, 5, 2], [20, 10, 1]])
        self.assertEqual(lad[6], [[500, 1, 1]])
        self.assertEqual(cr.buy_cost(lad[5], 7), 5 * 10 + 2 * 20)
        self.assertIsNone(cr.buy_cost(lad[5], 16))

    def test_calc_recipe_profit_and_make(self):
        # Product 100 sells at 1000 (we list at 999); reagent 5: 2 per craft from a thin book.
        lad = {100: [[1000, 4, 4]], 5: [[100, 6, 1], [450, 100, 1]]}
        rec = ["Thing", "Tailoring", 100, 1.0, [[5, 2]]]
        row = cr.calc_recipe(rec, lad, {}, 0.05, 10.0, False)
        cost, sell, profit, spd, make, make_profit, flags = row
        self.assertEqual((cost, sell, profit, flags), (200, int(999 * 0.95), int(999 * 0.95) - 200, 0))
        # Crafts 1-3 use 100c reagents; craft 4 needs 2 at 450 (900) > 949 sale? 949 > 900, still pays;
        # craft 5 also 900. Capped by 10 sold/day -> 10 crafts, each paying.
        self.assertEqual(make, 10)
        self.assertEqual(make_profit, 10 * sell - cr.buy_cost(lad[5], 20))
        # A pricier second tier stops it after 3 crafts.
        lad[5] = [[100, 6, 1], [600, 100, 1]]
        self.assertEqual(cr.calc_recipe(rec, lad, {}, 0.05, 10.0, False)[4], 3)

    def test_calc_flags_and_exclusions(self):
        rec = ["Thing", "Tailoring", 100, 1.0, [[5, 2], [2320, 1]]]
        self.assertIsNone(cr.calc_recipe(rec, {}, {}, 0.05, 1.0, True))           # bind on pickup
        self.assertIsNone(cr.calc_recipe(["Ench", "Enchanting", None, 1.0, [[5, 1]]], {}, {}, 0.05, 1.0, False))
        row = cr.calc_recipe(rec, {5: [[10, 5, 1]]}, {2320: 10}, 0.05, None, False)
        self.assertEqual(row[0], 30)                     # 2 x 10 + vendor thread 10
        self.assertEqual(row[6], 2 | 4)                  # product not listed, no sales data
        self.assertIsNone(row[2])

    def test_parse_skills(self):
        payload = {"recipes": [
            {"recipe": 54827, "product": 250615, "skill": 260, "yellow": 280, "grey": 305},
            {"recipe": None, "product": 2996, "skill": None, "yellow": 25, "grey": 50},
            {"recipe": 9, "product": 9, "skill": None, "yellow": None, "grey": None},
        ]}
        sk = cr.parse_skills(payload)
        self.assertEqual(sk["54827"], [260, 280, 305])
        self.assertEqual(sk["p2996"], [None, 25, 50])
        self.assertNotIn("9", sk)
        book = {"skills": sk}
        self.assertEqual(cr.skill_for(book, "2359", 2996), [None, 25, 50])   # matched by product
        self.assertEqual(cr.skill_for(book, "54827", 1), [260, 280, 305])
        self.assertIsNone(cr.skill_for(book, "1", None))

    def test_parse_recipe(self):
        data = {"name": "Bolt of Linen Cloth", "crafted_item": {"id": 2996, "name": "Bolt of Linen Cloth"},
                "reagents": [{"reagent": {"id": 2589, "name": "Linen Cloth"}, "quantity": 2}],
                "crafted_quantity": {"value": 1.0}}
        rec, names = cr.parse_recipe(data, "Tailoring")
        self.assertEqual(rec, ["Bolt of Linen Cloth", "Tailoring", 2996, 1.0, [[2589, 2]]])
        self.assertEqual(names[2589], "Linen Cloth")


if __name__ == "__main__":
    unittest.main()
