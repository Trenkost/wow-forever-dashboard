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
    "2772": ["Iron Ore", "COMMON", "Trade Goods", "Metal & Stone", "", 1],
    "4305": ["Mooncloth", "COMMON", "Trade Goods", "Cloth", "", 1],
    "13463": ["Dreamfoil", "COMMON", "Trade Goods", "Herb", "", 1],
    "8925": ["Crystal Vial", "COMMON", "Trade Goods", "Other", "", 1],
    "18256": ["Imbued Vial", "COMMON", "Trade Goods", "Other", "", 1],
    "13447": ["Elixir of the Sages", "COMMON", "Consumable", "Elixir", "", 1],
    "13510": ["Flask of the Titans", "COMMON", "Consumable", "Flask", "", 1],
    "8846": ["Gromsblood", "COMMON", "Trade Goods", "Herb", "", 1],
    "785": ["Mageroyal", "COMMON", "Trade Goods", "Herb", "", 1],
    "4300": ["Thick Hide", "COMMON", "Trade Goods", "Leather", "", 1],
    "13444": ["Major Mana Potion", "COMMON", "Consumable", "Potion", "", 1],
    "13446": ["Major Healing Potion", "COMMON", "Consumable", "Potion", "", 1],
    "13501": ["Recipe: Major Mana Potion", "COMMON", "Recipe", "Alchemy", "", 1],
    "8952": ["Roasted Quail", "COMMON", "Consumable", "Food & Drink", "", 1],
    "13468": ["Black Lotus", "COMMON", "Trade Goods", "Herb", "", 1],
    "21023": ["Dirge's Kickin' Chimaerok Chops", "COMMON", "Consumable", "Food & Drink", "", 1],
    "21025": ["Recipe: Dirge's Kickin' Chimaerok Chops", "COMMON", "Recipe", "Cooking", "", 1],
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

    def test_names_inside_longer_names_are_skipped(self):
        self.assertEqual(self.names("Spectral Iron Ore spawn rate increased."), {})
        self.assertEqual(self.names("Mooncloth Boots is now correctly learned."), {})
        self.assertEqual(self.names("The Iron Ore and Mooncloth vendor."), {"Iron Ore": "item", "Mooncloth": "item"})

    def test_class_notes_need_a_trading_word(self):
        self.assertEqual(dict(pn.match_items("Thick Hide armor per level increased.", self.idx, cat="Classes")), {})
        self.assertEqual(dict(pn.match_items("Thick Hide is now bind-on-pickup.", self.idx, cat="Classes")), {"Thick Hide": "item"})

    def test_reagent_counts_and_swaps(self):
        text = "Elixir of the Sages now requires 3 Dreamfoil (was 4) and a Crystal Vial (was Imbued Vial)."
        self.assertEqual(pn.reagent_changes(text),
                         ("Elixir of the Sages", [("Dreamfoil", -1, False), ("Crystal Vial", 1, True), ("Imbued Vial", -1, True)]))
        self.assertEqual(self.names(text), {"Elixir of the Sages": "item", "Dreamfoil": "material",
                                            "Crystal Vial": "material", "Imbued Vial": "material"})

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

    def test_recipe_cuts_make_crafts_and_reagents_cheaper(self):
        flask = "Flask of the Titans now requires 20 Gromsblood (was 30) and 6 Stonescale Oil (was 10)."
        self.assertEqual(self.g(flask, "Flask of the Titans"), pn.DOWN)
        self.assertEqual(self.g(flask, "Gromsblood", "material"), pn.DOWN)
        sages = "Elixir of the Sages now requires 3 Dreamfoil (was 4) and a Crystal Vial (was Imbued Vial)."
        self.assertEqual(self.g(sages, "Elixir of the Sages"), pn.DOWN)   # the vial swap alone says nothing
        self.assertEqual(self.g(sages, "Crystal Vial", "material"), pn.UP)
        self.assertEqual(self.g(sages, "Imbued Vial", "material"), pn.DOWN)

    def test_numbers_and_cosmetic_fixes(self):
        self.assertEqual(self.g("Stormshroud Armor 3-piece bonus changed to a 3% chance (was 4%) on melee attack of restoring 18 energy (was 30).",
                                "Stormshroud Armor"), pn.DOWN)
        self.assertEqual(self.g("Craftsman's Writ: Golden Scale Gauntlets now correctly directs players to the completion NPC.",
                                "Craftsman's Writ: Golden Scale Gauntlets"), pn.NONE)
        self.assertEqual(self.g("Gloves of Holy Might now have the correct text description.", "Gloves of Holy Might"), pn.NONE)

    def test_gathering_fix_only_for_gathered_goods(self):
        text = "Fixed a bug that prevented Cultivation from working correctly on Mageroyal."
        self.assertEqual(pn.guess(text, "Mageroyal", "item", "Herb")[:1], (pn.DOWN,))
        self.assertNotEqual(pn.guess("The Fishing Rack now provides lures for everyone.", "Fishing Rack", "item", "Other")[0], pn.DOWN)


