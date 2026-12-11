import json, sys, tempfile, unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collector"))
import collect as c
import variants as vr
import velocity as v
import crafting as cr


def gear(aid, item, buyout, bonus=None, tl="LONG"):
    it = {"id": item}
    if bonus:
        it["bonus_lists"] = [bonus]
    return {"id": aid, "item": it, "buyout": buyout, "quantity": 1, "time_left": tl}


class Keys(unittest.TestCase):
    def test_variant_key(self):
        self.assertEqual(vr.variant_key({"id": 8212, "bonus_lists": [12722]}), "8212:12722")
        self.assertIsNone(vr.variant_key({"id": 8212}))
        self.assertIsNone(vr.variant_key({"id": 8212, "bonus_lists": [1, 2]}))
        self.assertEqual(vr.base_id("8212:12722"), 8212)
        self.assertEqual(c.shard_of("8212:12722"), 8212 % c.SHARDS)
        self.assertEqual(c.shard_of(8212), 8212 % c.SHARDS)

    def test_stats_ladders_and_velocity_per_variant(self):
        a = [gear(1, 8212, 300, 12722), gear(2, 8212, 500, 12722), gear(3, 8212, 900, 12718), gear(4, 8212, 100)]
        va = vr.variant_auctions(a)
        self.assertEqual(len(va), 4)
        self.assertEqual(va[3]["item"]["id"], "8212:0")  # plain listing of suffix gear: its own variant
        self.assertEqual(a[0]["item"]["id"], 8212)  # originals untouched
        stats = c.item_stats(va)
        self.assertEqual(set(stats), {"8212:12722", "8212:12718", "8212:0"})
        self.assertEqual(stats["8212:12722"][0], 300)
        self.assertEqual(stats["8212:12722"][4], 2)
        self.assertEqual(c.item_stats(a)[8212][4], 4)  # base item still counts every listing
        lad = cr.ladders(va)
        self.assertEqual(lad["8212:12718"], [[900, 1, 1]])
        # Bear at 300 sells (vanishes with LONG left, within 3x median); Eagle stays.
        s0, _ = v.diff(None, v.compact(va), 10)
        _, flows = v.diff(s0, v.compact(vr.variant_auctions([a[1], a[2]])), 11)
        self.assertEqual(flows["8212:12722"][0], 1)
        self.assertEqual(flows["8212:12722"][1], 300)

    def test_cache_roundtrip_with_variant_state(self):
        s0, _ = v.diff(None, v.compact(vr.variant_auctions([gear(1, 8212, 300, 12722)])), 10)
        with tempfile.TemporaryDirectory() as d:
            p = str(Path(d) / "c.json.gz")
            v.save_cache(p, {114: {"hour": 10, "lm": "x", "state": {}}, -114: {"hour": 10, "lm": "x", "state": s0}})
            back = v.load_cache(p)
        self.assertEqual(back[-114]["state"][1][0], "8212:12722")


    def test_plain_listings(self):
        plain = [gear(1, 2589, 100), gear(2, 8212, 300)]
        self.assertEqual(vr.variant_auctions(plain), [])  # no suffix seen: not suffix gear
        self.assertEqual([x["item"]["id"] for x in vr.variant_auctions(plain, {8212})], ["8212:0"])
        self.assertEqual(vr.known_items({"items": {"8212:12722": [], "865:0": []}}), {8212})

    def test_item_level(self):
        self.assertEqual(vr.item_level({"l": [["b", "Binds when equipped"], ["i", "Item Level 50"]]}), 50)
        self.assertIsNone(vr.item_level({"l": [["i", "Durability 65 / 65"]]}))
        self.assertIsNone(vr.item_level(None))


class Names(unittest.TestCase):
    def test_from_umbral_and_refresh(self):
        payload = {"prices": [{"bkey": "12737", "sfx": "of Blocking"}, {"bkey": "12722", "sfx": "of the Bear"},
                              {"bkey": None, "sfx": ""}]}
        self.assertEqual(vr.names_from_umbral(payload), {12737: "of Blocking", 12722: "of the Bear"})
        calls = []

        def fake_get(url, headers=None, retries=0, timeout=0):
            calls.append(url)
            return json.dumps(payload).encode(), {}
        names = vr.load_names({})
        n = vr.refresh_names(names, ["8212:12737", "865:12737", "8212:12722"], "us", fake_get, "ua")
        self.assertEqual(n, 1)
        self.assertEqual(names[12737], "of Blocking")
        self.assertEqual(len(calls), 1)  # one lookup names the id for every item
        self.assertEqual(vr.refresh_names(names, ["8212:12737"], "us", fake_get, "ua"), 0)
        self.assertEqual(len(calls), 1)

    def test_table_roundtrip(self):
        t = vr.name_table({12722: "of the Bear", 99999: "of Mystery"})
        self.assertEqual(t["12722"], ["of the Bear", ["Strength", "Stamina"]])
        self.assertEqual(t["99999"], ["of Mystery", []])
        self.assertEqual(vr.load_names({"names": t})[99999], "of Mystery")


