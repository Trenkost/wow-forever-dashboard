"""Daily WoW: Forever population file for the pricing models.

Two parts, both free and run once a day by .github/workflows/population.yml:

1. Census (no key needed): WoWCensus's public Markdown pages
   - https://wowcensus.io/forever/index.md      class counts per faction (all characters surveyed)
   - https://wowcensus.io/forever/guilds.md     guilds found, share of characters in a guild, top 100 guilds
   - https://wowcensus.io/forever/geography.md  /who sightings in the last 30 days: play-style mix
     (end game / leveling / capital / starting) and the 50 busiest places with their average level.
     These sightings include characters with no guild, so they are kept as an outside check on the
     roster sample's lean toward higher levels.

2. Sample (Blizzard API, the same client as the price job): guild rosters, then character profiles.
   - Rosters: the top guilds from WoWCensus every day, plus guilds found in profiles ("snowball"),
     never-fetched first, then the longest since last fetch. One call returns every member's level and class.
   - Profiles: a daily slice of known characters, never-checked first, then the longest since last check.
     A profile gives level, class, last login and current guild (new guilds join the roster queue).
   - Everything we have seen is kept in a state folder (names, guilds), so the name list grows each day.

Output (in --out):
   population.json              today's file (what the models read)
   history/YYYY-MM-DD.json      one per day
   history.json                 headline numbers per day, for trends
   state/                       names and guilds kept between runs

The sample over-represents guilded and big-guild characters (about 53% of characters are in a guild),
so its share at 60 reads high. `calibration` in the output is left "none" until a correction is chosen.

Usage:
  python collector/population.py --out population-data [--no-sample] [--profiles 15000] [--rosters 2000]
"""
from __future__ import annotations

import argparse
import gzip
import html
import json
import os
import random
import re
import sys
import threading
import time
import urllib.parse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

CENSUS = "https://wowcensus.io/forever/"
CLASS_IDS = {1: "Warrior", 2: "Paladin", 3: "Hunter", 4: "Rogue", 5: "Priest", 7: "Shaman",
             8: "Mage", 9: "Warlock", 11: "Druid"}
CLASS_NAMES = {v.upper(): v for v in CLASS_IDS.values()}
DAY = 86400

# names store row: [level, class_id, race_id, last_login_day, guild_slug, checked_day, seen_day, ruleset, misses]
LV, CL, RA, LOGIN, GUILD, CHECKED, SEEN, RULESET, MISSES = range(9)


# --------------------------------------------------------------------------
# Census (WoWCensus Markdown)
# --------------------------------------------------------------------------

def _num(s: str) -> int:
    return int(re.sub(r"[^\d]", "", s) or 0)


def _section(md: str, heading: str) -> str:
    """Text of the first '## heading' section (WoWCensus repeats sections per realm; the first is all realms)."""
    i = md.find("## " + heading)
    if i < 0:
        return ""
    j = md.find("\n## ", i + 3)
    return md[i:j if j > 0 else len(md)]


