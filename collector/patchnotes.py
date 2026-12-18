"""Blizzard hotfix and patch notes for WoW: Forever, matched to auction house items.

Blizzard keeps one living "WoW: Forever Hotfixes" article on news.blizzard.com
(same article id, a new slug and title each time a day is added) with dated
sections, newest first. Patch notes come as separate articles. Both are plain
server-rendered HTML, so the standard library's HTMLParser reads them.

Each run:
  1. reads the World of Warcraft news feed page for Forever hotfix and patch
     note articles (plus the known hotfix article id, in case the feed moves),
  2. splits each article into notes: date, category, sub-heading, text,
  3. finds the items each note names, by exact name against items.json
     (only items seen on the auction house, so everything found is tradeable),
  4. guesses a price direction for each item from simple rules, and
  5. measures what the price actually did around the note's date, so the
     guesses are scored against reality on the page.

Everything here is best effort: a failure keeps the previous file from the site.
"""

from __future__ import annotations

import html
import json
import re
from datetime import date, datetime, timezone
from html.parser import HTMLParser

FEED_URL = "https://news.blizzard.com/en-us/feed/world-of-warcraft"
ARTICLE_BASE = "https://news.blizzard.com"
HOTFIX_ARTICLE = "/en-us/article/24315281"     # the living "WoW: Forever Hotfixes" post
# A browser-like agent: the news site is a public web page meant for browsers.
BROWSER_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/131.0 Safari/537.36 wow-forever-dashboard")

ARTICLE_RE = re.compile(r"/en-us/article/(\d+)/([a-z0-9-]+)")
DATE_RE = re.compile(r"^(January|February|March|April|May|June|July|August|September|October|November|December)"
                     r" (\d{1,2}), (20\d\d)$")
MONTHS = {m: i for i, m in enumerate(["January", "February", "March", "April", "May", "June", "July", "August",
                                       "September", "October", "November", "December"], 1)}

WINDOW = 3          # days before and after a note to compare prices over
MIN_MOVE = 0.05     # a move under 5% counts as "flat"
MIN_NAME = 5        # shortest item name matched; shorter ones are too often ordinary words
# Item names that are also common words, spell or place names in notes.
NAME_STOPLIST = {"Blizzard", "Execute", "Cleave", "Charge", "Starfall", "Moonfire", "Thorns", "Revive",
                 "Explosive Trap", "Frost Trap", "Holy Power", "Sprint", "Blink", "Dash", "Healing Potion",
                 "Ghoul Plague", "Dreamfall", "Singularity", "Mycosis", "Escape Plan", "Revelation",
                 "Blight", "Hurricane", "Anvil", "Hammer", "Destiny", "Serenity", "Vendetta", "Flail"}


def is_forever_article(slug: str) -> bool:
    s = slug.lower()
    return "forever" in s and any(k in s for k in ("hotfix", "patch-notes", "update-notes", "content-update"))


def find_articles(feed_html: str) -> list[str]:
    """Article paths for Forever hotfixes and patch notes, one per article id."""
    seen, out = set(), []
    for m in ARTICLE_RE.finditer(feed_html):
        if m.group(1) in seen or not is_forever_article(m.group(2)):
            continue
        seen.add(m.group(1))
        out.append(m.group(0))
    return out


# --------------------------------------------------------------------------
# Article parsing
# --------------------------------------------------------------------------

