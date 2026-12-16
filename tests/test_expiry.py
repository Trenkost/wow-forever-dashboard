import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collector"))
import expiry as ex
import velocity as v


def com(aid, item, price, qty, tl="LONG"):
    return {"id": aid, "item": {"id": item}, "unit_price": price, "quantity": qty, "time_left": tl}


def gear(aid, item, buyout, tl="LONG"):
    return {"id": aid, "item": {"id": item}, "buyout": buyout, "quantity": 1, "time_left": tl}


class Soon(unittest.TestCase):
    def test_lift_within_2h_and_12h(self):
        out = ex.soon([com(1, 5, 100, 10, "SHORT"), com(2, 5, 105, 5, "MEDIUM"),
                       com(3, 5, 120, 8, "LONG"), com(4, 5, 150, 3, "VERY_LONG")])
        # Within 2 h the 100 and 105 stacks go: 120 is the cheapest left. Within 12 h 120 goes too.
        self.assertEqual(out[5], [120, 15, 150, 23])

    def test_no_lift_is_left_out(self):
        out = ex.soon([com(1, 5, 100, 10, "VERY_LONG"), com(2, 5, 101, 5, "SHORT")])
        self.assertNotIn(5, out)

    def test_small_lift_under_threshold_left_out(self):
        out = ex.soon([com(1, 5, 100, 1, "SHORT"), com(2, 5, 103, 50, "VERY_LONG")])
        self.assertNotIn(5, out)

    def test_nothing_left(self):
        out = ex.soon([gear(1, 7, 900, "MEDIUM")])
        self.assertEqual(out[7], [0, 1, 0, 1])

    def test_store_replaces_and_skips_unknown(self):
        hist = {0: {"5": {"114": {"e": [1, 1, 1, 1]}, "111": {"e": [9, 9, 9, 9]}}}}
        ex.store(hist, {114: {5: [120, 15, 150, 23], 6: [1, 1, 1, 1]}}, lambda i: 0)
        self.assertEqual(hist[0]["5"]["114"]["e"], [120, 15, 150, 23])
        self.assertEqual(hist[0]["5"]["111"]["e"], [9, 9, 9, 9])   # house not scanned: kept
        self.assertNotIn("6", hist[0])


class FloorExpiries(unittest.TestCase):
    def test_floor_expiry_recorded_with_hours_up(self):
        s, _ = v.diff(None, v.compact([com(1, 5, 100, 100, "VERY_LONG")]), 100)
        # Hour 101: a cheap stack is posted (first seen 101).
        s, _ = v.diff(s, v.compact([com(1, 5, 100, 100, "VERY_LONG"), com(2, 5, 50, 10, "LONG")]), 101)
        s, _ = v.diff(s, v.compact([com(1, 5, 100, 100, "VERY_LONG"), com(2, 5, 50, 10, "SHORT"),
                                    com(3, 5, 400, 5, "SHORT")]), 125)
        floors = {}
        _, flows = v.diff(s, v.compact([com(1, 5, 100, 100, "VERY_LONG")]), 126, floors)
        self.assertEqual(flows[5][3], 15)                 # both expired
        # Only the 50c stack was at the floor (cheapest 15% of 115 units = the 50c stack).
        self.assertEqual(floors[5], [10, 500, 10, 10 * 25])

    def test_merge_hourly_columns(self):
        e = {}
        v.merge_hourly(e, 200, 3, 10, 2, 300, [10, 500, 10, 250])
        self.assertEqual(e["s"], [[200, 3, 300]])
        self.assertEqual(e["x"], [[200, 10, 2, 10, 50, 25]])
        v.merge_hourly(e, 201, 0, 4, 0, 0, [4, 400, 0, 0])
        self.assertEqual(e["x"][-1], [201, 4, 0, 4, 100, -1])
        v.merge_hourly(e, 202, 1, 1, 0)                   # old callers: no new fields
        self.assertEqual(e["s"][-1], [202, 1])
        self.assertEqual(e["x"][-1], [202, 1, 0])


if __name__ == "__main__":
    unittest.main()
