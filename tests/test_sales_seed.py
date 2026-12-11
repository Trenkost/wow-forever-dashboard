import json, sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collector"))
import sales_seed as ss
import collect
import invest

TODAY = 20432


def wa_page(sales, market=300000):
    props = {"props": {"pageProps": {"v2": {"row": {"market_value": market, "sales_7d": sales}}}}}
    return f'<html><script id="__NEXT_DATA__" type="application/json">{json.dumps(props)}</script></html>'


UMBRAL = {"fields": ["id", "bkey", "sfx", "name", "sold_per_day", "sale_rate", "avg_sale"],
          "rows": [[12360, "", "", "Arcanite Bar", 233.1, 0.837, 342108],
                   [12360, "123", "of the Bear", "Arcanite Bar", 1.0, 0.1, 5],   # variant: skipped
                   [2589, "", "", "Linen Cloth", None, None, None]]}            # no TSM data: skipped


def empty_history(*ids):
    h = {i: {} for i in range(collect.SHARDS)}
    for i in ids:
        h[i % collect.SHARDS][str(i)] = {}
    return h


class Parse(unittest.TestCase):
    def test_tsm_rows(self):
        self.assertEqual(ss.tsm_rows(UMBRAL), {12360: [233.1, 0.837, 342108]})
        self.assertEqual(ss.tsm_rows({"fields": ["id"], "rows": [[1]]}), {})

    def test_wa_sales(self):
        s = ss.wa_sales(wa_page({"sold_units": 70, "expired_units": 30, "sold_per_day": 10, "sell_through_pct": 70}))
        self.assertEqual((s["sold"], s["expired"], s["spd"], s["through"], s["mkt"]), (70, 30, 10, 0.7, 300000))
        self.assertIsNone(ss.wa_sales(wa_page(None)))
        self.assertIsNone(ss.wa_sales("<html>no data</html>"))

    def test_wa_sales_fills_missing_fields(self):
        s = ss.wa_sales(wa_page({"sold_units": 14, "expired_units": 6}))
        self.assertEqual((s["spd"], s["through"]), (2, 0.7))


class Refresh(unittest.TestCase):
    def run_refresh(self, history, own=None, pages=None, fail=False):
        calls = []

        def http_get(url, headers, retries=1, timeout=30):
            calls.append(url)
            if fail:
                raise RuntimeError("down")
            item = int(url.rsplit("-", 1)[1])
            return (pages or {}).get(item, "<html></html>").encode(), {}
        ss.refresh(history, collect.SHARDS, [(114, "Horde"), (117, "Blackwater")], {114: UMBRAL, 117: UMBRAL},
                   [12360, 2589], "us", 2, TODAY, http_get, "test", own or {}, log=lambda *a: None, sleep=lambda s: None)
        return calls

    def test_wa_wins_over_tsm_and_blackwater_uses_tsm(self):
        h = empty_history(12360, 2589)
        page = wa_page({"sold_units": 70, "expired_units": 30, "sold_per_day": 10, "sell_through_pct": 70})
        calls = self.run_refresh(h, pages={12360: page})
        e = h[12360 % collect.SHARDS]["12360"]
        self.assertEqual(e["114"]["sd"], [TODAY, 10, 0.7, 0.3, 342108, "wa"])
        self.assertEqual(e["117"]["sd"], [TODAY, 233.1, 0.837, None, 342108, "tsm"])
        self.assertTrue(all("pve-forever-us/horde/" in u for u in calls))  # no Blackwater pages
        # Linen had no sales on the page: remembered, so not fetched again today.
        self.assertEqual(h[2589 % collect.SHARDS]["2589"]["114"]["wa_try"], TODAY)
        self.assertEqual(self.run_refresh(h, pages={12360: page}), [])
        # A later TSM refresh keeps the fresh WoWAuctions row.
        ss.set_tsm(h, collect.SHARDS, 114, ss.tsm_rows(UMBRAL), TODAY)
        self.assertEqual(e["114"]["sd"][5], "wa")

    def test_skips_houses_with_enough_own_data(self):
        h = empty_history(12360)
        calls = self.run_refresh(h, own={114: 72, 117: 72})
        self.assertEqual(calls, [])
        self.assertNotIn("114", h[12360 % collect.SHARDS]["12360"])

    def test_stops_on_errors(self):
        h = empty_history(12360, 2589)
        calls = self.run_refresh(h, fail=True)
        self.assertEqual(len(calls), 1)
        self.assertEqual(h[12360 % collect.SHARDS]["12360"]["114"]["sd"][5], "tsm")


class Effective(unittest.TestCase):
    def test_own_data_takes_over(self):
        e = {"sd": [TODAY, 5, 0.5, None, 100, "tsm"]}
        self.assertEqual(ss.effective(e, 10, TODAY), e["sd"])
        self.assertIsNone(ss.effective(e, ss.OWN_MIN_HOURS, TODAY))
        self.assertIsNone(ss.effective({"sd": [TODAY - 5, 5, 0.5, None, 100, "tsm"]}, 10, TODAY))


