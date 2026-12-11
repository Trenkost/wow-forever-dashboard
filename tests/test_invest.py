import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collector"))
import invest as inv

TODAY = 20430  # a day number (days since 1970)


def entry_from(prices, qty=100, start=TODAY - 29):
    """Daily rollups [day, min, market, units, n] for consecutive days."""
    q = qty if isinstance(qty, list) else [qty] * len(prices)
    return {"d": [[start + i, p, p, q[i], 24] for i, p in enumerate(prices)], "h": []}


class Series(unittest.TestCase):
    def test_merges_hourly_into_days(self):
        e = {"d": [[TODAY - 1, 90, 100, 10, 24]],
             "h": [[TODAY * 24 + 1, 0, 200, 20], [TODAY * 24 + 2, 0, 400, 40]]}
        self.assertEqual(inv.daily_series(e), [(TODAY - 1, 100, 10), (TODAY, 300, 30)])

    def test_split_day_weights_rollup_by_hours(self):
        # 20 hours rolled up at 100, then 4 hourly points at 400 on the same day.
        e = {"d": [[TODAY, 90, 100, 10, 20]], "h": [[TODAY * 24 + 20 + i, 0, 400, 10] for i in range(4)]}
        self.assertEqual(inv.daily_series(e), [(TODAY, 150, 10)])


class Signals(unittest.TestCase):
    def test_steady_rise(self):
        prices = [int(1000 * 1.02 ** i) for i in range(30)]
        s = inv.signals(entry_from(prices), TODAY, classic=prices[-1] * 2)
        self.assertAlmostEqual(s["slope"], 0.02, places=3)
        self.assertEqual(s["up"], 1.0)
        self.assertAlmostEqual(s["c7"], 1.02 ** 7 - 1, places=2)
        self.assertEqual(s["peak"], 0)
        self.assertEqual(s["vsc"], 0.5)
        self.assertEqual(inv.label(s, "cooldown"), ("hold", "high"))
        self.assertTrue(inv.is_riser(s))

    def test_crash_then_flat_with_falling_supply_is_accumulate(self):
        prices = [1000] * 5 + [400] * 25
        qty = [100] * 20 + [50] * 10
        s = inv.signals(entry_from(prices, qty), TODAY)
        self.assertLessEqual(s["peak"], -0.4)
        self.assertLess(s["supply"], 0)
        self.assertEqual(inv.label(s, "raid")[0], "accumulate")
        self.assertFalse(inv.is_riser(s))

    def test_spike_above_classic_is_take_profit(self):
        prices = [1000] * 24 + [1600] * 6
        s = inv.signals(entry_from(prices), TODAY, classic=800)
        self.assertEqual(inv.label(s, "cooldown")[0], "take-profit")

    def test_avoid_group_and_short_history(self):
        falling = inv.signals(entry_from([1000 - 20 * i for i in range(30)]), TODAY)
        self.assertEqual(inv.label(falling, "avoid"), ("avoid", "high"))
        short = inv.signals(entry_from([100, 110, 120], start=TODAY - 2), TODAY)
        self.assertEqual(inv.label(short, "raid")[0], "watch")

    def test_stale_or_empty_history(self):
        self.assertIsNone(inv.signals({}, TODAY))
        self.assertIsNone(inv.signals(entry_from([100] * 5, start=TODAY - 20), TODAY))


def vrow(day, sold, expired, cancelled=0):
    return [day, sold, sold * 100, sold, expired, cancelled, sold + expired] + [0] * 13


class Demand(unittest.TestCase):
    def test_real_thin_and_unknown(self):
        real = inv.demand({"v": [vrow(TODAY, 30, 5), vrow(TODAY - 1, 20, 5)]}, 48, TODAY)
        self.assertEqual(real["kind"], "real")
        self.assertEqual(real["sold"], 25.0)
        self.assertEqual(real["through"], round(50 / 60, 2))
        # Price "rose" because cheap listings expired: more expired than sold.
        expiring = inv.demand({"v": [vrow(TODAY, 3, 40)]}, 48, TODAY)
        self.assertEqual(expiring["kind"], "thin")
        # Barely sells at all.
        self.assertEqual(inv.demand({"v": [vrow(TODAY, 1, 0)]}, 48, TODAY)["kind"], "thin")
        self.assertEqual(inv.demand({}, 48, TODAY)["kind"], "thin")
        self.assertIsNone(inv.demand({"v": [vrow(TODAY, 30, 0)]}, 10, TODAY))

    def test_thin_demand_turns_hold_into_watch(self):
        prices = [int(1000 * 1.02 ** i) for i in range(30)]
        s = inv.signals(entry_from(prices), TODAY)
        self.assertEqual(inv.label(s, "raid")[0], "hold")
        s["dem"] = {"kind": "thin"}
        self.assertEqual(inv.label(s, "raid")[0], "watch")


class Build(unittest.TestCase):
    def test_build_tracks_notes_and_finds_risers(self):
        rising = entry_from([int(1000 * 1.03 ** i) for i in range(30)])
        flat = entry_from([1000] * 30)
        history = {0: {"10": {"1": flat}, "20": {"1": rising, "2": flat}}, 1: {"11": {"1": flat}}}
        notes = {"items": [{"id": 10, "name": "Ten", "group": "raid", "classic": None, "note": "x"}],
                 "events": [{"date": "2026-12-09", "name": "Raids"}]}
        out = inv.build(history, 2, [1, 2], TODAY, notes)
        self.assertEqual(out["items"]["10"]["s"][0]["label"], "watch")
        self.assertIsNone(out["items"]["10"]["s"][1])
        self.assertEqual(list(out["risers"]), ["20"])
        self.assertEqual(out["events"][0]["name"], "Raids")
        self.assertIsNone(out["risers"]["20"]["s"][0]["dem"])  # no velocity coverage given

    def test_build_flags_expiry_driven_riser(self):
        rising = entry_from([int(1000 * 1.03 ** i) for i in range(30)])
        rising["v"] = [vrow(TODAY, 1, 50)]
        history = {0: {"20": {"1": rising}}}
        out = inv.build(history, 1, [1], TODAY, {"items": []}, {"1": [[TODAY, 24], [TODAY - 1, 24]]})
        s = out["risers"]["20"]["s"][0]
        self.assertEqual(s["dem"]["kind"], "thin")
        self.assertEqual(s["label"], "watch")

    def test_shipped_notes_are_valid(self):
        notes = inv.load_notes()
        ids = [n["id"] for n in notes["items"]]
        self.assertEqual(len(ids), len(set(ids)))
        for n in notes["items"]:
            self.assertIn(n["group"], notes["groups"])
            for day, price, source in n.get("classic_points", []):
                self.assertGreaterEqual(day, 0)
                self.assertGreater(price, 0)
                self.assertIn(source, ("write-up", "scraped"))
        self.assertEqual(set(notes["retail"]), set(notes["groups"]))
        self.assertIn("forever", notes["launches"])


if __name__ == "__main__":
    unittest.main()
