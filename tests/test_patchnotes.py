import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collector"))
import patchnotes as pn

FIXTURE = Path(__file__).with_name("fixtures") / "forever_hotfixes.html"

ITEMS = {
    "15057": ["Stormshroud Pants", "UNCOMMON", "Armor", "Leather", "", 1],
    "2678": ["Mild Spices", "COMMON", "Tradeskill", "Cooking", "", 1],
    "10284": ["Simple Flour", "COMMON", "Tradeskill", "Cooking", "", 1],
    "263512": ["Pincer Bites", "COMMON", "Consumable", "Food", "", 1],
    "4339": ["Bolt of Mageweave", "COMMON", "Tradeskill", "Cloth", "", 1],
    "4338": ["Mageweave Cloth", "COMMON", "Tradeskill", "Cloth", "", 1],
    "10051": ["Red Mageweave Bag", "UNCOMMON", "Container", "Bag", "", 1],
    "11223": ["Formula: Enchant Bracer - Deflection", "UNCOMMON", "Recipe", "Enchanting", "", 1],
    "9000": ["Motes of Unstable Magic", "COMMON", "Tradeskill", "", "", 1],
    "9001": ["Blizzard", "COMMON", "Misc", "", "", 1],          # stoplisted: a spell name in notes
    "9002": ["Whipper Root Tuber", "COMMON", "Consumable", "", "", 1],
}


def day(iso):
    return pn.day_of(iso)


class Parse(unittest.TestCase):
    def setUp(self):
        self.art = pn.parse_article(FIXTURE.read_text())

    def test_title_and_published(self):
        self.assertEqual(self.art["title"], "WoW: Forever Hotfixes - December 10, 2026")
        self.assertEqual(self.art["published"], "2026-12-11")

    def test_notes_carry_date_category_and_subheading(self):
        notes = self.art["notes"]
        first = notes[0]
        self.assertEqual((first["d"], first["cat"], first["sub"]), ("2026-12-10", "Classes", "Hunter"))
        chill = next(n for n in notes if n["text"].startswith("Blizzard damage"))
        self.assertEqual(chill["sub"], "Barrow Deeps › Chillhowl")
        bag = notes[-1]
        self.assertEqual((bag["d"], bag["cat"]), ("2026-11-11", "Professions"))
        self.assertIn("Red Mageweave Bag", bag["text"])

    def test_developer_notes_and_headings_are_not_notes(self):
        texts = [n["text"] for n in self.art["notes"]]
        self.assertFalse(any(t.startswith("Developers") for t in texts))
        self.assertNotIn("Hunter", texts)
        self.assertNotIn("Barrow Deeps", texts)

    def test_body_as_div_too(self):
        html = FIXTURE.read_text().replace('<section class="blog">', '<div class="blog"><div>').replace("</section>", "</div></div>")
        self.assertEqual(len(pn.parse_article(html)["notes"]), len(self.art["notes"]))

    def test_entities_and_curly_quotes(self):
        texts = [n["text"] for n in self.art["notes"]]
        self.assertIn("All enemies' melee damage reduced by 25%.", texts)
        self.assertIn("Night Dragon's Breath healing increased by 25%.", texts)


class Feed(unittest.TestCase):
    def test_finds_forever_hotfix_and_patch_note_articles_once(self):
        page = ('<a href="/en-us/article/24315281/wow-forever-hotfixes-december-10-2026">x</a>'
                '<a href="/en-us/article/24315281/wow-forever-hotfixes-december-10-2026">again</a>'
                '<a href="/en-us/article/24315749/hotfixes-december-9-2026">retail</a>'
                '<a href="/en-us/article/24400000/wow-forever-patch-notes-1-1">patch</a>'
                '<a href="/en-us/article/24320506/world-of-warcraft-forever-raids-now-live">news</a>')
        self.assertEqual(pn.find_articles(page), ["/en-us/article/24315281/wow-forever-hotfixes-december-10-2026",
                                                  "/en-us/article/24400000/wow-forever-patch-notes-1-1"])

    def test_merge_keeps_old_articles_and_replaces_by_id(self):
        old = [{"url": "https://x/en-us/article/1/a-old", "published": "2026-11-01", "notes": [1]},
               {"url": "https://x/en-us/article/2/b", "published": "2026-11-02", "notes": [2]}]
        new = [{"url": "https://x/en-us/article/1/a-new", "published": "2026-12-01", "notes": [3]}]
        out = pn.merge_articles(old, new)
        self.assertEqual([a["notes"] for a in out], [[3], [2]])