class _Notes(HTMLParser):
    """Walks the article body. A <p> that is a whole date starts a day; a short
    bold <p> is a category; a bold run at the start of an <li> is a sub-heading
    for the items nested under it; every <li> without nested items is a note."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.published = None
        self.in_body = 0          # depth inside the class="blog" element
        self.body_tag = None
        self.depth = 0
        self.tag_stack: list[str] = []
        self.p_text: list[str] | None = None
        self.p_bold = False
        self.li_stack: list[dict] = []     # open <li>: text, strong text, has children
        self.in_strong = 0
        self.in_title = False
        self.in_ld = False
        self.ld_text: list[str] = []
        self.date = None
        self.cat = ""
        self.notes: list[dict] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "script" and a.get("type") == "application/ld+json":
            self.in_ld, self.ld_text = True, []
        if tag == "h1":
            self.in_title = True
        # The body is <section class="blog"> on the live site (it has been a <div> too):
        # count nesting of whichever tag opened it.
        if self.in_body and tag == self.body_tag:
            self.in_body += 1
        elif not self.in_body and "blog" in (a.get("class") or "").split():
            self.in_body, self.body_tag = 1, tag
        if not self.in_body:
            return
        if tag == "strong":
            self.in_strong += 1
        if tag == "p":
            self.p_text, self.p_bold = [], False
        elif tag == "li":
            if self.li_stack:
                self.li_stack[-1]["kids"] = True
            self.li_stack.append({"text": [], "head": [], "kids": False, "started": False})
        elif tag == "br" and self.li_stack:
            self.li_stack[-1]["text"].append(" ")

    def handle_endtag(self, tag):
        if tag == "script" and self.in_ld:
            self.in_ld = False
            try:
                ld = json.loads("".join(self.ld_text))
                if ld.get("@type") == "NewsArticle":
                    self.published = ld.get("datePublished")
                    self.title = ld.get("headline", "") or self.title
            except (ValueError, AttributeError):
                pass
        if tag == "h1":
            self.in_title = False
        if not self.in_body:
            return
        if tag == self.body_tag:
            self.in_body -= 1
            return
        if tag == "strong":
            self.in_strong = max(0, self.in_strong - 1)
        if tag == "p" and self.p_text is not None:
            t = _clean("".join(self.p_text))
            self.p_text = None
            m = DATE_RE.match(t)
            if m:
                self.date = date(int(m.group(3)), MONTHS[m.group(1)], int(m.group(2))).isoformat()
                self.cat = ""
            elif self.p_bold and t and len(t) <= 60:
                self.cat = t
        elif tag == "li" and self.li_stack:
            li = self.li_stack.pop()
            if not li["kids"]:
                text = _clean("".join(li["text"]))
                if text and not text.lower().startswith("developers"):
                    heads = [h for h in (_clean("".join(x["head"])) for x in self.li_stack) if h]
                    self.notes.append({"d": self.date, "cat": self.cat, "sub": " › ".join(heads), "text": text})

    def handle_data(self, data):
        if self.in_ld:
            self.ld_text.append(data)
            return
        if self.in_title and not self.published:  # the ld+json headline wins when there is one
            self.title += data
        if not self.in_body:
            return
        if self.p_text is not None:
            self.p_text.append(data)
            if self.in_strong and data.strip():
                self.p_bold = True
        if self.li_stack:
            li = self.li_stack[-1]
            if self.in_strong and not li["started"]:
                li["head"].append(data)
            else:
                if data.strip():
                    li["started"] = True
                li["text"].append(data)


def _clean(s: str) -> str:
    s = html.unescape(s).replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", s).strip()


def parse_article(page: str) -> dict:
    """{"title", "published", "notes": [{d, cat, sub, text}]}. Notes before the first
    dated heading (patch notes have none) take the article's publish date."""
    p = _Notes()
    p.feed(page)
    pub = (p.published or "")[:10] or None
    notes = []
    for n in p.notes:
        n["d"] = n["d"] or pub
        if n["d"]:
            notes.append(n)
    return {"title": _clean(p.title), "published": pub, "notes": notes}


# --------------------------------------------------------------------------
# Item matching
# --------------------------------------------------------------------------

def name_index(items: dict) -> dict[str, list[int]]:
    """Item name -> ids (one name can cover several ids, e.g. random-suffix bases)."""
    idx: dict[str, list[int]] = {}
    for k, info in items.items():
        if not info or not isinstance(info, list) or not info[0]:
            continue
        name = _clean(str(info[0]))
        if len(name) < MIN_NAME or name in NAME_STOPLIST:
            continue
        idx.setdefault(name, []).append(int(k))
    return idx


def _name_regex(idx: dict[str, list[int]]):
    names = sorted(idx, key=len, reverse=True)  # longest first, so "Bolt of Silk Cloth" beats "Silk Cloth"
    if not names:
        return None
    return re.compile(r"(?<![\w'])(" + "|".join(re.escape(n) for n in names) + r")(?![\w])")


RECIPE_PREFIXES = ("Formula: ", "Recipe: ", "Pattern: ", "Plans: ", "Schematic: ", "Manual: ")
BOLTS_RE = re.compile(r"(\d+) bolts? of (\w+)(?: cloth)? \(was (\d+)", re.I)
RATHER_RE = re.compile(r"require (.+?) to craft rather than (.+?)[.,]", re.I)
FEWER_RE = re.compile(r"now only requires? (?:one|an?|\d+) (.+?) to craft", re.I)


# Words that may sit right before an item name without making it part of a longer name.
LEAD_OK = {"The", "A", "An", "All", "Both", "Each", "Every", "Your", "Their", "Some", "Many", "Fixed", "Corrected",
           "Removed", "Added", "Increased", "Reduced", "Updated", "Players", "New", "Old"}
