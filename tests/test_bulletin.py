import calendar, sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collector"))
import bulletin
import bulletin_text

H = lambda y, mo, d, hh: calendar.timegm((y, mo, d, hh, 0, 0)) // 3600   # UTC hour number
HOUSES = [(114, "Horde"), (111, "Alliance")]
ITEMS = {"1": ["Black Lotus", "UNCOMMON", "Trade Goods", "Herb", ""], "2": ["Arcane Crystal", "UNCOMMON", "Trade Goods", "Metal & Stone", ""],
         "3": ["Absurd Thing", "COMMON", "Miscellaneous", "Junk", ""]}


def series(start, end, low, mkt, units, low2=None, mkt2=None, units2=None):
    """Hourly points from start to end, switching to the second prices at the end."""
    pts = [[h, low, mkt, units] for h in range(start, end)]
    return pts + [[end, low2 or low, mkt2 or mkt, units2 or units]]


class Cross(unittest.TestCase):
    def test_blackwater_premium_and_routes(self):
        houses = [(114, "Horde"), (117, "Blackwater")]
        px = {1: {114: (900, 1000, 100), 117: (1150, 1200, 50)},   # Blackwater 20% dearer; 1200 x 0.85 / 900 = +13%
              2: {114: (1000, 1000, 100)}}                          # Horde only: no comparison
        c = bulletin.cross_house(px, houses)
        self.assertEqual(c["premium"], {"114": 0.2})
        self.assertEqual(c["gaps"][0][:3], [1, 114, 117])
        self.assertAlmostEqual(c["gaps"][0][5], 0.1333, places=3)
        self.assertEqual(bulletin.cross_house(px, [(114, "Horde"), (111, "Alliance")]), {})


class Index(unittest.TestCase):
    def test_links_through_a_recording_break(self):
        end = H(2026, 12, 11, 20)
        hist, liq = {"0": {}}, {"houses": [114], "items": {}}
        for i in range(30):   # 30 liquid items; at end-10 every price is recorded 40% higher (a collector change)
            k = str(i + 1)
            hist["0"][k] = {"114": {"h": [[h, 100, 100 * (1.4 if h >= end - 10 else 1) * (1.01 if h == end else 1), 50] for h in range(end - 30, end + 1)]}}
            liq["items"][k] = [[100, 0.9, "s"]]
        idx = bulletin.index_series(hist, [(114, "Horde")], liq, end, 24)["114"]
        self.assertAlmostEqual(idx[-2][1], 1.0, places=3)    # flat through the break
        self.assertAlmostEqual(idx[-1][1], 1.01, places=3)   # a real 1% move still shows
        hist["0"]["1"]["114"]["h"][-1][2] = 300               # one item tripling is not a break
        idx = bulletin.index_series(hist, [(114, "Horde")], liq, end, 24)["114"]
        self.assertGreater(idx[-1][1], 1.04)


class Ranking(unittest.TestCase):
    def test_fresh_hotfixes_rank_near_the_top(self):
        end = H(2026, 12, 12, 14)
        note = {"d": "2026-12-12", "items": [[1, 1, 0.1, 114, 3000, None, None, 50000]]}   # +10%, 15,000g a day
        fresh = bulletin.hotfix_score(note, end)
        self.assertGreater(fresh, bulletin.mover_score([2, 50000, 75000, 0.5, 3000]))      # beats a +50% busy mover
        old = bulletin.hotfix_score({**note, "d": "2026-12-10"}, end)
        self.assertLess(old, fresh)

    def test_top_has_every_house_lead_then_the_strongest(self):
        st = lambda k, i, h: [k, f"{k} {i}", i, h]
        house = {"114": [(9.0, st("rise", 1, 114)), (8.0, st("fall", 2, 114)), (7.0, st("rise", 3, 114))],
                 "111": [(0.5, st("rise", 4, 111))]}                      # a quiet house still gets its lead in
        extra = [(6.0, st("hotfix", 5, None))]
        top = bulletin.top_stories(house, extra, n=4)
        self.assertEqual([x[1][2] for x in top], [1, 2, 3, 4])           # the quiet house's lead is kept
        self.assertEqual([x[1][2] for x in bulletin.top_stories(house, extra, n=5)], [1, 2, 3, 5, 4])

    def test_busy_markets_outrank_thin_big_moves(self):
        thin = [1, 1000, 2000, 1.0, 100]          # +100%, 100 sold a day at 10s: 10g a day
        busy = [2, 50000, 62500, 0.25, 3000]      # +25%, 3,000 a day at 5g: 15,000g a day
        self.assertGreater(bulletin.mover_score(busy), bulletin.mover_score(thin))
        small = [1, 114, 100, 500, 40000, 10, 1000]       # listings 5x, 1g a day
        big = [2, 114, 1000, 2000, 5000000, 3000, 50000]  # listings 2x, 15,000g a day
        self.assertGreater(bulletin.supply_score(big), bulletin.supply_score(small))