class EndToEnd(unittest.TestCase):
    """Two collector runs against a fake Blizzard API: variant files are written and carried forward."""

    def run_collector(self, site, auctions, published, hour, cache):
        class FakeAPI:
            def __init__(self, *a): pass
            def get(self, path, ns, **kw):
                if path.endswith("/commodities"):
                    raise c.HTTPError(404, path)
                if "/auctions/" in path:
                    return {"auctions": auctions}, {"Last-Modified": f"h{hour}"}
                raise c.HTTPError(404, path)
        argv = ["collect.py", "--site", site, "--houses", "114:Horde", "--no-fallback", "--no-patchnotes", "--listings-cache", cache]
        env = {"BLIZZARD_CLIENT_ID": "x", "BLIZZARD_CLIENT_SECRET": "y"}
        with mock.patch.object(c, "Blizzard", FakeAPI), mock.patch.object(c, "load_published", lambda u: published), \
                mock.patch.object(sys, "argv", argv), mock.patch.dict("os.environ", env), \
                mock.patch.object(c.time, "time", lambda: hour * 3600 + 60), \
                mock.patch.object(v, "snapshot_hour", lambda lm, fb: fb):
            self.assertEqual(c.main(), 0)

    def load(self, site):
        data = Path(site) / "data"
        st = {"meta": json.loads((data / "meta.json").read_text()), "items": json.loads((data / "items.json").read_text()),
              "missing": {}, "tooltips": {}, "history": {i: json.loads((data / "history" / f"{i}.json").read_text()) for i in range(c.SHARDS)},
              "variants": json.loads((data / "variants.json").read_text()),
              "vhistory": {i: json.loads((data / "vhistory" / f"{i}.json").read_text()) for i in range(c.SHARDS)}}
        return st

    def test_two_runs(self):
        empty = {"meta": {}, "items": {}, "missing": {}, "tooltips": {}, "history": {i: {} for i in range(c.SHARDS)},
                 "variants": {}, "vhistory": {i: {} for i in range(c.SHARDS)}}
        a1 = [gear(1, 8212, 300, 12722), gear(2, 8212, 500, 12722), gear(3, 8212, 900, 12718), gear(4, 8212, 100)]
        a2 = [gear(2, 8212, 500, 12722), gear(3, 8212, 900, 12718), gear(4, 8212, 100), gear(5, 8212, 800, 12737)]
        with tempfile.TemporaryDirectory() as d:
            cache = str(Path(d) / "cache.json.gz")
            with mock.patch.object(c, "lookup_item", lambda api, i, tips=None: ["Wild Leather Leggings", "UNCOMMON", "Armor", "Leather", ""]), \
                    mock.patch.object(c, "fetch_tooltip", lambda api, i: []):
                self.run_collector(d, a1, empty, 1000, cache)
                self.run_collector(d, a2, self.load(d), 1001, cache)
            st = self.load(d)
        vj = st["variants"]
        self.assertEqual(vj["houses"], [114])
        self.assertEqual(set(vj["items"]), {"8212:12722", "8212:12718", "8212:12737", "8212:0"})
        self.assertEqual(vj["items"]["8212:12722"][0][0], 500)
        self.assertEqual(vj["names"]["12722"][0], "of the Bear")
        entry = st["vhistory"][8212 % c.SHARDS]["8212:12722"]["114"]
        self.assertEqual([p[0] for p in entry["h"]], [1000, 1001])
        self.assertEqual(entry["v"][0][1], 1)       # the Bear at 300 sold
        self.assertEqual(entry["l"], [[500, 1, 1]])  # current listings
        base = st["history"][8212 % c.SHARDS]["8212"]["114"]
        self.assertEqual(base["l"][0], [100, 1, 1])  # base item unchanged: every listing
        self.assertNotIn("8212:12722", st["history"][8212 % c.SHARDS])
        self.assertEqual(st["meta"]["velocity"]["114"][0][1], 1)  # coverage counted once


if __name__ == "__main__":
    unittest.main()