def _pairs(text: str) -> list[tuple[str, int]]:
    """UPPERCASE NAME line followed by a number line, as WoWCensus lays out its bar lists."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    out = []
    for a, b in zip(lines, lines[1:]):
        if re.fullmatch(r"[A-Z][A-Z' \-]+", a) and re.fullmatch(r"[\d,]+%?", b):
            out.append((a, _num(b)))
    return out


def parse_census_index(md: str) -> dict:
    classes, factions = {}, {}
    for fac in ("Alliance", "Horde"):
        sec = _section(md, f"Class distribution — {fac}")
        m = re.search(r"([\d,]+) characters shown", sec)
        factions[fac] = _num(m.group(1)) if m else 0
        for name, n in _pairs(sec):
            if name in CLASS_NAMES:
                c = CLASS_NAMES[name]
                classes[c] = classes.get(c, 0) + n
    tot = sum(classes.values())
    gen = re.search(r"Page generated: ([\d\- :Z]+)", md)
    return {"characters": tot, "by_faction": factions,
            "class_counts": dict(sorted(classes.items(), key=lambda kv: -kv[1])),
            "class_share": {c: round(n / tot, 4) for c, n in sorted(classes.items(), key=lambda kv: -kv[1])} if tot else {},
            "generated": gen.group(1).strip() if gen else None}


def parse_census_guilds(md: str) -> dict:
    def grab(label):
        m = re.search(label + r":\s*([\d,]+)", md)
        return _num(m.group(1)) if m else None
    out = {"guilds_found": grab("Guilds found"), "guilded_characters": grab("Guilded characters"),
           "surveyed": grab("Surveyed"), "top": []}
    if out["guilded_characters"] and out["surveyed"]:
        out["guilded_share"] = round(out["guilded_characters"] / out["surveyed"], 4)
    for m in re.finditer(r"^\|\s*(\d+)\s*\|\s*<(.+?)>\s*\|\s*(\w+):([\w\- ]+?)\s*·\s*(\w+)\s*\|\s*([\d,]+)\s*\|", md, re.M):
        out["top"].append({"rank": int(m.group(1)), "name": html.unescape(m.group(2)), "region": m.group(3).lower(),
                           "realm": m.group(4), "faction": m.group(5), "characters": _num(m.group(6))})
    return out


def parse_census_geography(md: str) -> dict:
    m = re.search(r"Characters:\s*([\d,]+)", md)
    out = {"characters_30d": _num(m.group(1)) if m else None, "play_style": {}, "places": []}
    for name, pct in _pairs(_section(md, "Play-style mix")):
        out["play_style"][name.lower().replace(" ", "_")] = pct / 100
    for row in re.finditer(r"^\|\s*([^|]+?)\s*\|\s*([\d,]+)\s*\|\s*[\d.]+%\s*\|\s*([\w ]+?)\s*·\s*avg\s*(\d+)\s*\|",
                           _section(md, "Location detail"), re.M):
        out["places"].append([row.group(1), _num(row.group(2)), row.group(3), int(row.group(4))])
    n = sum(p[1] for p in out["places"])
    if n:  # character-weighted average level of the busiest places (a rough, guild-free level check)
        out["places_avg_level"] = round(sum(p[1] * p[3] for p in out["places"]) / n, 2)
        out["places_share_avg_60"] = round(sum(p[1] for p in out["places"] if p[3] >= 57) / n, 4)
    return out


API_REGION = {"US": "us", "AU": "us", "EU": "eu", "KR": "kr", "TW": "tw"}


def parse_census_guild_page(page: str) -> list[dict]:
    """Every guild WoWCensus lists on its guilds page (top 25 per faction on each realm, ~650), from the
    data the page embeds for its realm picker: RAW = "name|realm key|faction|characters|page id|rank"."""
    raw = re.search(r'const RAW = "(.*?)";', page, re.S)
    names = re.search(r"REALM_NAME\s*=\s*(\{.*?\})", page, re.S)
    if not (raw and names):
        return []
    realms = json.loads(names.group(1))
    out = []
    for line in json.loads('"' + raw.group(1) + '"').split("\n"):
        f = line.split("|")
        if len(f) < 6 or f[1] not in realms:
            continue
        reg, _, realm = realms[f[1]].partition(" ")
        out.append({"rank": int(f[5]), "name": html.unescape(f[0]), "region": API_REGION.get(reg, reg.lower()),
                    "realm": f"{reg} {realm}", "faction": {"A": "Alliance", "H": "Horde"}.get(f[2], f[2]),
                    "characters": _num(f[3])})
    return out


def fetch_census() -> dict:
    import collect as c
    out, errors = {"source": CENSUS}, []
    for key, page, parse in (("classes", "index.md", parse_census_index), ("guilds", "guilds.md", parse_census_guilds),
                             ("geography", "geography.md", parse_census_geography)):
        try:
            body, _ = c.http_get(CENSUS + page, timeout=60)
            out[key] = parse(body.decode("utf-8", "replace"))
        except Exception as e:  # one page failing shouldn't lose the others
            errors.append(f"{page}: {e}")
    try:  # wider guild list for the roster sample (falls back to guilds.md's top 100)
        body, _ = c.http_get(CENSUS + "guilds", timeout=60)
        lst = parse_census_guild_page(body.decode("utf-8", "replace"))
        if lst and out.get("guilds"):
            out["guilds"]["list"] = lst
    except Exception as e:
        errors.append(f"guilds: {e}")
    if errors:
        out["errors"] = errors
    return out


# --------------------------------------------------------------------------
# Sample (Blizzard profile API)
# --------------------------------------------------------------------------

def guild_slug(name: str) -> str:
    return re.sub(r"\s+", "-", name.strip().lower().replace("'", ""))


class Api:
    """Blizzard client shared by worker threads, held under `rate` calls a second (limit: 36,000 an hour)."""

    def __init__(self, cid: str, secret: str, rate: float):
        import collect as c
        self.c = c
        self.clients = {}
        self.cid, self.secret = cid, secret
        self.gap, self.next, self.lock = 1.0 / rate, time.monotonic(), threading.Lock()
        self.calls = Counter()

    def client(self, region: str):
        with self.lock:
            if region not in self.clients:
                self.clients[region] = self.c.Blizzard(self.cid, self.secret, region)
            return self.clients[region]

    def get(self, region: str, path: str):
        """JSON, or None on 404 (unknown name, or a character under level 10)."""
        b = self.client(region)
        with self.lock:
            wait = self.next - time.monotonic()
            self.next = max(self.next, time.monotonic()) + self.gap
        if wait > 0:
            time.sleep(wait)
        try:
            data, _ = b.get(path, "profile-forever")
            self.calls[path.split("/")[3] if path.startswith("/data") else "character"] += 1
            return data
        except self.c.HTTPError as e:
            self.calls[f"http{e.status}"] += 1
            if e.status in (403, 404):
                return None
            raise


def load_state(d: Path) -> dict:
    st = {"names": {}, "guilds": {}}
    for f in sorted(d.glob("names-*.json.gz")):
        st["names"][f.name[6:-8]] = json.loads(gzip.decompress(f.read_bytes()))
    if (d / "guilds.json").exists():
        st["guilds"] = json.loads((d / "guilds.json").read_text())
    return st


def save_state(st: dict, d: Path):
    d.mkdir(parents=True, exist_ok=True)
    for region, names in st["names"].items():
        (d / f"names-{region}.json.gz").write_bytes(gzip.compress(json.dumps(names, separators=(",", ":")).encode(), 6))
    (d / "guilds.json").write_text(json.dumps(st["guilds"], separators=(",", ":"), ensure_ascii=False))


def char_slug(c: dict) -> str | None:
    if c.get("slug"):
        return c["slug"]
    if c.get("name") and c.get("surname"):
        return f"{c['name']}-{c['surname']}".lower().replace(" ", "-")
    return None


def apply_roster(names: dict, roster: dict, gslug: str, ruleset, today: int) -> int:
    n = 0
    for m in roster.get("members") or []:
        c = m.get("character") or {}
        slug = char_slug(c)
        if not slug or not c.get("level"):
            continue
        row = names.get(slug) or [0, 0, 0, 0, "", 0, 0, None, 0]
        row[LV] = c["level"]
        row[CL] = (c.get("playable_class") or {}).get("id", row[CL])
        row[RA] = (c.get("playable_race") or {}).get("id", row[RA])
        row[GUILD], row[SEEN] = gslug, today
        if ruleset is not None and row[RULESET] is None:
            row[RULESET] = ruleset
        names[slug] = row
        n += 1
    return n


def apply_profile(row: list, p: dict | None, today: int) -> str | None:
    """Update a names row from a profile. Returns the character's guild slug (to queue its roster)."""
    row[CHECKED] = today
    if p is None:
        row[MISSES] += 1
        return None
    row[MISSES] = 0
    row[LV] = p.get("level") or row[LV]
    row[CL] = (p.get("character_class") or {}).get("id", row[CL])
    row[RA] = (p.get("race") or {}).get("id", row[RA])
    if p.get("last_login_timestamp"):
        row[LOGIN] = int(p["last_login_timestamp"] // 1000 // DAY)
    row[RULESET] = (p.get("ruleset") or {}).get("name", row[RULESET])
    g = (p.get("guild") or {}).get("slug") or ""
    row[GUILD] = g
    return g or None


def roster_queue(guilds: dict, seed: list[tuple[str, str]], budget: int, today: int, refresh_days: int = 7):
    """Seed guilds every day, then never-fetched snowball guilds, then the stalest (fetched refresh_days+ ago)."""
    q = list(dict.fromkeys(seed))
    qs = set(q)
    rest = [(r, s) for r, gs in guilds.items() for s, g in gs.items() if (r, s) not in qs
            and today - (g.get("fetched") or 0) >= refresh_days]
    rest.sort(key=lambda rs: (guilds[rs[0]][rs[1]].get("fetched") or 0, -(guilds[rs[0]][rs[1]].get("size") or 0)))
    return (q + rest)[:max(budget, len(q))]


def profile_queue(names: dict, budget: int, today: int, rng: random.Random):
    """Never-checked characters first (random order), then the longest since last check. Drops 3x-missing names."""
    fresh, old = [], []
    for region, ns in names.items():
        for slug, row in ns.items():
            if row[MISSES] >= 3 or row[CHECKED] == today:
                continue
            (old if row[CHECKED] else fresh).append((row[CHECKED], region, slug))
    rng.shuffle(fresh)
    old.sort()
    return [(r, s) for _, r, s in (fresh + old)[:budget]]


def run_sample(st: dict, seed: list[dict], api: Api, rosters: int, profiles: int, workers: int, today: int,
               regions: set[str], log=print):
    names, guilds = st["names"], st["guilds"]
    for r in regions:
        names.setdefault(r, {})
        guilds.setdefault(r, {})
    seed_keys = []
    for g in seed:
        if g["region"] in regions:
            s = guild_slug(g["name"])
            guilds[g["region"]].setdefault(s, {"name": g["name"]})["seed"] = today
            seed_keys.append((g["region"], s))

    # rosters
    q = roster_queue(guilds, seed_keys, rosters, today)

    def roster(rs):
        r, s = rs
        g = guilds[r][s]
        info = api.get(r, f"/data/wow/guild/{urllib.parse.quote(s)}") if "ruleset" not in g else None
        ros = api.get(r, f"/data/wow/guild/{urllib.parse.quote(s)}/roster")
        return rs, info, ros

    lock = threading.Lock()
    got = missing = members = 0
    with ThreadPoolExecutor(workers) as ex:
        for (r, s), info, ros in ex.map(roster, q):
            g = guilds[r][s]
            g["fetched"] = today
            if info:
                g["ruleset"] = (info.get("ruleset") or {}).get("name")
                g["faction"] = (info.get("faction") or {}).get("type")
                g["name"] = info.get("name", g.get("name"))
            if ros is None:
                g["missing"] = g.get("missing", 0) + 1
                missing += 1
                continue
            got += 1
            with lock:
                n = apply_roster(names[r], ros, s, g.get("ruleset"), today)
            g["size"] = n
            members += n
    log(f"rosters: {got} fetched, {missing} not found, {members:,} members")

    # profiles
    rng = random.Random(today)
    pq = profile_queue(names, profiles, today, rng)
    new_guilds = checked = 0

    def prof(rs):
        r, s = rs
        return rs, api.get(r, f"/profile/wow/character/{urllib.parse.quote(s)}")

    with ThreadPoolExecutor(workers) as ex:
        for (r, s), p in ex.map(prof, pq):
            g = apply_profile(names[r][s], p, today)
            checked += p is not None
            if g and g not in guilds[r]:
                guilds[r][g] = {"name": (p.get("guild") or {}).get("name"), "found": today}
                new_guilds += 1
    log(f"profiles: {len(pq):,} asked, {checked:,} found, {new_guilds:,} new guilds queued")
    return {"rosters_fetched": got, "rosters_missing": missing, "roster_members": members,
            "profiles_asked": len(pq), "profiles_found": checked, "new_guilds": new_guilds}


# --------------------------------------------------------------------------
# Daily summary
# --------------------------------------------------------------------------

def _stats(rows: list[list]) -> dict:
    hist = [0] * 60
    cls = Counter()
    for r in rows:
        if 1 <= r[LV] <= 60:
            hist[r[LV] - 1] += 1
        if r[CL] in CLASS_IDS:
            cls[CLASS_IDS[r[CL]]] += 1
    n = sum(hist)
    if not n:
        return {"n": 0}
    acc, med = 0, None
    for i, h in enumerate(hist):
        acc += h
        if med is None and acc >= n / 2:
            med = i + 1
    return {"n": n, "share_60": round(hist[59] / n, 4), "share_50_59": round(sum(hist[49:59]) / n, 4),
            "median_level": med, "mean_level": round(sum((i + 1) * h for i, h in enumerate(hist)) / n, 2),
            "levels": hist, "class_share": {c: round(k / sum(cls.values()), 4) for c, k in cls.most_common()}}


def summarize(st: dict, today: int, regions: set[str]) -> dict:
    groups: dict[str, list] = {}
    for region, ns in st["names"].items():
        if region not in regions:
            continue
        for row in ns.values():
            if row[MISSES] >= 3 or not row[LV]:
                continue
            for key in ("all", region, f"{region}/{row[RULESET] or 'unknown'}"):
                groups.setdefault(key, []).append(row)
    out = {}
    for key, rows in sorted(groups.items()):
        known = [r for r in rows if r[CHECKED]]
        active = [r for r in known if r[LOGIN] and today - r[LOGIN] <= 7]
        out[key] = {"known": _stats(rows), "active_7d": _stats(active),
                    "checked": len(known), "active_7d_of_checked": round(len(active) / len(known), 4) if known else None,
                    "guilded_of_checked": round(sum(1 for r in known if r[GUILD]) / len(known), 4) if known else None}
    return out


def build(census: dict | None, sample: dict | None, run: dict | None, now: datetime, calibration: dict | None = None) -> dict:
    head = {}
    if census and census.get("classes"):
        head["class_share"] = census["classes"]["class_share"]
        head["class_share_source"] = "wowcensus (all characters surveyed)"
    if census and census.get("guilds", {}).get("guilded_share"):
        head["guilded_share"] = census["guilds"]["guilded_share"]
    pick = None
    if sample:
        for key in ("us/Normal", "us", "all"):
            if sample.get(key, {}).get("active_7d", {}).get("n", 0) >= 500:
                pick = key
                break
    if pick:
        a, k = sample[pick]["active_7d"], sample[pick]["known"]
        head.update({"sample_group": pick, "share_60_active_7d_raw": a["share_60"], "share_60_known_raw": k["share_60"],
                     "median_level_active_7d_raw": a["median_level"], "levels_active_7d_raw": a["levels"]})
        cor = sample[pick].get("corrected") or {}
        if cor.get("active_7d"):
            head.update({"share_60_active_7d": cor["active_7d"]["share_60"], "median_level_active_7d": cor["active_7d"]["median_level"],
                         "levels_10_60_active_7d": cor["active_7d"]["levels_10_60"]})
        if cor.get("known"):
            head.update({"share_60_known": cor["known"]["share_60"], "median_level_known": cor["known"]["median_level"]})
    if census and census.get("geography", {}).get("play_style"):
        head["census_end_game_share_30d"] = census["geography"]["play_style"].get("end_game")
    return {"date": now.strftime("%Y-%m-%d"), "generated": now.strftime("%Y-%m-%dT%H:%MZ"),
            "headline": head,
            "calibration": calibration or {"method": "none",
                                           "note": "Raw sample: guild rosters lean to higher levels. Use trends, or correct before use."},
            "census": census, "sample": sample, "run": run}


# --------------------------------------------------------------------------
# Calibration: per-level weights fitted to aotc.gg reference numbers
# --------------------------------------------------------------------------
# A guild-roster sample over-counts high levels. aotc.gg polls ~9.6M characters, so its share at 60 and median level
# (pasted in the admin window about once a month, or listed in population_refs.json) are the reference. For each
# reference we fit weights w(L) = exp(-b * (L - 10) / 50) for levels 10-59 and c for level 60, on the sample as it was
# that day, so the weighted sample has aotc's median and share at 60. Those weights then correct every later day
# until a newer reference arrives. Levels under 10 are left out, as on aotc (Blizzard doesn't show them).

REF_FILE = Path(__file__).resolve().parent / "population_refs.json"
STALE_DAYS = 35
DRIFT = 0.25


def _cont_median(p: list[float]) -> float:
    """Median level of a distribution over levels 10..60 (p[0] = level 10), interpolated within the level."""
    tot, acc = sum(p), 0.0
    for i, x in enumerate(p):
        if x and acc + x >= tot / 2:
            return 10 + i - 0.5 + (tot / 2 - acc) / x
        acc += x
    return 60.0


def weights(b: float, c: float) -> list[float]:
    return [__import__("math").exp(-b * i / 50) for i in range(50)] + [c]


def apply_weights(levels: list[int], w: list[float]) -> list[float]:
    h = [x * y for x, y in zip(levels[9:60], w)]
    t = sum(h)
    return [x / t for x in h] if t else h


def fit_weights(levels: list[int], share_60: float, median: float) -> dict | None:
    """b and c so the weighted 10-60 histogram has this median and share at 60 (None if it can't be matched)."""
    import math
    h = levels[9:60]
    if not h[50] or sum(h[:50]) == 0:
        return None

    def c_for(b):
        s = sum(x * math.exp(-b * i / 50) for i, x in enumerate(h[:50]))
        return share_60 * s / ((1 - share_60) * h[50])

    def med(b):
        return _cont_median(apply_weights(levels, weights(b, c_for(b))))

    lo, hi = -20.0, 20.0  # median falls as b rises
    if not (med(hi) <= median <= med(lo)):
        return None
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if med(mid) > median else (lo, mid)
    b = (lo + hi) / 2
    return {"b": round(b, 4), "c": round(c_for(b), 4)}


def _dist_stats(p: list[float]) -> dict:
    acc, med = 0.0, None
    for i, x in enumerate(p):
        acc += x
        if med is None and acc >= 0.5:
            med = 10 + i
    return {"share_60": round(p[50], 4), "share_50_59": round(sum(p[40:50]), 4), "median_level": med,
            "mean_level": round(sum((10 + i) * x for i, x in enumerate(p)), 2), "levels_10_60": [round(x, 5) for x in p]}


def load_refs(api: str | None = None) -> list[dict]:
    """Reference numbers from population_refs.json and the sync server's admin form (the server's win on the same date)."""
    refs = {}
    try:
        for r in json.loads(REF_FILE.read_text()):
            refs[r["date"]] = r
    except (OSError, ValueError, KeyError):
        pass
    if api:
        import collect as c
        try:
            body, _ = c.http_get(api.rstrip("/") + "/v1/population-refs", timeout=30, retries=2)
            for r in json.loads(body).get("refs") or []:
                refs[r["date"]] = r
        except Exception as e:
            print(f"population refs from the sync server: {e}")
    return [refs[d] for d in sorted(refs)]


def sync_api(pages_url: str | None) -> str | None:
    """The sync server's address, from the live site's sync.json (same as the admin window uses)."""
    if not pages_url:
        return None
    import collect as c
    try:
        body, _ = c.http_get(pages_url.rstrip("/") + "/sync.json", timeout=30, retries=1)
        return json.loads(body).get("api")
    except Exception:
        return None


def reference_day(hist_dir: Path, refs: list[dict], today: str):
    """The saved day to fit the latest reference on: the reference date, else the nearest later day within a week.
    Returns (sample groups with '_date', census) or (None, None) to fit on today's sample."""
    refs = [r for r in refs if r.get("date", "") <= today]
    if not refs:
        return None, None
    d0 = datetime.fromisoformat(refs[-1]["date"])
    for k in range(8):
        day = (d0 + __import__("datetime").timedelta(days=k)).strftime("%Y-%m-%d")
        f = hist_dir / f"{day}.json"
        if day < today and f.exists():
            try:
                h = json.loads(f.read_text())
            except ValueError:
                continue
            if h.get("sample"):
                return {**h["sample"], "_date": day}, h.get("census")
    return None, None


def calibrate(sample: dict, refs: list[dict], fit_day: dict | None, census: dict | None, ref_census: dict | None,
              today: str) -> dict:
    """Weights from the latest reference (fitted on fit_day's sample, the reference date's or the nearest later day),
    applied to today's sample. Adds `corrected` to each group and returns the calibration block."""
    refs = [r for r in refs if r.get("date", "") <= today]
    if not refs:
        return {"method": "none", "note": "No aotc.gg reference yet: add one in the admin window."}
    ref = refs[-1]
    scope = ref.get("scope", "all")
    src = (fit_day or {}).get(scope) or sample.get(scope)
    fitted = {}
    for kind in ("all", "active_7d"):
        r = ref.get(kind)
        key = "known" if kind == "all" else "active_7d"
        if r and src and src.get(key, {}).get("levels"):
            w = fit_weights(src[key]["levels"], r["share_60"], r["median"])
            if w:
                fitted[key] = w
    if not fitted:
        return {"method": "none", "ref": ref, "note": "The reference couldn't be matched by the sample (too few characters?)."}
    for g in sample.values():
        g["corrected"] = {}
        for key, w in fitted.items():
            if g.get(key, {}).get("levels") and sum(g[key]["levels"][9:]) > 0:
                g["corrected"][key] = _dist_stats(apply_weights(g[key]["levels"], weights(w["b"], w["c"])))
    age = (datetime.fromisoformat(today) - datetime.fromisoformat(ref["date"])).days
    reasons = []
    if age > STALE_DAYS:
        reasons.append(f"The aotc.gg reference is {age} days old (over {STALE_DAYS}).")
    # Drift: corrected share at 60 (active) against WoWCensus's end-game share of sightings, today vs. the reference day.
    drift = None
    eg_now = ((census or {}).get("geography") or {}).get("play_style", {}).get("end_game")
    eg_ref = ((ref_census or {}).get("geography") or {}).get("play_style", {}).get("end_game")
    act = ((sample.get(scope) or {}).get("corrected") or {}).get("active_7d")  # same group the weights were fitted on
    if eg_now and eg_ref and act and ref.get("active_7d"):
        drift = round((act["share_60"] / ref["active_7d"]["share_60"]) / (eg_now / eg_ref) - 1, 4)
        if abs(drift) > DRIFT:
            reasons.append(f"Corrected share at 60 moved {drift:+.0%} against WoWCensus's end-game sightings since the reference.")
    return {"method": "ratio", "ref": ref, "weights": fitted, "fitted_on": (fit_day or {}).get("_date") or today,
            "age_days": age, "drift_vs_census": drift, "stale": bool(reasons), "reasons": reasons,
            "note": "Per-level weights fitted to the reference, applied to each day's sample. See `corrected` in each group."}


def history_row(pop: dict) -> dict:
    h = pop["headline"]
    cal = pop.get("calibration") or {}
    return {k: h.get(k) for k in ("sample_group", "share_60_active_7d", "median_level_active_7d", "share_60_known",
                                  "median_level_known", "share_60_active_7d_raw", "share_60_known_raw",
                                  "median_level_active_7d_raw", "census_end_game_share_30d", "guilded_share")} | {
        "calibration_ref": (cal.get("ref") or {}).get("date"), "calibration_stale": cal.get("stale"), "date": pop["date"], "names": sum(v["known"].get("n", 0) for k, v in (pop.get("sample") or {}).items() if k == "all")}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="population-data")
    ap.add_argument("--no-sample", action="store_true", help="census only (no Blizzard key needed)")
    ap.add_argument("--regions", default=os.environ.get("POP_REGIONS", "us,eu"))
    ap.add_argument("--rosters", type=int, default=2000, help="roster fetches a day (seed guilds always included)")
    ap.add_argument("--profiles", type=int, default=15000, help="profile checks a day")
    ap.add_argument("--rate", type=float, default=8.0, help="Blizzard calls a second (limit 10)")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--pages-url", default=os.environ.get("PAGES_URL", "https://trenkost.github.io/wow-forever-dashboard"),
                    help="live site, to find the sync server holding the admin window's aotc references")
    ap.add_argument("--refs-api", default=None, help="sync server address (default: from the live site's sync.json)")
    ap.add_argument("--seed-guilds", type=int, default=1000, help="WoWCensus-listed guilds whose rosters are read daily")
    a = ap.parse_args(argv)

    out = Path(a.out)
    now = datetime.now(timezone.utc)
    today = int(now.timestamp() // DAY)
    regions = {r.strip() for r in a.regions.split(",") if r.strip()}

    census = fetch_census()
    print("census:", {k: ("ok" if k in census else "missing") for k in ("classes", "guilds", "geography")},
          census.get("errors", ""))

    sample = run = None
    if not a.no_sample:
        cid, sec = os.environ.get("BLIZZARD_CLIENT_ID"), os.environ.get("BLIZZARD_CLIENT_SECRET")
        if not (cid and sec):
            sys.exit("BLIZZARD_CLIENT_ID / BLIZZARD_CLIENT_SECRET not set (use --no-sample for census only)")
        st = load_state(out / "state")
        g = census.get("guilds") or {}
        seed = sorted(g.get("list") or g.get("top") or [], key=lambda x: x["rank"])[:a.seed_guilds]
        api = Api(cid, sec, a.rate)
        t0 = time.time()
        run = run_sample(st, seed, api, a.rosters, a.profiles, a.workers, today, regions)
        run.update({"calls": dict(api.calls), "minutes": round((time.time() - t0) / 60, 1),
                    "names_kept": {r: len(v) for r, v in st["names"].items()},
                    "guilds_kept": {r: len(v) for r, v in st["guilds"].items()}})
        print("run:", json.dumps(run))
        save_state(st, out / "state")
        sample = summarize(st, today, regions)

    if census.get("guilds", {}).get("list"):  # keep the file small: the list is only for seeding
        census["guilds"]["listed"] = len(census["guilds"].pop("list"))
    cal = None
    if sample:
        refs = load_refs(a.refs_api or sync_api(a.pages_url))
        fit_day, ref_census = reference_day(out / "history", refs, now.strftime("%Y-%m-%d"))
        if fit_day is None:  # fitting on today's sample: today's census is the reference day's
            ref_census = census
        cal = calibrate(sample, refs, fit_day, census, ref_census, now.strftime("%Y-%m-%d"))
        print("calibration:", json.dumps({k: v for k, v in cal.items() if k != "note"}))
    pop = build(census, sample, run, now, cal)
    (out / "history").mkdir(parents=True, exist_ok=True)
    text = json.dumps(pop, separators=(",", ":"), ensure_ascii=False)
    (out / "population.json").write_text(text)
    (out / "history" / f"{pop['date']}.json").write_text(text)
    hist_f = out / "history.json"
    hist = json.loads(hist_f.read_text()) if hist_f.exists() else []
    hist = [h for h in hist if h.get("date") != pop["date"]] + [history_row(pop)]
    hist_f.write_text(json.dumps(hist, indent=0))
    print("headline:", json.dumps({k: v for k, v in pop["headline"].items() if k != "levels_active_7d_raw"}))


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    main()