class Clock(unittest.TestCase):
    def test_central_offset_follows_us_dst(self):
        self.assertEqual(bulletin.central_offset(H(2026, 12, 11, 12) * 3600), -6)
        self.assertEqual(bulletin.central_offset(H(2026, 7, 1, 12) * 3600), -5)
        self.assertEqual(bulletin.central_offset(H(2026, 3, 8, 7) * 3600), -6)   # 1 AM CST, before the switch
        self.assertEqual(bulletin.central_offset(H(2026, 3, 8, 8) * 3600), -5)

    def test_editions_due_at_8_3_and_10_central(self):
        pm = H(2026, 12, 11, 21)   # 3 PM CST
        self.assertEqual(bulletin.due_edition(pm, set()), ("2026-12-11-pm", "Afternoon", H(2026, 12, 11, 14), pm))
        self.assertEqual(bulletin.due_edition(pm + 2, set())[0], "2026-12-11-pm")   # a late run still writes it
        self.assertIsNone(bulletin.due_edition(pm + 1, {"2026-12-11-pm"}))
        self.assertIsNone(bulletin.due_edition(pm + 4, set()))                     # too late: skip it
        am = H(2026, 12, 11, 14)   # 8 AM CST: overnight from 10 PM
        self.assertEqual(bulletin.due_edition(am, set())[2], H(2026, 12, 11, 4))
        self.assertEqual(bulletin.due_edition(H(2026, 7, 1, 13), set())[0], "2026-07-01-am")   # 8 AM CDT