# "Classes" notes are about talents and spells; an item name there is usually a talent that shares it
# (Thick Hide, Boot Knife). Only lines about trading or crafting count there.
CLASS_ITEM_HINT = re.compile(r"bind|vendor|reagent|sell|sold|purchas|craft|auction|trade", re.I)
# "3 Dreamfoil (was 4)", "a Crystal Vial (was Imbued Vial)", "20 Gromsblood (was 30)"
QTY_RE = re.compile(r"(?:(\d+)|\b(?:an?|one)) ([A-Z][\w']*(?: (?:of |the )?[A-Z][\w']*)*) \(was (?:(\d+)\b ?)?(?:(?:an? )?([A-Z][\w']*(?: (?:of |the )?[A-Z][\w']*)*))?\)")
SUBJECT_RE = re.compile(r"^(?:The )?(.+?) now (?:only )?requires? ")


def _inside_longer_name(text: str, start: int, end: int) -> bool:
    """True when the match is glued to other capitalised words, e.g. "Iron Ore" in
    "Spectral Iron Ore" or "Mooncloth" in "Mooncloth Boots"."""
    before = re.search(r"([A-Z][\w']*) $", text[:start])
    if before and before.group(1) not in LEAD_OK and not re.search(r"[.:;!?\-] *[A-Z][\w']* $", text[:start]):
        return True
    after = re.match(r" ([A-Z][\w']*)", text[end:])
    return bool(after)


def reagent_changes(text: str) -> tuple[str | None, list[tuple[str, int, bool]]]:
    """For "X now requires 3 A (was 4) and a B (was C)": the crafted item X and
    [(reagent, +1 more needed | -1 fewer needed, swapped)]. A swapped reagent counts
    the new one as +1 and the old one as -1."""
    m = SUBJECT_RE.search(text)
    if not m:
        return None, []
    changes = []
    for q in QTY_RE.finditer(text):
        now_n = int(q.group(1)) if q.group(1) else 1
        was_n = int(q.group(3)) if q.group(3) else 1
        if q.group(4) and q.group(4) != q.group(2):      # swapped for another reagent
            changes += [(q.group(2), 1, True), (q.group(4), -1, True)]
        elif now_n != was_n:
            changes.append((q.group(2), 1 if now_n > was_n else -1, False))
    return m.group(1), changes


# Lines that change a whole kind of item without naming one ("herbs harvested per node",
# "drop mana potions twice as often"). Each pattern maps to a test on the item's
# [name, quality, class, subclass].
def _is_recipe(name: str) -> bool:
    return "Writ" in name or name.startswith(tuple(RECIPE_PREFIXES) + ("Manual",))


GROUPS = [
    (re.compile(r"\bherbs?\b", re.I), "herbs",
     lambda i: i[2] == "Trade Goods" and i[3] == "Herb" and "Seed" not in i[0]),
    (re.compile(r"\b(ore|mining nodes?|mineral (veins?|deposits?))\b", re.I), "ore",
     lambda i: i[2] == "Trade Goods" and i[3] == "Metal & Stone" and i[0].endswith(" Ore")),
    (re.compile(r"\bmana potions?\b", re.I), "mana potions", lambda i: "Mana Potion" in i[0] and not _is_recipe(i[0])),
    (re.compile(r"\bhealing potions?\b", re.I), "healing potions",
     lambda i: "Healing Potion" in i[0] and not _is_recipe(i[0])),
    (re.compile(r"\b(leathers?|hides?|skins)\b", re.I), "leather",
     lambda i: i[2] == "Trade Goods" and i[3] == "Leather" and not i[0].startswith(("Cured", "Pattern"))),
    (re.compile(r"\bfood\b", re.I), "food", lambda i: i[2] == "Consumable" and i[3] == "Food & Drink" and not _is_recipe(i[0])),
]
# Only lines about getting more or less of something (gathering, drops) use the groups,
# so "food" in "Well Fed food" or "herbs" in a quest name doesn't pull in every item.
GROUP_LINE = re.compile(r"harvest|gather|per node|\bdrops?\b|dropped|loot|skinn|min(e|ing)\b|spawn", re.I)


def group_items(text: str, items: dict) -> dict[str, list[int]]:
    """{group label: [item ids]} for the item groups a supply line talks about."""
    if not GROUP_LINE.search(text):
        return {}
    out: dict[str, list[int]] = {}
    for rx, label, test in GROUPS:
        if rx.search(text):
            ids = [int(k) for k, v in items.items() if ":" not in str(k) and v and len(v) > 3 and test(v)]
            if ids:
                out[label] = ids
    return out