class Match(unittest.TestCase):
    def setUp(self):
        self.idx = pn.name_index(ITEMS)

    def names(self, text):
        return dict(pn.match_items(text, self.idx))

    def test_exact_names_longest_first(self):
        self.assertEqual(self.names("Bolt of Mageweave and Mageweave Cloth"),
                         {"Bolt of Mageweave": "item", "Mageweave Cloth": "item"})

    def test_stoplisted_and_partial_words_ignored(self):
        self.assertEqual(self.names("Blizzard damage reduced by 10%."), {})
        self.assertEqual(self.names("Whipper Root Tubers"), {})

    def test_enchant_spell_links_its_formula(self):
        got = self.names("Enchant Bracer - Lesser Deflection and Enchant Bracer - Deflection now grant their stated +5 Defense.")
        self.assertEqual(got, {"Formula: Enchant Bracer - Deflection": "recipe"})

    def test_bolts_become_a_material(self):
        got = self.names("Red Mageweave Bag now requires 5 bolts of mageweave (was 4 bolts) and is now 14 slots.")
        self.assertEqual(got, {"Red Mageweave Bag": "item", "Bolt of Mageweave": "material"})

    def test_reagent_swap(self):
        got = self.names("Pincer Bites and Skywall Souffle now require Mild Spices to craft rather than Simple Flour.")
        self.assertEqual(got, {"Pincer Bites": "item", "Mild Spices": "material", "Simple Flour": "material"})


class Guess(unittest.TestCase):
    def g(self, text, name, role="item"):
        return pn.guess(text, name, role)[0]

    def test_rules(self):
        bag = "Red Mageweave Bag now requires 5 bolts of mageweave (was 4 bolts) and is now 14 slots."
        self.assertEqual(self.g(bag, "Bolt of Mageweave", "material"), pn.UP)
        self.assertEqual(self.g(bag, "Red Mageweave Bag"), pn.UP)
        swap = "Pincer Bites and Skywall Souffle now require Mild Spices to craft rather than Simple Flour."
        self.assertEqual(self.g(swap, "Mild Spices", "material"), pn.UP)
        self.assertEqual(self.g(swap, "Simple Flour", "material"), pn.DOWN)
        self.assertEqual(self.g(swap, "Pincer Bites"), pn.NONE)
        self.assertEqual(self.g("Pattern: Stormshroud Pants can again be purchased from Leonard Porter.", "Stormshroud Pants"), pn.DOWN)
        self.assertEqual(self.g("Fixed a bug that prevented Pattern: Centaur Hoofwarmers from being learnable.", "Centaur Hoofwarmers"), pn.DOWN)
        self.assertEqual(self.g("Whipper Root Tuber healing increased by 25%.", "Whipper Root Tuber"), pn.UP)
        self.assertEqual(self.g("Motes of Unstable Magic are now soulbound.", "Motes of Unstable Magic"), pn.NONE)
        self.assertEqual(self.g("Bronze Mace is now Bind on Equip (was unbound).", "Bronze Mace"), pn.NONE)
        self.assertEqual(self.g("Searing Dagger is now only activated by spells that have a damaging component.", "Searing Dagger"), pn.DOWN)


class Outcome(unittest.TestCase):
    def entry(self, d0, prices):
        return {"d": [[d0 + i, p, p, 10, 24] for i, p in enumerate(prices)], "h": []}

    def test_move_compares_days_after_with_days_before(self):
        d = day("2026-12-01")
        e = {"114": self.entry(d - 3, [100, 100, 100, 999, 120, 120, 120])}
        self.assertAlmostEqual(pn.price_move(e, [114], d, d + 10), 0.2)

    def test_move_waits_for_days_after(self):
        d = day("2026-12-01")
        e = {"114": self.entry(d - 3, [100, 100, 100, 100])}
        self.assertIsNone(pn.price_move(e, [114], d, d + 1))

    def test_score(self):
        self.assertEqual(pn.score(pn.UP, 0.2), "hit")
        self.assertEqual(pn.score(pn.DOWN, 0.2), "miss")
        self.assertEqual(pn.score(pn.UP, 0.01), "flat")
        self.assertIsNone(pn.score(pn.NONE, 0.5))
        self.assertIsNone(pn.score(pn.UP, None))


class Build(unittest.TestCase):
    def test_build_from_fixture(self):
        art = pn.parse_article(FIXTURE.read_text())
        art["url"] = "https://news.blizzard.com/en-us/article/24315281/x"
        d = day("2026-12-01")
        history = {i: {} for i in range(64)}
        for iid in (2678, 10284, 263512, 4339, 10051, 15057):
            history[iid % 64][str(iid)] = {"114": {"d": [[d - 3 + i, 100, 100 if i < 3 else 150, 5, 24] for i in range(7)], "h": []}}
        out = pn.build([art], ITEMS, history, 64, [114], d + 10, 123)
        self.assertEqual(out["updatedAt"], 123)
        self.assertEqual([n["d"] for n in out["notes"]], sorted((n["d"] for n in out["notes"]), reverse=True))
        spices = next(h for n in out["notes"] for h in n["items"] if h["name"] == "Mild Spices")
        self.assertEqual((spices["dir"], spices["score"]), (pn.UP, "hit"))
        flour = next(h for n in out["notes"] for h in n["items"] if h["name"] == "Simple Flour")
        self.assertEqual(flour["score"], "miss")
        # Items never priced on these houses (Motes here) are left off the note.
        motes = next(n for n in out["notes"] if n["text"].startswith("Motes"))
        self.assertEqual(motes["items"], [])
        self.assertGreaterEqual(out["score"]["hit"], 1)


if __name__ == "__main__":
    unittest.main()