class Edition(unittest.TestCase):
    def setUp(self):
        self.s, self.e = 1000, 1007
        hist = {0: {
            "1": {"114": {"h": series(990, 1007, 900, 1000, 400, 800, 1100, 1300)},
                  "111": {"h": series(990, 1007, 900, 1000, 400)}},
            "2": {"114": {"h": series(990, 1007, 2000, 2000, 100, 2000, 1500, 100)}},
            "3": {"114": {"h": series(990, 1007, 100, 100, 5, 9_999_999, 9_999_999, 5)}},   # one absurd listing
        }}
        liq = {"houses": [114, 111], "items": {"1": [[500, 0.8, "own"], [500, 0.8, "own"]], "2": [[300, 0.7, "own"], None],
                                                 "3": [[0.1, 0.1, "own"], None]}}
        self.ed = bulletin.build_edition(hist, ITEMS, HOUSES, liq, {"114": [[1003, 10, 5_000_000]]}, None, None, self.s, self.e)

    def test_movers_supply_and_story_order(self):
        mv = self.ed["movers"]["114"]
        self.assertEqual([r[0] for r in mv["up"]], [1])
        self.assertEqual([r[0] for r in mv["down"]], [2])
        self.assertEqual(self.ed["supply"][0][:4], [1, 114, 400, 1300])
        self.assertEqual(self.ed["stories"][0][0], "supply")           # listings tripled beats a 25% move
        self.assertIn("Black Lotus", self.ed["headline"])
        self.assertEqual(len(self.ed["stories"][0][4]), 18)             # its price chart, 48 hours

    def test_absurd_listing_stays_out(self):
        self.assertNotIn(3, [r[0] for r in self.ed["movers"]["114"]["up"]])
        horde = self.ed["houses"][0]
        self.assertLess(horde["listed"][1], 10_000_000)                 # gold listed ignores items that never sell

    def test_hotfix_items_get_a_move_even_when_thinly_traded(self):
        hist = {0: {"2": {"114": {"h": series(990, 1007, 2000, 2000, 2, 2000, 2400, 2)}}}}
        liq = {"houses": [114, 111], "items": {"2": [[0.5, 1.0, "own"], None]}}
        patch = {"notes": [{"d": "1970-02-11", "text": "Arcane Crystal changed.", "items": [{"id": 2, "dir": -1, "move": None}]}]}
        ed = bulletin.build_edition(hist, ITEMS, HOUSES, liq, {}, None, patch, 1000, 1007)
        self.assertEqual(ed["hotfix"][0]["items"][0][:5], [2, -1, 0.2, 114, 0.5])

    def test_stories_need_sales_not_expiries(self):
        vh = {"114": [[h, 10, 1000] for h in range(1001, 1008)]}           # every hour of the window scanned
        hist = {0: {
            "1": {"114": {"h": series(990, 1007, 900, 1000, 400, 1200, 1300, 380), "s": [[1003, 30], [1005, 20]]}},
            "2": {"114": {"h": series(990, 1007, 900, 1000, 400, 1200, 1300, 380)}},          # same rise, nothing sold
            "4": {"114": {"h": series(990, 1007, 900, 1000, 400, 900, 1000, 40), "s": [[1004, 10]]}},   # 360 gone, 10 sold
        }}
        liq = {"houses": [114, 111], "items": {k: [[150, 0.8, "own"], None] for k in ("1", "2", "4")}}
        ed = bulletin.build_edition(hist, ITEMS, HOUSES, liq, vh, None, None, 1000, 1007)
        self.assertEqual([r[0] for r in ed["movers"]["114"]["up"]], [1])
        self.assertEqual(ed["movers"]["114"]["up"][0][5], 50)                 # units sold in the window
        self.assertNotIn(4, [r[0] for r in ed["supply"]])
        self.assertEqual(sorted((r[0], r[1]) for r in ed["held"]), [("price", 2), ("supply", 4)])
        # with too few hours scanned, sales can't be judged and nothing is held back
        ed = bulletin.build_edition(hist, ITEMS, HOUSES, liq, {"114": vh["114"][:2]}, None, None, 1000, 1007)
        self.assertEqual(sorted(r[0] for r in ed["movers"]["114"]["up"]), [1, 2])

    def test_buyer_wording_only_when_sales_drove_it(self):
        vh = {"114": [[h, 10, 1000] for h in range(1001, 1008)]}
        day = 1007 // 24
        mk = lambda v: {0: {"1": {"114": {"h": series(990, 1007, 900, 1000, 400, 1200, 1300, 380),
                                           "s": [[1003, 30], [1005, 20]], "v": v}}}}
        liq = {"houses": [114, 111], "items": {"1": [[150, 0.8, "own"], None]}}   # pace: 150 x 7/24 = 44 < 50 sold
        ed = bulletin.build_edition(mk([[day, 50, 0, 0, 10, 0, 0]]), ITEMS, HOUSES, liq, vh, None, None, 1000, 1007)
        r = ed["movers"]["114"]["up"][0]
        self.assertEqual(r[6], 1)
        self.assertEqual(bulletin.mover_kind(r), "rise_demand")
        # same rise, but most units leaving that day expired: the story stays, in price-only words
        ed = bulletin.build_edition(mk([[day, 50, 0, 0, 200, 0, 0]]), ITEMS, HOUSES, liq, vh, None, None, 1000, 1007)
        r = ed["movers"]["114"]["up"][0]
        self.assertEqual((r[6], bulletin.mover_kind(r)), (0, "rise"))
        # selling under the usual pace: no buyer wording either
        slow = {"houses": [114, 111], "items": {"1": [[400, 0.8, "own"], None]}}
        ed = bulletin.build_edition(mk([[day, 50, 0, 0, 10, 0, 0]]), ITEMS, HOUSES, slow, vh, None, None, 1000, 1007)
        self.assertEqual(ed["movers"]["114"]["up"][0][6], 0)
        self.assertEqual(bulletin.supply_kind([1, 114, 100, 40, 0, 0, 0, 0]), "supply_down")
        self.assertEqual(bulletin.supply_kind([1, 114, 100, 40, 0, 0, 0, 1]), "supply_down_demand")

    def test_listings_that_expire_unsold_get_their_own_story(self):
        vh = {"114": [[h, 10, 1000] for h in range(1001, 1008)]}
        day = 1007 // 24
        mk = lambda exp, canc: {0: {"4": {"114": {"h": series(990, 1007, 900, 1000, 400, 900, 1000, 40), "s": [[1004, 10]],
                                                  "v": [[day, 10, 0, 0, exp, canc, 0]]}}}}
        liq = {"houses": [114, 111], "items": {"4": [[150, 0.8, "own"], None]}}
        ed = bulletin.build_edition(mk(300, 50), ITEMS, HOUSES, liq, vh, None, None, 1000, 1007)
        self.assertEqual([r[:4] + r[7:] for r in ed["expired"]], [[4, 114, 400, 40, 10]])   # 360 gone, 10 sold
        st = ed["house_stories"]["114"][0]
        self.assertEqual((st[0], st[2]), ("expire", 4))
        # pulled by sellers rather than timed out: no expiry story
        ed = bulletin.build_edition(mk(50, 300), ITEMS, HOUSES, liq, vh, None, None, 1000, 1007)
        self.assertEqual(ed["expired"], [])

    def test_tokens_link_items(self):
        self.assertTrue(any("[[1|Black Lotus]]" in s for s in self.ed["summary"]))