def group_guess(text: str, label: str) -> tuple[int, str, str]:
    """Direction for a group named on a supply line. Each group is judged on its own
    clause, so "mana potions twice as often and food somewhat less often" splits."""
    key = re.compile(r"\b" + label.split()[0].rstrip("s"))
    others = re.compile(r"\b(" + "|".join(g[1].split()[0].rstrip("s") for g in GROUPS if g[1] != label) + ")")
    conf = "low" if label == "food" else "medium"  # "food" is hundreds of items that trade differently
    less = r"less often|reduced|decreased|lowered|fewer|no longer drop"
    more = r"twice|more often|increased|doubled|more common|additional|bonus|\d+% more|can now drop"
    for part in re.split(r",|;|\.\s| and | but ", text.lower()):
        found = key.search(part)
        if not found:
            continue
        own = part[found.start():]
        # "healing potions now drop mana potions twice as often": the verb belongs to mana potions
        cut = others.search(own, 1)
        own = own[:cut.start()] if cut else own
        if re.search(more, own):
            return DOWN, f"More {label} dropping or gathered: more supply", conf
        if re.search(less, own):
            return UP, f"Fewer {label} dropping or gathered: less supply", conf
    return NONE, "Named on a drop line, but its own amount isn't changed", "low"


def match_items(text: str, idx: dict[str, list[int]], rx=None, cat: str = "") -> list[tuple[str, str]]:
    """[(name, role)] named in the text. role: "item" when named outright,
    "recipe" for the recipe that teaches a named enchant or craft, "material"
    for a reagent a recipe change asks more (or less) of."""
    if cat.lower().startswith("class") and not CLASS_ITEM_HINT.search(text):
        return []
    rx = rx or _name_regex(idx)
    found: dict[str, str] = {}
    if rx:
        for m in rx.finditer(text):
            if not _inside_longer_name(text, m.start(1), m.end(1)):
                found.setdefault(m.group(1), "item")
    # "The following recipes ...: Bat Hachee, Flank au Poivre" names the dishes; the change is
    # to the recipe items, so those are matched too.
    if re.search(r"\b(recipes?|patterns?|formulas?|plans|schematics?)\b", text, re.I):
        for dish in [n for n, r in found.items() if r == "item"]:
            for p in RECIPE_PREFIXES:
                if p + dish in idx:
                    found.setdefault(p + dish, "recipe")
    # "Enchant Bracer - Lesser Deflection" is a spell; the tradeable thing is its formula.
    for m in re.finditer(r"Enchant [A-Z][\w]* ?-? [A-Z][\w' ]*?(?= and |,|\.| now| is| has| \(|$)", text):
        for p in RECIPE_PREFIXES:
            if p + m.group(0) in idx:
                found.setdefault(p + m.group(0), "recipe")
    for m in BOLTS_RE.finditer(text):
        name = f"Bolt of {m.group(2).capitalize()}" + (" Cloth" if m.group(2).lower() in ("linen", "wool", "silk", "mageweave") else "")
        for n in (name, f"Bolt of {m.group(2).capitalize()}"):
            if n in idx:
                found[n] = "material"
                break
    for name, _, _ in reagent_changes(text)[1]:
        for n in (name, name.rstrip("s")):
            if n in idx:
                found[n] = "material"
                break
    m = RATHER_RE.search(text)
    if m:
        for part in (m.group(1), m.group(2)):
            n = re.sub(r"^(an?|one|\d+) ", "", part.strip())
            if n in idx:
                found[n] = "material"
    m = FEWER_RE.search(text)
    if m and m.group(1) in idx:
        found[m.group(1)] = "material"
    return list(found.items())


# --------------------------------------------------------------------------
# Direction rules. Deliberately simple and explainable; the page scores them
# against what prices actually did, so a bad rule shows up.
# --------------------------------------------------------------------------

UP, DOWN, NONE = 1, -1, 0


# Fixes that only change text, looks or directions: no effect on what the item does.
COSMETIC = re.compile(r"description|tooltip|texture|visual|display|appear|oriented|sheathed|renamed|name of|"
                      r"directs players|marked on your map|icon|sound", re.I)
# Gathering more of something: the herb, ore or fish is easier to come by.
GATHER = re.compile(r"cultivation|herbalism|mining|skinning|fishing|spawn rate|respawn|gather", re.I)


# "3% chance (was 4%)", "restoring 18 energy (was 30)", "+5 Defense (was incorrectly +2)"
WAS_RE = re.compile(r"(\d+(?:\.\d+)?)%?[^()]{0,40}?\((?:was|from) (?:incorrectly )?\+?(\d+(?:\.\d+)?)%?")
GATHERED = {"Herb", "Metal & Stone", "Cooking", "Leather", "Cloth", "Elemental"}


