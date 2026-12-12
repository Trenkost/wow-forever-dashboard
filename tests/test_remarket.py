import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "collector"))

import collect  # noqa: E402
import remarket  # noqa: E402
import velocity as v  # noqa: E402

DAY = remarket.SINCE_DAY + 1


def row(day, sold, value, exp=0):
    return [day, sold, value, 0, exp, 0] + [0] * (v.ROW_LEN - 6)


class Remarket(unittest.TestCase):
    def test_parse_listing(self):
        payload = {"fields": ["ts", "minp", "mkt", "med", "qty"],
                   "points": [[3600 * 100, 90, 109, 175, 1699], [3600 * 101, 80, None, 1, 1]]}
        self.assertEqual(remarket.parse_listing(payload), [[100, 109]])

    def test_rows_at_scales_the_day_by_hourly_sales(self):
        e = {"v": [row(DAY - 1, 10, 1000), row(DAY, 40, 8000, 20), row(DAY + 1, 5, 5)],
             "s": [[DAY * 24 + 2, 10], [DAY * 24 + 10, 30]]}
        rows = remarket.rows_at(e, DAY * 24 + 5)
        self.assertEqual(len(rows), 2)                       # tomorrow isn't known yet
        self.assertEqual(rows[0], row(DAY - 1, 10, 1000))
        self.assertEqual(rows[1][:6], [DAY, 10, 2000, 0, 5, 0])  # 10 of the day's 40 units by then
        # No hourly rows: by elapsed hours (6 of 24).
        rows = remarket.rows_at({"v": [row(DAY, 48, 4800)]}, DAY * 24 + 5)
        self.assertEqual(rows[0][1:3], [12, 1200])

    def test_apply_recomputes_from_listing_value(self):
        # Deviate Scale-like: old market 166 from stale sales, listing 109 at that hour.
        h = {i: {} for i in range(collect.SHARDS)}
        hr = DAY * 24 + 23
        e = {"v": [row(DAY - 1, 300, 78000), row(DAY, 3700, 592000)],
             "h": [[remarket.SINCE_DAY * 24 - 5, 50, 70, 9], [hr - 1, 95, 166, 1700], [hr, 92, 166, 1699]]}
        h[6470 % collect.SHARDS]["6470"] = {"114": e}
        n = remarket.apply_remarket(h, {"6470:114": [[remarket.SINCE_DAY * 24 - 5, 60], [hr, 109]]}, collect.SHARDS)
        self.assertEqual(n, 1)
        self.assertEqual(e["h"][0][2], 70)    # before sales tracking: untouched
        self.assertEqual(e["h"][1][2], 166)   # no listing value for the hour: untouched
        self.assertEqual(e["h"][2][2], 109)   # capped at the listing value
        # Idempotent.
        self.assertEqual(remarket.apply_remarket(h, {"6470:114": [[hr, 109]]}, collect.SHARDS), 0)

    def test_market_at_matches_blend_market(self):
        e = {"v": [row(DAY - 2, 30, 6000, 30), row(DAY - 1, 30, 4500, 90)]}
        hr = DAY * 24
        stats = {7: [100, 400, 400, 10, 5]}
        h = {i: {} for i in range(collect.SHARDS)}
        h[7] = {"7": {"114": e}}
        collect.blend_market(stats, h, 114, DAY, hour=hr)
        self.assertEqual(remarket.market_at(e, hr, 400), stats[7][1])

    def test_pairs_need_sales_and_recent_points(self):
        h = {i: {} for i in range(collect.SHARDS)}
        h[1] = {"1": {"114": {"v": [row(DAY, 5, 50)], "h": [[DAY * 24, 1, 1, 1]]},
                      "111": {"v": [row(DAY, 2, 50)], "h": [[DAY * 24, 1, 1, 1]]}},
                "1:77": {"114": {"v": [row(DAY, 5, 50)], "h": [[DAY * 24, 1, 1, 1]]}}}
        self.assertEqual(remarket.pairs_to_fetch(h, [114, 111]), [(1, 114)])


if __name__ == "__main__":
    unittest.main()