class Patch(unittest.TestCase):
    def test_article_per_note_with_items(self):
        day = 1000 // 24
        notes = {"notes": [{"d": "1970-02-11", "cat": "Items", "text": "Black Lotus drop rate reduced.", "src": "",
                            "items": [{"id": 1, "name": "Black Lotus", "dir": 1, "why": "Item got harder to get: less supply",
                                       "conf": "medium", "move": 0.12, "score": "hit"}]},
                           {"d": "1970-02-11", "text": "No items here.", "items": []}]}
        hist = {0: {"1": {"114": {"h": series(990, 1007, 900, 1000, 400, 800, 1200, 300)}}}}
        liq = {"houses": [114, 111], "items": {"1": [[500, 0.8, "own"], None]}}
        arts = bulletin.patch_articles(notes, hist, ITEMS, HOUSES, liq, 1007)
        self.assertEqual(len(arts), 1)
        a = arts[0]
        self.assertEqual((a["id"], a["house"]), (1, 114))
        self.assertIn("Black Lotus", a["headline"])
        self.assertTrue(any("right" in x or "+12%" in x for x in a["body"]))
        self.assertEqual(arts, bulletin.patch_articles(notes, hist, ITEMS, HOUSES, liq, 1007))   # stable wording


class Phrasing(unittest.TestCase):
    def test_every_kind_has_16_phrasings_and_placeholders_fill(self):
        kw = dict(n="N", h="H", p="5%", t="doubled", c=3, s="S", a="1g", b="2g", g="+1g", t2="[[1|N]]", o="30%", u="3g",
                  r="2 open", x="text", i="N +1%", m="m", l="l", bits="b", q="5%", why="w", dir="up", conf="low", d="d")
        for kind, tones in bulletin_text.T.items():
            self.assertEqual(set(tones), set(bulletin_text.TONES), kind)
            least = 8 if kind in ("patch_call", "patch_since", "patch_scored") else 16   # article body lines
            self.assertGreaterEqual(sum(len(v) for v in tones.values()), least, kind)
            for lines in tones.values():
                for line in lines:
                    line.format(**kw)

    def test_same_edition_same_words_and_no_repeat_within_a_week(self):
        a = bulletin.Phraser("2026-12-11-pm", 500000)
        b = bulletin.Phraser("2026-12-11-pm", 500000)
        self.assertEqual(a("rise", n="X", p="5%", h="H"), b("rise", n="X", p="5%", h="H"))
        used, seen = {}, []
        for k in range(16):   # one "rise" line per edition: 16 editions, no repeats
            say = bulletin.Phraser(f"ed{k}", 500000 + k * 8, used)
            seen.append(say("rise", n="X", p="5%", h="H"))
            used.update(say.picked)
        self.assertEqual(len(set(seen)), 16)


if __name__ == "__main__":
    unittest.main()