def numbers_direction(text: str) -> int:
    """+1 when every "N (was M)" in the text went up, -1 when every one went down, else 0."""
    signs = {(float(a) > float(b)) - (float(a) < float(b)) for a, b in WAS_RE.findall(text)} - {0}
    return signs.pop() if len(signs) == 1 else 0


def guess(text: str, name: str, role: str, sub: str = "") -> tuple[int, str, str]:
    """(direction, reason, confidence) for one item named in a note.

    Backtested on Forever's hotfixes from Nov 5 to Dec 11 against the market value
    3 days after vs 3 days before, net of the whole market's move: supply and
    reagent rules (an economic reason the price should move) were right far more
    often than "the item got better" rules, so only they get medium confidence."""
    t = text.lower()
    n = name.lower()
    if role == "material":
        m = BOLTS_RE.search(text)
        if m:
            more = int(m.group(1)) > int(m.group(3))
            return (UP, "Recipes now need more of it: more demand", "medium") if more else \
                   (DOWN, "Recipes now need less of it: less demand", "medium")
        for r, d, _ in reagent_changes(text)[1]:
            if n in (r.lower(), r.lower().rstrip("s")):
                return (UP, "Recipes now need more of it: more demand", "medium") if d > 0 else \
                       (DOWN, "Recipes now need less of it: less demand", "medium")
        m = RATHER_RE.search(text)
        if m:
            if n in m.group(1).lower():
                return UP, "Now a required reagent: new demand", "medium"
            return DOWN, "No longer a required reagent: demand drops", "medium"
        if FEWER_RE.search(text):
            return DOWN, "Recipes now need less of it: less demand", "medium"
    if COSMETIC.search(t) and not re.search(r"\d+%|increased|reduced|now (grants?|gives?)", t):
        return NONE, "Looks or text only: no effect on price", "low"
    # "no longer Bind-on-Pickup" is the opposite of "now Bind-on-Pickup": check it first.
    if re.search(r"no longer (be )?(soulbound|bind[- ]on[- ]pickup|bop)|now tradeable|can now be traded|"
                 r"bind[- ]on[- ]equip \(was (soulbound|bind[- ]on[- ]pickup)", t):
        if role == "item" and re.search(r"\brecipes?\b|\bpatterns?\b|\bformulas?\b", t):
            return DOWN, "More players can learn to make it: more supply", "low"
        return DOWN, "Becomes tradeable: more supply on the auction house", "medium"
    if re.search(r"soulbound|bind[- ]on[- ]pickup|no longer (be )?trad", t):
        return NONE, "Becomes untradeable: new copies leave the auction house", "medium"
    if re.search(r"(sell|vendor) (value|price)[^.]*(reduced|lowered|decreased)|sell to vendors for \d+ copper each \(was", t):
        return NONE, "Vendor price change: matters only near the vendor floor", "low"
    if sub in GATHERED and GATHER.search(t) and re.search(r"increased|now work|working correctly|succeed|more reliabl|fixed|now provides?", t):
        return DOWN, "Easier to gather: more supply", "low"
    # "1-3% chance to also contain 1 bonus Black Lotus": the bonus item gets more supply; the
    # other items on the line are only where it comes from.
    m = re.search(r"bonus ([A-Z][\w']*(?: [A-Z][\w']*)*)", text)
    if m:
        if n == m.group(1).lower():
            return DOWN, "Easier to get: more supply", "medium"
        if sub in GATHERED:  # gathering it now also pays out the bonus: more people farm it
            return DOWN, f"Gathering it now also gives bonus {m.group(1)}: more people farm it", "low"
        return NONE, "Named as a source of the bonus, not changed itself", "low"
    if re.search(r"(can again be purchased|now (sold|available) (by|from|at)|can now be purchased|drop (rate|chance)[^.]*increased|"
                 r"now drops|can now drop|more common|twice as often|more often|harvested[^.]*increased|doubled)", t):
        return DOWN, "Easier to get: more supply", "medium"
    if re.search(r"drop (rate|chance)[^.]*(reduced|decreased|lowered)|no longer (sold|drops|available)|removed from", t):
        return UP, "Harder to get: less supply", "medium"
    if re.search(r"fixed (an issue|a bug)[^.]*prevented[^.]*(learn|vendor|purchas|sold)", t):
        return DOWN, "Its recipe can be learned or bought again: more supply", "medium"
    if role in ("item", "recipe"):
        subject, changes = reagent_changes(text)
        changes += [("bolts", 1 if int(b.group(1)) > int(b.group(3)) else -1, False) for b in BOLTS_RE.finditer(text)]
        if subject and changes and n in subject.lower():
            # Only the counts matter here: a swapped reagent alone says nothing about cost.
            counts = [d for _, d, swapped in changes if not swapped]
            if counts and all(d < 0 for d in counts):
                return DOWN, "Cheaper to craft: crafters can undercut", "medium"
            if counts and all(d > 0 for d in counts):
                return UP, "Costs more to craft: higher price floor", "medium"
            return NONE, "Reagents changed: crafting cost shifts", "low"
    if re.search(r"(require|rather than|only requires)[^.]*to craft", t) and role == "item":
        return NONE, "Reagents changed: crafting cost shifts", "low"
    nums = numbers_direction(text)
    if nums > 0:
        return UP, "Item got stronger: more demand", "low"
    if nums < 0:
        return DOWN, "Item got weaker: less demand", "low"
    if re.search(r"(\d+% |increased|now grants? (their|its) (stated|full)|no longer class restricted|no longer has a level requirement|"
                 r"now available to|can now be used|now work(s)? (correctly|as intended)|no longer requires)", t) and \
            not re.search(r"reduced|decreased|lowered", t):
        return UP, "Item got better or more usable: more demand", "low"
    if re.search(r"fixed (an issue|a bug)[^.]*(not|n't|prevented)", t):
        return UP, "A bug that broke it is fixed: more demand", "low"
    if re.search(r"(reduced|decreased|lowered|no longer (stacks|procs|activates|affects|works)|now only)", t):
        return DOWN, "Item got weaker or narrower: less demand", "low"
    return NONE, "No clear effect on price", "low"


