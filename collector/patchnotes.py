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


def match_items(text: str, idx: dict[str, list[int]], rx=None) -> list[tuple[str, str]]:
    """[(name, role)] named in the text. role: "item" when named outright,
    "recipe" for the recipe that teaches a named enchant or craft, "material"
    for a reagent a recipe change asks more (or less) of."""
    rx = rx or _name_regex(idx)
    found: dict[str, str] = {}
    if rx:
        for m in rx.finditer(text):
            found.setdefault(m.group(1), "item")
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


def guess(text: str, name: str, role: str) -> tuple[int, str, str]:
    """(direction, reason, confidence) for one item named in a note."""
    t = text.lower()
    n = name.lower()
    if role == "material":
        m = BOLTS_RE.search(text)
        if m:
            more = int(m.group(1)) > int(m.group(3))
            return (UP, "Recipes now need more of it: more demand", "medium") if more else \
                   (DOWN, "Recipes now need less of it: less demand", "medium")
        m = RATHER_RE.search(text)
        if m:
            if n in m.group(1).lower():
                return UP, "Now a required reagent: new demand", "medium"
            return DOWN, "No longer a required reagent: demand drops", "medium"
        if FEWER_RE.search(text):
            return DOWN, "Recipes now need less of it: less demand", "medium"
    if re.search(r"soulbound|bind[- ]on[- ]pickup|no longer (be )?trad", t):
        return NONE, "Becomes untradeable: new copies leave the auction house", "medium"
    if re.search(r"now tradeable|can now be traded|bind[- ]on[- ]equip \(was (soulbound|bind[- ]on[- ]pickup)", t):
        return DOWN, "Becomes tradeable: more supply on the auction house", "medium"
    if re.search(r"(sell|vendor) (value|price)[^.]*(reduced|lowered|decreased)|sell to vendors for \d+ copper each \(was", t):
        return NONE, "Vendor price change: matters only near the vendor floor", "low"
    if re.search(r"(can again be purchased|now (sold|available) (by|from|at)|can now be purchased|drop rate[^.]*increased|"
                 r"now drops|more common)", t):
        return DOWN, "Easier to get: more supply", "medium"
    if re.search(r"drop rate[^.]*(reduced|decreased|lowered)|no longer (sold|drops|available)|removed from", t):
        return UP, "Harder to get: less supply", "medium"
    if re.search(r"fixed (an issue|a bug)[^.]*prevented[^.]*(learn|vendor|purchas|sold)", t):
        return DOWN, "Its recipe can be learned or bought again: more supply", "medium"
    if re.search(r"(require|rather than|only requires)[^.]*to craft", t) and role == "item":
        return NONE, "Reagents changed: crafting cost shifts", "low"
    if re.search(r"now requires? \d+[^.]*\(was \d+", t) and role in ("item", "recipe"):
        return UP, "Costs more to craft: higher price floor", "low"
    if re.search(r"(increased|now grants? (their|its) (stated|full)|no longer class restricted|no longer has a level requirement|"
                 r"now available to|can now be used|now correctly|now work(s)? (correctly|as intended)|no longer requires)", t):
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

def build(articles: list[dict], items: dict, history: dict, shards: int, house_ids: list[int], today: int,
          now: int) -> dict:
    """articles: [{"url", "title", "published", "notes"}] -> patchnotes.json."""
    idx = name_index(items)
    rx = _name_regex(idx)
    notes, seen = [], set()
    for art in articles:
        for n in art["notes"]:
            key = (n["d"], n["text"])
            if key in seen:  # the same line in a hotfix post and a patch-notes post
                continue
            seen.add(key)
            hits = []
            for name, role in match_items(n["text"], idx, rx):
                direction, why, conf = guess(n["text"], name, role)
                day = day_of(n["d"])
                for iid in idx[name]:
                    entries = history.get(iid % shards, {}).get(str(iid)) or history.get(iid % shards, {}).get(iid)
                    if not entries:
                        continue  # never priced here: not worth listing
                    move = price_move(entries, house_ids, day, today)
                    hits.append({"id": iid, "name": name, "role": role, "dir": direction, "why": why, "conf": conf,
                                 "move": move, "score": score(direction, move)})
            notes.append({"d": n["d"], "cat": n["cat"], "sub": n["sub"], "text": n["text"],
                          "src": art["url"], "items": hits})
    notes.sort(key=lambda n: n["d"], reverse=True)
    tally = {"hit": 0, "miss": 0, "flat": 0}
    for n in notes:
        for h in n["items"]:
            if h["score"]:
                tally[h["score"]] += 1
    return {"updatedAt": now, "window": WINDOW, "minMove": MIN_MOVE,
            "sources": [{"url": a["url"], "title": a["title"], "published": a.get("published")} for a in articles],
            "score": tally, "notes": notes}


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


def merge_articles(prev: list[dict] | None, fresh: list[dict]) -> list[dict]:
    """Fresh articles replace earlier copies of the same article id; articles that
    have dropped off the news feed are kept from the previous run."""
    out = {article_id(a["url"]): a for a in (prev or [])}
    for a in fresh:
        out[article_id(a["url"])] = a
    return sorted(out.values(), key=lambda a: a.get("published") or "", reverse=True)
