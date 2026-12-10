# WoW Forever auction prices

A free, self-updating price dashboard for **World of Warcraft: Forever** (US, Normal ruleset). Every hour a GitHub Actions job pulls the Horde, Alliance and Blackwater (neutral) auction houses from Blizzard's Game Data API, turns the raw listings into per-item prices, and publishes a static dashboard on GitHub Pages.

**Dashboard:** https://trenkost.github.io/wow-forever-dashboard/

Costs nothing: the repo is public, so Actions minutes and Pages hosting are free.

## What it shows

- **Prices:** every item listed in the three houses with market value (average of the cheapest 15% of units), lowest buyout or median, and quantity. Search by name or item ID, sort by any column.
- **Item detail:** click an item for current stats per house and a market-value chart (1 day, 7 days, 14 days, or all history), with a table view.
- **Faction gaps:** items you can buy cheap in one house and sell higher in another after the house's cut (5% faction, 15% Blackwater). "Horde only" limits it to houses a Horde character can use.
- **Watchlist:** star items to pin them. Saved in your browser.
- **Invest:** research-backed calls (Accumulate, Hold, Take profit, Avoid, Watch) for about 30 items whose prices rose over time in Classic, early retail and Forever's first weeks, plus items that have risen steadily in Forever on their own. The research lives in `collector/invest_notes.json` (edit it to add items or content dates); the signals are computed from this site's own history in `collector/invest.py`. Not financial advice.

## One-time setup

1. **Blizzard API client.** Sign in at https://develop.battle.net/access/clients, choose *Create client*, give it any name, and use `http://localhost` as the redirect URL. Copy the client ID and secret.
2. **Repo secrets.** In this repo: *Settings → Secrets and variables → Actions → New repository secret*. Add `BLIZZARD_CLIENT_ID` and `BLIZZARD_CLIENT_SECRET`. Never commit them or paste them anywhere else.
3. **Pages.** *Settings → Pages → Build and deployment → Source: GitHub Actions* (skip if it's already set).
4. **First run.** *Actions → Update prices and deploy → Run workflow*. After that it runs by itself every hour.

History starts building from the first run. Hourly points are kept for 14 days, then rolled up into daily points kept for a year.

## Seeding past price history (one-off)

The dashboard's own history starts from its first run. To fill in the time before that, go to *Actions → Update prices and deploy → Run workflow*, tick **backfill**, and run it once. It pulls [Umbral Market](https://umbralmarket.com/forever)'s daily history for each house (up to 90 days, so back to Forever's launch) and adds it as daily points, only for days before the dashboard's own data. Running it again does no harm.

## How it works

```
GitHub Actions (hourly) ──▶ collector/collect.py ──▶ site/data/*.json ──▶ GitHub Pages
        ▲                                                                     │
        └──────────── reads the previous history back from the live site ◀────┘
```

- `collector/collect.py` (Python standard library only) gets an OAuth token with the client credentials, downloads each house plus its commodities, and computes per item: lowest buyout, market value, median, units and listings. It merges the new hour into the history it downloads from the live site, so nothing is committed to git and the repo stays small. If that download fails, the run stops instead of wiping history.
- Item names and icons come from Blizzard's `static-forever` item data first, up to 3,000 new items per run. Blizzard is missing many Forever items, so any item still unnamed is filled from [Umbral Market](https://umbralmarket.com/forever)'s free per-house item lists (one request per house per run, no key). Their terms ask for a visible "Data by Umbral Market" link, which is in the site footer. Pass `--no-fallback` to skip it.
- `site/` is a plain HTML/JS dashboard that reads the JSON files.

### Blizzard endpoints used (undocumented, community-mapped)

| What | Request |
|---|---|
| Token | `POST https://oauth.battle.net/token` (`grant_type=client_credentials`) |
| House | `GET /data/wow/ruleset/2/auctions/{house}?namespace=dynamic-forever-us` |
| Commodities | `GET /data/wow/ruleset/2/auctions/{house}/commodities?namespace=dynamic-forever-us` |
| Item | `GET /data/wow/item/{id}?namespace=static-forever-us` |

Houses for the Normal ruleset: **114 Horde, 111 Alliance, 117 Blackwater**. Change `RULESET` and `HOUSES` in `.github/workflows/update.yml` to track other rulesets (PvP: 113/110/116, RP: 120/119/121, RP-PvP: 124/123/125).

## Caveats

- Forever's auction endpoints aren't officially documented and have changed before. If a run fails, check the Actions log.
- The house-to-faction mapping comes from the developer community. Worth a one-time check: compare Linen Cloth here with the Orgrimmar auction house in game.
- GitHub pauses scheduled workflows in repos with no activity for 60 days. The job tries to keep itself enabled; if updates stop, open *Actions* and click *Enable workflow*.

## Development

```
python3 -m unittest discover -s tests
python3 collector/collect.py --site site   # needs the two env vars; writes site/data/
python3 -m http.server -d site 8000
```