# --------------------------------------------------------------------------
# Outcome: what the price did around the note
# --------------------------------------------------------------------------

def day_of(iso: str) -> int:
    return int(datetime.fromisoformat(iso).replace(tzinfo=timezone.utc).timestamp() // 86400)


def price_move(entries: dict, house_ids: list[int], day: int, today: int, window: int = WINDOW):
    """Change in market value, averaged over houses: the `window` days after the note
    against the `window` days before it. The note's own day is left out (the hotfix
    hour isn't known). None while there aren't enough days on either side."""
    import invest
    if today <= day + 1:
        return None
    moves = []
    for hid in house_ids:
        e = (entries or {}).get(str(hid)) or {}
        s = invest.daily_series(e)
        before = [m for d, m, q in s if day - window <= d < day]
        after = [m for d, m, q in s if day < d <= day + window and d < today + 1]
        if len(before) >= 2 and len(after) >= 1:
            b, a = sum(before) / len(before), sum(after) / len(after)
            if b > 0:
                moves.append(a / b - 1)
    if not moves:
        return None
    return round(sum(moves) / len(moves), 4)


MARKET_MIN_QTY = 5   # items with fewer units listed are too thin to stand for "the market"


def market_moves(history: dict, house_ids: list[int], days: set[int], today: int, window: int = WINDOW) -> dict[int, float]:
    """The whole market's move around each day: the median, over items with at least
    MARKET_MIN_QTY units listed, of the same before/after change price_move takes.
    Prices drift a lot early in a server's life (down 8-12% in some 3-day windows in
    Forever's first month), so a guess is scored on the item's move net of this."""
    import invest
    days = {d for d in days if today > d + 1}
    per_day: dict[int, list[float]] = {d: [] for d in days}
    if not days:
        return {}
    for shard in history.values():
        for key, entries in shard.items():
            if ":" in str(key):
                continue
            series = [invest.daily_series((entries or {}).get(str(h)) or {}) for h in house_ids]
            for d in days:
                moves = []
                for s in series:
                    before = [(m, q) for dd, m, q in s if d - window <= dd < d]
                    after = [m for dd, m, q in s if d < dd <= d + window and dd < today + 1]
                    if len(before) >= 2 and after and sum(q for _, q in before) / len(before) >= MARKET_MIN_QTY:
                        b = sum(m for m, _ in before) / len(before)
                        if b > 0:
                            moves.append(sum(after) / len(after) / b - 1)
                if moves:
                    per_day[d].append(sum(moves) / len(moves))
    out = {}
    for d, mv in per_day.items():
        if mv:
            mv.sort()
            out[d] = round(mv[len(mv) // 2], 4)
    return out


def net_move(move, market):
    """The item's move with the market's move taken out."""
    if move is None or market is None:
        return move
    return round((1 + move) / (1 + market) - 1, 4)


def score(direction: int, move) -> str | None:
    """hit | miss | flat, or None while the outcome is unknown or there was no call."""
    if move is None or direction == NONE:
        return None
    if abs(move) < MIN_MOVE:
        return "flat"
    return "hit" if (move > 0) == (direction > 0) else "miss"


# --------------------------------------------------------------------------
# Build
# --------------------------------------------------------------------------

DOWNSTREAM_SHARE = 0.3   # a reagent must be this share of a recipe's reagent cost to pass its move on
DOWNSTREAM_MAX = 40      # products listed per note


def _last_price(entries: dict, house_ids: list[int]):
    import invest
    vals = []
    for h in house_ids:
        s = invest.daily_series((entries or {}).get(str(h)) or {})
        if s:
            vals.append(s[-1][1])
    return sum(vals) / len(vals) if vals else None


def downstream(calls: dict[int, tuple[int, str]], recipes: dict | None, price) -> dict[int, tuple[int, str]]:
    """{product id: (direction, reason)} for crafted items whose reagents a note makes
    cheaper or dearer. calls: {reagent id: (direction, name)} (medium-confidence material
    and supply calls). A product follows when the changed reagents are at least
    DOWNSTREAM_SHARE of its reagent cost at current prices, and all move the same way."""
    out: dict[int, tuple[int, str]] = {}
    for r in ((recipes or {}).get("recipes") or {}).values():
        try:
            product, reagents = int(r[2]), [(int(i), q) for i, q in r[4]]
        except (IndexError, TypeError, ValueError):
            continue
        hit = [(i, q) for i, q in reagents if i in calls]
        if not hit or product in calls or product in out:
            continue
        dirs = {calls[i][0] for i, _ in hit}
        if len(dirs) != 1:
            continue
        cost = {i: (price(i) or 0) * q for i, q in reagents}
        total = sum(cost.values())
        if total <= 0 or sum(cost[i] for i, _ in hit) / total < DOWNSTREAM_SHARE:
            continue
        d = dirs.pop()
        names = ", ".join(sorted({calls[i][1] for i, _ in hit}))
        out[product] = (d, f"Made from {names}: {'cheaper' if d < 0 else 'dearer'} to craft")
    return out


def build(articles: list[dict], items: dict, history: dict, shards: int, house_ids: list[int], today: int,
          now: int, recipes: dict | None = None) -> dict:
    """articles: [{"url", "title", "published", "notes"}] -> patchnotes.json.

    Each item on a note gets move (its own change), mkt (the whole market's change
    over the same days) and net (move with mkt taken out). The score uses net, so a
    guess isn't marked right or wrong just because every price fell that week.
    score tallies every call; scoreSure only the medium-confidence ones.

    Besides items a note names, a note adds item groups it changes ("herbs", "mana
    potions": role "group") and, with the recipe book, the crafted items made from
    what it changes (role "product")."""
    try:
        from crafting import VENDOR_REAGENTS
    except Exception:  # pragma: no cover
        VENDOR_REAGENTS = set()
    idx = name_index(items)
    rx = _name_regex(idx)
    pending, seen = [], set()
    for art in articles:
        for n in art["notes"]:
            key = (n["d"], n["text"])
            if key in seen:  # the same line in a hotfix post and a patch-notes post
                continue
            seen.add(key)
            pending.append((art, n))
    market = market_moves(history, house_ids, {day_of(n["d"]) for _, n in pending}, today)

    def entries_of(iid):
        sh = history.get(iid % shards, {})
        return sh.get(str(iid)) or sh.get(iid)

    prices: dict[int, float | None] = {}

    def price(iid):
        if iid not in prices:
            prices[iid] = _last_price(entries_of(iid), house_ids)
        return prices[iid]

    notes = []
    for art, n in pending:
        hits, have = [], {}
        day = day_of(n["d"])

        def add(iid, name, role, direction, why, conf):
            entries = entries_of(iid)
            if not entries:
                return  # never priced here: not worth listing
            if iid in have and (direction == NONE or hits[have[iid]]["dir"] != NONE):
                return  # keep the first call, unless it had no direction and this one does
            c, w = conf, why
            if iid in VENDOR_REAGENTS and direction != NONE:
                c, w = "low", why + " (vendors sell it too, which caps the price)"
            move = price_move(entries, house_ids, day, today)
            net = net_move(move, market.get(day))
            hit = {"id": iid, "name": name, "role": role, "dir": direction, "why": w, "conf": c,
                   "move": move, "mkt": market.get(day), "net": net, "score": score(direction, net)}
            if iid in have:
                hits[have[iid]] = hit
            else:
                have[iid] = len(hits)
                hits.append(hit)

        for name, role in match_items(n["text"], idx, rx, n.get("cat", "")):
            info = items.get(str(idx[name][0])) or []
            direction, why, conf = guess(n["text"], name, role, info[3] if len(info) > 3 else "")
            for iid in idx[name]:
                add(iid, name, role, direction, why, conf)
        for label, ids in group_items(n["text"], items).items():
            direction, why, conf = group_guess(n["text"], label)
            if direction == NONE:
                continue  # the group is named, but this line doesn't change how much of it there is
            for iid in ids:
                add(iid, items[str(iid)][0], "group", direction, why, conf)
        calls = {h["id"]: (h["dir"], h["name"]) for h in hits
                 if h["dir"] != NONE and h["conf"] == "medium" and h["role"] in ("material", "group", "item")}
        if calls and recipes:
            prod = downstream(calls, recipes, price)
            for iid, (direction, why) in sorted(prod.items(), key=lambda kv: -(price(kv[0]) or 0))[:DOWNSTREAM_MAX]:
                if str(iid) in items:
                    add(iid, items[str(iid)][0], "product", direction, why, "low")
        notes.append({"d": n["d"], "cat": n["cat"], "sub": n["sub"], "text": n["text"],
                      "src": art["url"], "items": hits, **({"seen": n["seen"]} if n.get("seen") else {})})
    notes.sort(key=lambda n: n["d"], reverse=True)
    tally = {"hit": 0, "miss": 0, "flat": 0}
    tally_sure = {"hit": 0, "miss": 0, "flat": 0}
    for n in notes:
        for h in n["items"]:
            if h["score"]:
                tally[h["score"]] += 1
                if h["conf"] != "low":
                    tally_sure[h["score"]] += 1
    return {"updatedAt": now, "window": WINDOW, "minMove": MIN_MOVE, "scoredOn": "net",
            "sources": [{"url": a["url"], "title": a["title"], "published": a.get("published")} for a in articles],
            "score": tally, "scoreSure": tally_sure, "notes": notes}


def fetch_articles(get, log=print) -> list[dict]:
    """Downloads and parses the Forever hotfix and patch-note articles.
    get(url, headers) -> (bytes, headers), like collect.http_get."""
    hdrs = {"User-Agent": BROWSER_UA, "Accept": "text/html", "Accept-Language": "en-US"}
    paths = []
    try:
        body, _ = get(FEED_URL, hdrs)
        paths = find_articles(body.decode("utf-8", "replace"))
    except Exception as e:  # the feed is a convenience; the hotfix post is fetched anyway
        log(f"Patch notes: news feed failed ({e}).")
    if not any(p.startswith(HOTFIX_ARTICLE + "/") for p in paths):
        # The bare id redirects to a stale cached copy, so there is no safe fallback:
        # the previous run's copy of the post is kept instead (merge_articles).
        log("Patch notes: the Forever hotfix post is not on the news feed this run; keeping the last copy.")
    out = []
    for p in paths:
        try:
            body, _ = get(ARTICLE_BASE + p, hdrs)
            art = parse_article(body.decode("utf-8", "replace"))
        except Exception as e:
            log(f"Patch notes: {p} failed ({e}).")
            continue
        if art["notes"]:
            art["url"] = ARTICLE_BASE + p
            out.append(art)
        else:
            log(f"Patch notes: {p} had no notes the parser could read ({len(body)} bytes).")
    return out


def article_id(url: str) -> str:
    m = re.search(r"/article/(\d+)", url)
    return m.group(1) if m else url


def stamp_seen(prev: list[dict] | None, articles: list[dict], hour: int) -> None:
    """Gives each note new since the last run "seen": this hour (epoch hours). The engine uses it as
    the hour a hotfix took effect. Notes already known keep what they had (older ones have none)."""
    known = {}
    for a in prev or ():
        for n in a.get("notes") or ():
            known[(n["d"], n["text"])] = n.get("seen")
    for a in articles:
        for n in a.get("notes") or ():
            k = (n["d"], n["text"])
            if k not in known:
                n["seen"] = hour
            elif known[k] and not n.get("seen"):
                n["seen"] = known[k]


def merge_articles(prev: list[dict] | None, fresh: list[dict]) -> list[dict]:
    """Fresh articles replace earlier copies of the same article id; articles that
    have dropped off the news feed are kept from the previous run."""
    out = {article_id(a["url"]): a for a in (prev or [])}
    for a in fresh:
        out[article_id(a["url"])] = a
    return sorted(out.values(), key=lambda a: a.get("published") or "", reverse=True)
