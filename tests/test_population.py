import random, sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collector"))
import population as p

INDEX = """# Census
## Class distribution — Alliance

300 characters shown

HUNTER

200

PALADIN

100

## Class distribution — Horde

100 characters shown

HUNTER

100

## Class distribution — Alliance

9 characters shown

HUNTER

9

Page generated: 2026-12-14 17:52Z
"""

GUILDS = """Guilds found: 624,515 (distinct realm guilds)

Guilded characters: 4,183,097 (latest known guild)

Surveyed: 7,892,644 (unique characters)

| # | Guild | Realm · faction | Characters |
| --- | --- | --- | --- |
| 1 | <Redux> | us:PvE · Horde | 1,286 |
| 13 | <D Y N A S T Y> | us:RP-PvP · Alliance | 1,001 |
"""

GEO = """Characters: 5,881,297 (unique, last 30 days)

## Location detail

| Location | Characters | Share | Activity |
| --- | --- | --- | --- |
| Stormwind City | 300 | 2.0% | Capital · avg 30 |
| Stratholme | 100 | 0.3% | End game · avg 60 |

## Play-style mix

END GAME

11%

LEVELING

70%

## How to read this
"""

PAGE = '''<script>const REALM_NAME = {"r0":"US PvE","r2":"EU PvP","r11":"AU PvE"};
const RAW = "Redux|r0|H|1286|1|1\\nBuzzer Ants|r2|A|1049|2|7\\nAussie|r11|A|5|3|9\\nBad|r9|A|1|4|10";</script>'''


class Census(unittest.TestCase):
    def test_classes_first_block_only(self):
        c = p.parse_census_index(INDEX)
        self.assertEqual(c["class_counts"], {"Hunter": 300, "Paladin": 100})
        self.assertEqual(c["by_faction"], {"Alliance": 300, "Horde": 100})
        self.assertEqual(c["class_share"]["Hunter"], 0.75)
        self.assertEqual(c["generated"], "2026-12-14 17:52Z")

    def test_guilds(self):
        g = p.parse_census_guilds(GUILDS)
        self.assertEqual(g["guilded_share"], 0.53)
        self.assertEqual(g["top"][1], {"rank": 13, "name": "D Y N A S T Y", "region": "us", "realm": "RP-PvP",
                                       "faction": "Alliance", "characters": 1001})

    def test_geography(self):
        g = p.parse_census_geography(GEO)
        self.assertEqual(g["play_style"], {"end_game": 0.11, "leveling": 0.70})
        self.assertEqual(g["places"][1], ["Stratholme", 100, "End game", 60])
        self.assertEqual(g["places_avg_level"], 37.5)
        self.assertEqual(g["places_share_avg_60"], 0.25)

    def test_guild_page_maps_regions_and_skips_unknown_realms(self):
        g = p.parse_census_guild_page(PAGE)
        self.assertEqual([(x["name"], x["region"], x["rank"]) for x in g],
                         [("Redux", "us", 1), ("Buzzer Ants", "eu", 7), ("Aussie", "us", 9)])

    def test_guild_slug(self):
        self.assertEqual(p.guild_slug("D E A T H"), "d-e-a-t-h")
        self.assertEqual(p.guild_slug("Gods' Hand"), "gods-hand")