class Groups(unittest.TestCase):
    DROPS = "All enemies that drop food, mana potions, and healing potions now drop mana potions twice as often and food somewhat less often."

    def test_each_group_judged_on_its_own_clause(self):
        self.assertEqual(pn.group_guess(self.DROPS, "mana potions")[:1], (pn.DOWN,))
        self.assertEqual(pn.group_guess(self.DROPS, "food"), (pn.UP, "Fewer food dropping or gathered: less supply", "low"))
        self.assertEqual(pn.group_guess(self.DROPS, "healing potions")[0], pn.NONE)

    def test_groups_skip_recipes_and_need_a_supply_line(self):
        got = pn.group_items(self.DROPS, ITEMS)
        self.assertEqual(sorted(got["mana potions"]), [13444])      # not the recipe
        self.assertEqual(sorted(got["food"]), [8952, 21023])
        self.assertEqual(pn.group_items("Herbs in Feralas now have the correct tooltip.", ITEMS), {})
        herbs = pn.group_items("Herbs now yield twice as many herbs when gathered.", ITEMS)["herbs"]
        self.assertEqual(sorted(herbs), [785, 8846, 13463, 13468])

    def test_no_longer_bop_means_more_supply(self):
        self.assertEqual(pn.guess("Gromsblood is no longer Bind-on-Pickup.", "Gromsblood", "item")[:1], (pn.DOWN,))
        self.assertEqual(pn.guess("Motes of Unstable Magic are now soulbound.", "Motes of Unstable Magic", "item")[0], pn.NONE)

    def test_bonus_item_and_its_sources(self):
        text = "High-level herbs (Gromsblood, Dreamfoil, and Black Lotus) have a 1-3% chance to also contain 1 bonus Black Lotus."
        self.assertEqual(pn.guess(text, "Black Lotus", "item", "Herb")[:1], (pn.DOWN,))
        self.assertEqual(pn.guess(text, "Dreamfoil", "item", "Herb")[::2], (pn.DOWN, "low"))
        self.assertEqual(pn.guess("Hats have a chance to contain a bonus Black Lotus.", "Hats", "item", "Other")[0], pn.NONE)

    def test_recipe_lines_map_dishes_to_their_recipes(self):
        idx = pn.name_index(ITEMS)
        got = dict(pn.match_items("The following recipes can now be learned by all cooks: Dirge's Kickin' Chimaerok Chops.", idx))
        self.assertEqual(got.get("Recipe: Dirge's Kickin' Chimaerok Chops"), "recipe")

    def test_products_follow_their_reagents(self):
        recipes = {"recipes": {"1": ["Flask of the Titans", "Alchemy", 13510, 1, [[8846, 30], [8925, 1]]],
                               "2": ["Elixir of the Sages", "Alchemy", 13447, 1, [[13463, 1], [8925, 50]]]}}
        prices = {8846: 100, 8925: 5, 13463: 100}
        out = pn.downstream({8846: (pn.DOWN, "Gromsblood"), 13463: (pn.DOWN, "Dreamfoil")}, recipes, prices.get)
        self.assertEqual(out, {13510: (pn.DOWN, "Made from Gromsblood: cheaper to craft")})  # vials are most of the Elixir's cost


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
    def test_build_from_fixture_scores_against_the_market(self):
        art = pn.parse_article(FIXTURE.read_text())
        art["url"] = "https://news.blizzard.com/en-us/article/24315281/x"
        d = day("2026-12-01")
        history = {i: {} for i in range(64)}

        def put(iid, after):
            history[iid % 64][str(iid)] = {"114": {"d": [[d - 3 + i, 100, 100 if i < 3 else after, 10, 24] for i in range(7)], "h": []}}
        # The market (these filler items) rose 10%; Mild Spices 50%, Simple Flour 10%.
        for iid in range(50000, 50011):
            put(iid, 110)
        put(2678, 150)
        put(10284, 110)
        put(263512, 110)
        out = pn.build([art], ITEMS, history, 64, [114], d + 10, 123)
        self.assertEqual(out["updatedAt"], 123)
        self.assertEqual(out["scoredOn"], "net")
        self.assertEqual([n["d"] for n in out["notes"]], sorted((n["d"] for n in out["notes"]), reverse=True))
        hits = {h["name"]: h for n in out["notes"] for h in n["items"]}
        spices, flour = hits["Mild Spices"], hits["Simple Flour"]
        self.assertAlmostEqual(spices["mkt"], 0.1)
        self.assertAlmostEqual(spices["net"], round(1.5 / 1.1 - 1, 4))
        self.assertEqual((spices["dir"], spices["score"]), (pn.UP, "hit"))
        self.assertEqual(spices["conf"], "low")             # vendors sell Mild Spices
        self.assertEqual((flour["dir"], flour["score"]), (pn.DOWN, "flat"))  # moved with the market
        self.assertEqual(out["score"], {"hit": 1, "miss": 0, "flat": 1})
        self.assertEqual(out["scoreSure"], {"hit": 0, "miss": 0, "flat": 1})  # medium calls only
        # Items never priced on these houses (Motes here) are left off the note.
        motes = next(n for n in out["notes"] if n["text"].startswith("Motes"))
        self.assertEqual(motes["items"], [])

    def test_build_adds_groups_and_products(self):
        art = {"url": "u", "title": "t", "published": None,
               "notes": [{"d": "2026-12-17", "cat": "Items", "sub": "", "text": "Herbs now yield twice as many herbs when gathered."}]}
        d = day("2026-12-17")
        history = {i: {} for i in range(64)}
        for iid in (8846, 13510, 8925):
            history[iid % 64][str(iid)] = {"114": {"d": [[d - 3 + i, 100, 100, 10, 24] for i in range(7)], "h": []}}
        recipes = {"recipes": {"1": ["Flask of the Titans", "Alchemy", 13510, 1, [[8846, 30], [8925, 1]]]}}
        hits = {h["name"]: h for h in pn.build([art], ITEMS, history, 64, [114], d + 10, 1, recipes)["notes"][0]["items"]}
        self.assertEqual((hits["Gromsblood"]["role"], hits["Gromsblood"]["dir"]), ("group", pn.DOWN))
        self.assertEqual((hits["Flask of the Titans"]["role"], hits["Flask of the Titans"]["dir"], hits["Flask of the Titans"]["conf"]),
                         ("product", pn.DOWN, "low"))

    def test_net_move(self):
        self.assertAlmostEqual(pn.net_move(0.0, -0.1), round(1 / 0.9 - 1, 4))
        self.assertIsNone(pn.net_move(None, 0.1))
        self.assertEqual(pn.net_move(0.2, None), 0.2)


if __name__ == "__main__":
    unittest.main()
