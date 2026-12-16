import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collector"))
import velocity as v


def com(aid, item, price, qty, tl="LONG"):
    return {"id": aid, "item": {"id": item}, "unit_price": price, "quantity": qty, "time_left": tl}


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