class Sample(unittest.TestCase):
    def test_roster_then_profile(self):
        names = {}
        ros = {"members": [{"character": {"name": "Judgement", "surname": "Judy", "level": 58,
                                          "playable_class": {"id": 2}, "playable_race": {"id": 1}}},
                           {"character": {"slug": "x-y", "level": 0}}]}
        self.assertEqual(p.apply_roster(names, ros, "circle", "Normal", 100), 1)
        row = names["judgement-judy"]
        self.assertEqual(row[:3], [58, 2, 1])
        self.assertEqual((row[p.GUILD], row[p.SEEN], row[p.RULESET]), ("circle", 100, "Normal"))
        g = p.apply_profile(row, {"level": 60, "character_class": {"id": 2}, "last_login_timestamp": 101 * 86400 * 1000 + 5,
                                  "guild": {"slug": "new-guild"}, "ruleset": {"name": "Normal"}}, 102)
        self.assertEqual(g, "new-guild")
        self.assertEqual((row[p.LV], row[p.LOGIN], row[p.CHECKED]), (60, 101, 102))
        self.assertIsNone(p.apply_profile(row, None, 103))
        self.assertEqual(row[p.MISSES], 1)

    def test_queues(self):
        guilds = {"us": {"seed": {}, "new": {}, "old": {"fetched": 1}, "recent": {"fetched": 98}}}
        self.assertEqual(p.roster_queue(guilds, [("us", "seed")], 3, 100), [("us", "seed"), ("us", "new"), ("us", "old")])
        row = lambda checked, misses=0: [10, 1, 1, 0, "", checked, 0, None, misses]
        names = {"us": {"a": row(0), "b": row(50), "c": row(10), "gone": row(5, 3), "today": row(100)}}
        q = p.profile_queue(names, 3, 100, random.Random(1))
        self.assertEqual(q, [("us", "a"), ("us", "c"), ("us", "b")])

    def test_summary_groups_and_active(self):
        r = lambda lv, login, checked=99, rs="Normal": [lv, 1, 1, login, "g", checked, 99, rs, 0]
        st = {"names": {"us": {"a": r(60, 99), "b": r(20, 99), "c": r(30, 80), "d": r(40, 0, 0)}}}
        s = p.summarize(st, 100, {"us"})
        self.assertEqual(s["us/Normal"]["known"]["n"], 4)
        self.assertEqual(s["us"]["active_7d"]["n"], 2)
        self.assertEqual(s["us"]["active_7d"]["share_60"], 0.5)
        self.assertEqual(s["all"]["checked"], 3)

    def test_build_headline(self):
        sample = {"us/Normal": {"known": {"n": 9000, "share_60": 0.1}, "active_7d": {"n": 600, "share_60": 0.15,
                                                                                    "median_level": 37, "levels": [0] * 60}}}
        pop = p.build({"classes": {"class_share": {"Hunter": 1.0}}}, sample, {}, p.datetime(2026, 12, 14, tzinfo=p.timezone.utc))
        self.assertEqual(pop["headline"]["sample_group"], "us/Normal")
        self.assertEqual(pop["headline"]["share_60_active_7d_raw"], 0.15)
        self.assertEqual(p.history_row(pop)["date"], "2026-12-14")


class Calibration(unittest.TestCase):
    LV = [50] * 9 + [100 + 4 * i for i in range(50)] + [1500]   # leans high, like a guild sample

    def test_fit_hits_reference(self):
        w = p.fit_weights(self.LV, 0.097, 25)
        d = p._dist_stats(p.apply_weights(self.LV, p.weights(w["b"], w["c"])))
        self.assertEqual((d["share_60"], d["median_level"]), (0.097, 25))
        self.assertGreater(w["b"], 0)   # low levels weighted up
        self.assertIsNone(p.fit_weights([0] * 59 + [5], 0.1, 25))

    def test_calibrate_applies_to_every_group_and_flags_age_and_drift(self):
        g = lambda: {"known": {"levels": list(self.LV)}, "active_7d": {"levels": list(self.LV)}}
        sample = {"all": g(), "us/Normal": g()}
        ref = {"date": "2026-12-14", "scope": "all", "all": {"share_60": 0.097, "median": 25},
               "active_7d": {"share_60": 0.143, "median": 32}}
        geo = lambda eg: {"geography": {"play_style": {"end_game": eg}}}
        cal = p.calibrate(sample, [ref], None, geo(0.11), geo(0.11), "2026-12-15")
        self.assertEqual(cal["method"], "ratio")
        self.assertFalse(cal["stale"])
        self.assertEqual(sample["us/Normal"]["corrected"]["active_7d"]["median_level"], 32)
        cal = p.calibrate(sample, [ref], None, geo(0.20), geo(0.11), "2027-01-30")
        self.assertTrue(cal["stale"])
        self.assertEqual(len(cal["reasons"]), 2)
        self.assertEqual(p.calibrate(sample, [], None, None, None, "2026-12-15")["method"], "none")

    def test_reference_day_uses_saved_day_on_or_after_ref(self):
        import json, tempfile
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "2026-12-16.json").write_text(json.dumps({"sample": {"all": {}}, "census": {"x": 1}}))
            day, cen = p.reference_day(d, [{"date": "2026-12-14"}], "2026-12-20")
            self.assertEqual((day["_date"], cen), ("2026-12-16", {"x": 1}))
            self.assertEqual(p.reference_day(d, [{"date": "2026-12-14"}], "2026-12-16"), (None, None))

    def test_headline_uses_corrected(self):
        sample = {"us/Normal": {"known": {"n": 9000, "share_60": 0.2}, "active_7d": {"n": 600, "share_60": 0.2, "median_level": 40,
                  "levels": [0] * 60}, "corrected": {"active_7d": {"share_60": 0.14, "median_level": 32, "levels_10_60": []}}}}
        pop = p.build({}, sample, {}, p.datetime(2026, 12, 15, tzinfo=p.timezone.utc), {"method": "ratio", "ref": {"date": "2026-12-14"}})
        self.assertEqual(pop["headline"]["share_60_active_7d"], 0.14)
        self.assertEqual(p.history_row(pop)["calibration_ref"], "2026-12-14")


if __name__ == "__main__":
    unittest.main()