class Consumers(unittest.TestCase):
    def test_blend_market_uses_seed_then_own(self):
        h = empty_history(12360)
        h[12360 % collect.SHARDS]["12360"]["114"] = {"sd": [TODAY, 10, 0.7, 0.3, 200, "wa"]}
        stats = {12360: [90, 100, 100, 5, 2]}
        collect.blend_market(stats, h, 114, TODAY, own_hours=10)
        # 70 sold in 7 days: weight 70/90 on the 200 sale average.
        self.assertEqual(stats[12360][5:], [100, 200, 70, "wa"])
        self.assertEqual(stats[12360][1], round(70 / 90 * 200 + 20 / 90 * 100))
        stats = {12360: [90, 100, 100, 5, 2]}
        collect.blend_market(stats, h, 114, TODAY, own_hours=100)
        self.assertEqual(stats[12360][5:], [100, None, 0])

    def test_blend_market_ignores_far_off_seed_price(self):
        # Fused Wiring, Horde: listed at ~4g, TSM's US price 13s, our own sales ~2.2g.
        h = empty_history(7191)
        e = h[7191 % collect.SHARDS]["7191"]["114"] = {"sd": [TODAY, 858, 0.84, 0.16, 1330, "wa"]}
        stats = {7191: [39997, 39997, 49590, 69, 11]}
        collect.blend_market(stats, h, 114, TODAY, own_hours=8)
        self.assertEqual(stats[7191][1], 39997)          # seed price 30x off: listings only
        self.assertIsNone(stats[7191][6])
        e["v"] = [[TODAY, 137, 3020863] + [0] * 17]
        stats = {7191: [39997, 39997, 49590, 69, 11]}
        collect.blend_market(stats, h, 114, TODAY, own_hours=8)
        self.assertEqual(stats[7191][6], 22050)          # our own sale average in this house
        self.assertEqual(stats[7191][7], 6006)           # volume still from the seed
        self.assertEqual(collect.own_sale_avg(h, 7191, 114, TODAY), 22050)

    def test_sold_per_day_and_market(self):
        h = empty_history(12360, 2589)
        h[12360 % collect.SHARDS]["12360"]["114"] = {"sd": [TODAY, 10, 0.7, 0.3, 200, "wa"]}
        h[2589 % collect.SHARDS]["2589"]["114"] = {"sd": [TODAY, 4, 0.9, None, 50, "tsm"]}
        src = {}
        out = collect.sold_per_day(h, {"114": [[TODAY, 3]]}, [114, 117], TODAY, sources=src)
        self.assertEqual(out[114], {12360: 10, 2589: 4})
        self.assertIsNone(out[117])
        self.assertEqual(src, {114: "seed"})
        m = collect.seed_market(h, 114, TODAY)
        self.assertEqual(m["value"], 2200)
        self.assertEqual(m["top"][0], [12360, 2000, 10])
        self.assertEqual(m["src"], {"wa": 1, "tsm": 1})

    def test_demand_from_seed(self):
        e = {"sd": [TODAY, 10, 0.7, 0.3, 200, "wa"]}
        d = invest.demand(e, 5, TODAY)
        self.assertEqual((d["kind"], d["src"], d["sold"]), ("real", "wa", 10))
        thin = invest.demand({"sd": [TODAY, 10, 0.3, 0.6, 200, "wa"]}, 5, TODAY)
        self.assertEqual(thin["kind"], "thin")
        self.assertIsNone(invest.demand({}, 5, TODAY))



class SplitTsm(unittest.TestCase):
    def entry(self, sold_h, sold_b, src_b="tsm"):
        v = lambda n: [[100, n] + [0] * 18]
        return {"114": {"v": v(sold_h), "sd": [100, 188.0, 0.8, None, 5000, "tsm"]},
                "117": {"v": v(sold_b), "sd": [100, 188.0, 0.8, None, 5000, src_b]}}

    def test_split_by_own_share_and_rerun(self):
        hist = {0: {"15409": self.entry(90, 10)}}
        self.assertEqual(ss.split_tsm(hist, [114, 117], 100), 1)
        h, b = hist[0]["15409"]["114"]["sd"], hist[0]["15409"]["117"]["sd"]
        self.assertEqual((h[1], b[1]), (338.4, 37.6))   # 188 x 2 houses x 90% / 10%
        self.assertEqual((h[6], b[6]), (188.0, 188.0))  # region figure kept
        ss.split_tsm(hist, [114, 117], 100)              # hourly rerun: no compounding
        self.assertEqual(hist[0]["15409"]["117"]["sd"][1], 37.6)

    def test_too_few_own_sales_keeps_region_figure(self):
        hist = {0: {"15409": self.entry(3, 1)}}
        hist[0]["15409"]["117"]["sd"] += [99.0]          # split earlier; now under the minimum
        self.assertEqual(ss.split_tsm(hist, [114, 117], 100), 0)
        self.assertEqual(hist[0]["15409"]["117"]["sd"], [100, 99.0, 0.8, None, 5000, "tsm"])

    def test_wa_rows_untouched(self):
        hist = {0: {"2589": self.entry(50, 50, src_b="wa")}}
        ss.split_tsm(hist, [114, 117], 100)
        self.assertEqual(hist[0]["2589"]["117"]["sd"], [100, 188.0, 0.8, None, 5000, "wa"])
        self.assertEqual(hist[0]["2589"]["114"]["sd"][1], 188.0)  # 188 x 2 x 50%


if __name__ == "__main__":
    unittest.main()
