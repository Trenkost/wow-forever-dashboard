import json, sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collector"))
import launch_history as lh
import invest


class FakeHTTPError(Exception):
    def __init__(self, status):
        self.status = status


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
    "retail_launches": {"Dragonflight": "2022-11-28", "The War Within": "2024-08-26"},
    "items": [{"id": 12360, "name": "Arcanite Bar", "group": "cooldown"},
              {"id": 999999, "name": "Forever-only Thing", "group": "raid"}],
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



class Build(unittest.TestCase):
    def test_build_pulls_only_forever_item_ids(self):
        calls = []
        daily = rows("2022-11-20", [500] * 30) + rows("2024-08-20", [700] * 30)
        out = lh.build(NOTES, fake_http({12360: daily}, calls), "KEY", "us", log=lambda *a, **k: None)
        self.assertEqual([(s["id"], s["expansion"]) for s in out["series"]],
                         [(12360, "Dragonflight"), (12360, "The War Within")])
        s = out["series"][0]
        self.assertEqual((s["name"], s["group"], s["pts"][0]), ("Arcanite Bar", "cooldown", [-7, 500, 100]))
        self.assertTrue(any("999999" in m for m in out["missing"]))
        fetched = {int(u.split("/")[-2]) for u, _ in calls}
        self.assertEqual(fetched, {12360, 999999})   # nothing but the tracked Forever items
        self.assertEqual(calls[0][1]["Authorization"], "ApiKey KEY")

    def test_falls_back_to_items_endpoint(self):
        def http(url, headers, retries=3, timeout=60):
            if "/items/" in url:
                return json.dumps({"result": {"daily": rows("2024-08-26", [5, 6])}}).encode(), {}
            raise FakeHTTPError(404)
        daily = lh.undermine_daily(http, "K", "us", 7)
        self.assertEqual(len(daily), 2)

    def test_needs_fetch_only_for_new_items(self):
        prev = {"series": [{"id": 12360, "expansion": "Dragonflight", "pts": []}],
                "tried": [[12360, "The War Within"], [999999, "Dragonflight"], [999999, "The War Within"]]}
        self.assertFalse(lh.needs_fetch(prev, NOTES))
        self.assertTrue(lh.needs_fetch(prev, NOTES, force=True))
        self.assertTrue(lh.needs_fetch(None, NOTES))
        # Files from the old name-based format are fetched again.
        old = {"series": [{"group": "avoid", "expansion": "The War Within", "name": "Bismuth", "id": 210930, "pts": []}],
               "tried": [["avoid", "The War Within", "Bismuth"]]}
        self.assertTrue(lh.needs_fetch(old, NOTES))

    def test_real_notes_are_well_formed(self):
        notes = invest.load_notes()
        self.assertNotIn("retail_analogs", notes)
        ids = {n["id"] for n in notes["items"]}
        self.assertTrue(lh.wanted(notes))
        for item_id, exp in lh.wanted(notes):
            self.assertIn(item_id, ids)
            self.assertIn(exp, notes["retail_launches"])


if __name__ == "__main__":
    unittest.main()
