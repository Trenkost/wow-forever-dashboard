import json, sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collector"))
import launch_history as lh
import invest


class FakeHTTPError(Exception):
    def __init__(self, status):
        self.status = status


class FakeBlizzard:
    def __init__(self, names):
        self.names = names  # name -> [ids]
        self.calls = []

    def get(self, path, namespace, **params):
        self.calls.append((path, namespace, params))
        name = params["name.en_US"]
        results = [{"data": {"id": i, "name": {"en_US": name}}} for i in self.names.get(name, [])]
        results.append({"data": {"id": 1, "name": {"en_US": name + " Pattern"}}})  # not an exact match
        return {"results": results}, {}


def fake_http(daily_by_id, calls=None):
    def get(url, headers, retries=3, timeout=60):
        if calls is not None:
            calls.append((url, headers))
        item_id = int(url.split("/")[-2])
        if "/commodities/" in url and item_id in daily_by_id:
            return json.dumps({"result": {"daily": daily_by_id[item_id]}}).encode(), {}
        raise FakeHTTPError(404)
    return get


def rows(start, prices, qty=100):
    import datetime as dt
    d0 = dt.date.fromisoformat(start)
    return [{"day": (d0 + dt.timedelta(days=i)).isoformat(), "price": p, "quantity": qty}
            for i, p in enumerate(prices)]


NOTES = {
    "retail_launches": {"The War Within": "2024-08-26"},
    "retail_analogs": {"avoid": {"The War Within": ["Bismuth", "Nothing Such"]}},
}


class Window(unittest.TestCase):
    def test_days_since_launch_and_window(self):
        daily = rows("2024-08-10", [100] * 400)
        pts = lh.window(daily, "2024-08-26")
        self.assertEqual(pts[0][0], -lh.WINDOW_BEFORE)
        self.assertEqual(pts[-1][0], lh.WINDOW_DAYS)
        self.assertEqual(pts[0], [-7, 100, 100])

    def test_skips_bad_rows(self):
        self.assertEqual(lh.window([{"day": "x", "price": 1}, {"day": "2024-08-26", "price": 0}], "2024-08-26"), [])

    def test_pick_rank_with_most_units(self):
        pick = lh.pick_rank({1: [[0, 50, 10]], 2: [[0, 40, 500]], 3: []})
        self.assertEqual(pick, (2, [[0, 40, 500]]))
        self.assertIsNone(lh.pick_rank({1: []}))


class Build(unittest.TestCase):
    def test_build_resolves_names_and_keeps_best_rank(self):
        api = FakeBlizzard({"Bismuth": [210930, 210931]})
        calls = []
        http = fake_http({210930: rows("2024-08-20", [900, 800, 700] * 20, qty=5000),
                          210931: rows("2024-08-20", [2000] * 60, qty=10)}, calls)
        out = lh.build(NOTES, api, http, "KEY", "us", log=lambda *a, **k: None)
        self.assertEqual(len(out["series"]), 1)
        s = out["series"][0]
        self.assertEqual((s["group"], s["expansion"], s["name"], s["id"]), ("avoid", "The War Within", "Bismuth", 210930))
        self.assertEqual(s["pts"][0], [-6, 900, 5000])
        self.assertTrue(any("Nothing Such" in m for m in out["missing"]))
        self.assertEqual(calls[0][1]["Authorization"], "ApiKey KEY")
        self.assertEqual(api.calls[0][1], "static")

    def test_falls_back_to_items_endpoint(self):
        def http(url, headers, retries=3, timeout=60):
            if "/items/" in url:
                return json.dumps({"result": {"daily": rows("2024-08-26", [5, 6])}}).encode(), {}
            raise FakeHTTPError(404)
        daily = lh.undermine_daily(http, "K", "us", 7)
        self.assertEqual(len(daily), 2)

    def test_needs_fetch_only_for_new_names(self):
        prev = {"series": [{"group": "avoid", "expansion": "The War Within", "name": "Bismuth", "pts": []},
                           {"group": "avoid", "expansion": "The War Within", "name": "Nothing Such", "pts": []}]}
        self.assertFalse(lh.needs_fetch(prev, NOTES))
        self.assertTrue(lh.needs_fetch(prev, NOTES, force=True))
        self.assertTrue(lh.needs_fetch(None, NOTES))
        # A name that had no data is remembered, so it isn't fetched again every hour.
        tried = {"series": [], "tried": [["avoid", "The War Within", "Bismuth"], ["avoid", "The War Within", "Nothing Such"]]}
        self.assertFalse(lh.needs_fetch(tried, NOTES))

    def test_search_reads_later_pages(self):
        class Paged:
            def get(self, path, namespace, **params):
                page = params["_page"]
                hit = [{"data": {"id": 190396, "name": {"en_US": "Serevite Ore"}}}] if page == 3 else []
                return {"pageCount": 9, "results": hit + [{"data": {"id": 2770, "name": {"en_US": "Copper Ore"}}}]}, {}
        self.assertEqual(lh.search_ids(Paged(), "Serevite Ore"), [190396])

    def test_real_notes_are_well_formed(self):
        notes = invest.load_notes()
        launches = notes["retail_launches"]
        wanted = lh.wanted(notes)
        self.assertTrue(wanted)
        for group, exp, name in wanted:
            self.assertIn(group, notes["groups"])
            self.assertIn(exp, launches)


if __name__ == "__main__":
    unittest.main()
