import datetime as dt, sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collector"))
import classic_outlook as co
import invest as inv


def row(item_id, kl):
    return f'''<tr>
      <td><button type="button" class="ah_stjerne" data-ah-stjerne="{item_id}" data-navn="X"></button></td>
      <td class="num"><span class="tt-coin ah_mynt"><span class="coin-g">14g</span><span class="coin-s">24s</span></span></td>
      <td class="num" data-kol="kl">{kl}</td>
      <td class="num" data-kol="mo"><span class="tt-coin ah_mynt"><span class="coin-g">78g</span></span></td></tr>'''


GOLD = '<span class="tt-coin ah_mynt"><span class="coin-g">33g</span><span class="coin-s">1s</span><span class="coin-c">75c</span></span>'
SILVER = '<span class="tt-coin ah_mynt"><span class="coin-s">73s</span><span class="coin-c">72c</span></span>'
BIG = '<span class="tt-coin ah_mynt"><span class="coin-g">1,204g</span></span>'
NONE = '<span class="dim">—</span>'
PAGE = (f'<p>Forever is on day 39 after launch. For every material...</p><table><tbody>'
        f'{row(13468, GOLD)}{row(7068, SILVER)}{row(13510, NONE)}{row(1, BIG)}</tbody></table>')
NOW = dt.datetime(2026, 12, 14, 16, tzinfo=dt.timezone.utc)


class Parse(unittest.TestCase):
    def test_reads_day_and_classic_same_day_column(self):
        day, prices = co.parse(PAGE)
        self.assertEqual(day, 39)
        self.assertEqual(prices, {13468: 330175, 7068: 7372, 1: 12040000})  # "—" left out

    def test_unrecognised_page_keeps_previous(self):
        prev = {"fetched": "2026-12-13T00:00:00+00:00", "points": {"1": [[38, 5]]}}
        out = co.update(prev, lambda *a, **k: (b"<html>new layout</html>", {}), NOW, log=lambda *_: None)
        self.assertIs(out, prev)


class Merge(unittest.TestCase):
    def test_adds_a_point_per_day_and_overwrites_same_day(self):
        prev = {"points": {"13468": [[37, 300000], [38, 310000]], "99": [[38, 1]]}}
        out = co.merge(prev, 38, {13468: 320000}, NOW)
        out = co.merge(out, 39, {13468: 330175, 7068: 7372}, NOW)
        self.assertEqual(out["points"]["13468"], [[37, 300000], [38, 320000], [39, 330175]])
        self.assertEqual(out["points"]["7068"], [[39, 7372]])
        self.assertEqual(out["points"]["99"], [[38, 1]])  # items that dropped off the page are kept
        self.assertEqual(out["day"], 39)

    def test_fetches_again_only_after_a_few_hours(self):
        self.assertTrue(co.due(None, NOW))
        self.assertFalse(co.due({"fetched": (NOW - dt.timedelta(hours=2)).isoformat()}, NOW))
        self.assertTrue(co.due({"fetched": (NOW - dt.timedelta(hours=7)).isoformat()}, NOW))
        calls = []
        def get(url, headers, retries=2, timeout=60):
            calls.append(url)
            return PAGE.encode(), {}
        out = co.update(None, get, NOW, log=lambda *_: None)
        self.assertEqual(out["points"]["13468"], [[39, 330175]])
        self.assertIs(co.update(out, get, NOW + dt.timedelta(hours=1)), out)
        self.assertEqual(len(calls), 1)


class InvestUsesTodaysClassic(unittest.TestCase):
    # Forever launched 2026-11-04; day 40 is 2026-12-14.
    TODAY = (dt.date(2026, 12, 14) - dt.date(1970, 1, 1)).days

    def notes(self):
        return {"launches": {"forever": "2026-11-04"},
                "items": [{"id": 13468, "name": "Black Lotus", "group": "raid", "classic": 304435,
                           "classic_points": [[34, 304435, "write-up"]]}]}

    def history(self):
        e = {"d": [[self.TODAY - 29 + i, 0, 150000, 100, 24] for i in range(30)], "h": []}
        return {0: {"13468": {"1": e}}}

    def test_ratio_follows_the_daily_point_not_day_34(self):
        classic = {"points": {"13468": [[38, 320000], [39, 300000]]}}
        it = inv.build(self.history(), 1, [1], self.TODAY, self.notes(), None, classic)["items"]["13468"]
        self.assertEqual(it["cp"], [[34, 304435, "write-up"], [38, 320000, "scraped"], [39, 300000, "scraped"]])
        self.assertEqual(it["cnow"], [39, 300000, "scraped"])
        self.assertEqual(it["s"][0]["vsc"], 0.5)

    def test_falls_back_to_notes_then_drops_a_stale_point(self):
        it = inv.build(self.history(), 1, [1], self.TODAY, self.notes())["items"]["13468"]
        self.assertEqual(it["cnow"], [34, 304435, "write-up"])  # 6 days off: still used
        later = self.TODAY + 5
        it = inv.build(self.history(), 1, [1], later, self.notes())["items"]["13468"]
        self.assertIsNone(it["cnow"])  # day 45 against day 34: too far to compare
        self.assertIsNone(it["classic"])


if __name__ == "__main__":
    unittest.main()
