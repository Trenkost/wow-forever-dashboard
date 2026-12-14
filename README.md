# WoW Forever auction prices

A free, self-updating price dashboard for **World of Warcraft: Forever** (US, Normal ruleset). Every hour a GitHub Actions job pulls the Horde, Alliance and Blackwater (neutral) auction houses from Blizzard's Game Data API, turns the raw listings into per-item prices, and publishes a static dashboard on GitHub Pages.

**Dashboard:** https://trenkost.github.io/wow-forever-dashboard/

Costs nothing: the repo is public, so Actions minutes and Pages hosting are free.

## What it shows

- **Market value** blends recent sales with current listings. The listing part is the average price of the cheapest 15% of units listed now. The sales part is the average price paid per unit: for items with 20+ sales in 7 days each day's sales are also weighted by recency (half as much after 24 hours), and slower items average every kept day (8) alike. Weight on sales = units sold ÷ (units sold + k), k = 20, so items with fewer than 3 sales in the last 7 days use listings only and 180 sold in a week makes it 90% sales. For items with 20+ sales, k shrinks with low sell-through (k = 20 × sell-through ÷ 50%, at least 5), because listings that mostly expire aren't what the item trades at. It is capped at the listing part: buyers take the cheapest first, so once a price falls, last week's higher sales no longer hold it up. Before Dec 10 2026 it was listings only; the cap is from Dec 12 2026, recency and sell-through from the same day. See `blend_market` in `collector/collect.py`. Past hourly points from Dec 10 2026 on were rebuilt with this formula by the one-off `remarket.yml` workflow (`collector/remarket.py`): the listing value for each past hour comes from Umbral Market's hourly history, and sales are those known by that hour (whole earlier days, plus the share of that day's units sold up to the hour).
- **Prices:** every item listed in the three houses with market value, lowest buyout or median, and quantity. Search by name or item ID, sort by any column.
- **Item detail:** click an item for current stats per house and a market-value chart (1 day, 7 days, 14 days, or all history), with a table view. It also shows **velocity** over the last 7 days (sold per day, average sale price, sell-through, time to sell, how fast a new cheapest listing gets undercut, new, expired and cancelled units per day) and the **current listings** in each house, cheapest 25 price levels with quantities.
- **Left the AH (item chart pane):** under the price lines, the units that left the auction house each hour in the houses shown, stacked as expired (at the base), sold and cancelled, with each house's numbers in the hover tag and the table view. Counts are recorded actuals per hour from the hourly snapshot comparison (`x` rows: `[hour, expired, cancelled]`, plus the `s` sales rows, kept 14 days); meta.json's `xsince` is the first hour expiries were saved per hour (Dec 13 2026). Raw scans aren't kept, so earlier hours can't be rebuilt: days before that show each day's average per hour (the daily totals over the hours scanned, 8 days kept) as a faint band. Toggle it with the Left the AH button.
- **Sales heat map:** below the item window's price heat map, units sold per hour laid out as hour of day by date in your time zone, per house, with an average row. Dark gray means scanned with nothing sold, empty means not scanned. Houses with under 5 sales show "too few sales yet" instead of a pattern, and the note says how many days it rests on, how sales relate to the lowest buyout against the day's average (once there are 48 hours to compare), and when fast undercut wars may inflate the counts. The data is each item's `s` rows and `meta.json`'s `vhours` (see `collector/velocity.py`), kept 14 days. `tools/velocity_by_hour.py` runs the same comparison across every item.
- **Random-suffix gear:** "Wild Leather Leggings of the Bear" and every other rolled suffix is tracked as its own item, with its own row in Prices and search and its own item window (price history, listings, velocity, what the suffix adds). Listings of the same item without a suffix are their own entry too. The combined base item no longer appears in lists; its window ("all suffixes") compares every suffix and is linked from each variant. Where two entries would read the same, the name gets the item level, e.g. "Sorcerer Cloak (ilvl 38)".
- **Flips (F3):** same-house undercuts, gear bids and **dips** (a lowest buyout 25%+ under its usual, the median daily low of the last 7 days, 50+ listed; in a backtest of every item since launch these were back up within 3 days two times in three). Profit each is after the cut and the deposits you expect to lose relisting: with sell-through t, (1 − t) ÷ t listings expire or are pulled before one sells, each losing a 24-hour deposit of 60% of the vendor price in Horde and Alliance (300% assumed in Blackwater). Flips that lose money once deposits count, or whose market value is up 30%+ in a week (those mostly fell back), are flagged and left out by Hide illiquid. Vendor prices come from Umbral Market's tooltips (`collector/vendor.py`, `vendor.json`, 250 a run, most-listed items first); dips from `collector/dips.py`.
- **Faction gaps:** items you can buy cheap in one house and sell higher in another after the house's cut (5% faction, 15% Blackwater). "Horde only" limits it to houses a Horde character can use.
- **How long gaps last:** Faction gaps shows, per route and at the Sell at price, how long the gap has been open (every hourly scan since it opened; "new" in its first 2 hours, "+" if it was already open when hourly tracking began), how long past gaps on that route usually lasted (median of those seen to open and close), and on how many of the last 30 days it had a gap (hourly scans plus daily prices, including the backfill). All three filter and sort. The item window draws each route's open hours as a strip. Hours a house wasn't scanned are skipped, not counted as closed. See `collector/gap_history.py`; with only a day or two of hourly scans, "Usually lasts" rests on few gaps and firms up as the 14 days of hourly history fill.
- **Watchlist:** star items to pin them. Saved in your browser.
- **Price alerts:** the bell on a Watchlist or Portfolio row sets alerts for that item: lowest buyout or market value at or below / at or above a price (any house shown or one house), a 24h move of some %, and for items you hold, the position's gain or loss % (take profit, stop loss). They're checked each time new prices load. A fired alert marks the row and the panel header, puts a count in the tab title, and can show a browser notification and play a sound. It fires once, then again only after the condition has gone false and come back. There's no server, so alerts only run while a dashboard tab is open in that browser; a background tab keeps checking while any alert is on. Saved in your browser. Code in `site/alerts.js`.
- **Gold traded (est.):** a side panel with estimated gold traded per day for each house or all houses together: today projected from the hours so far, the 7-day average, a 14-day bar chart, and the top 5 items by gold. The item window shows gold traded per day for that item. Like sales, these are floors.
- **Crafting:** pick your professions and house to see every recipe's material cost at today's buyouts, what the product sells for after the cut, profit, sales per day, and how many to make (up to one day of sales, fewer if buying more materials climbs the order book until a craft stops paying).
- **Crafting in the item window:** under the house cards, **Market Data** and **Crafting** switch the rest of the window. Crafting shows the item's recipe with each material's cost, the craft's total, what it sells for after the cut, profit, sales per day and how many to make, side by side for the houses picked at the top right, with the best house's column marked and ◂ on each material's cheapest house. Below it, **Used in** is the F5 table for the recipes that take this item as a material, with how many each needs. It uses F5's house, professions, skill levels and checkboxes, so changing them in either place changes both. Materials and products open their own windows, and the window stays on Crafting while you follow them.
- **Invest:** research-backed calls (Accumulate, Hold, Take profit, Avoid, Watch) for about 30 items whose prices rose over time in Classic, early retail and Forever's first weeks, plus items that have risen steadily in Forever on their own. The research lives in `collector/invest_notes.json` (edit it to add items or content dates); the signals are computed from this site's own history in `collector/invest.py`. Not financial advice.
- **Patch notes (in F1 News):** every WoW: Forever hotfix and patch note from Blizzard, with the auction house items each one names, a rule-based guess at the price direction (▲/▼) and what the price actually did over the next 3 days, scored right, wrong or flat. Items a note names get a cyan ◆ marker on their price chart and a "Blizzard changes" panel in their window. The guesses are roughly a coin flip so far; they are hints, not signals.
- **News (F1) and the briefing:** a market bulletin written by the hourly job from this site's own data, by fixed rules and templates (no AI, no API key): three editions a day in US Central time, **Morning** at 8 AM (overnight from 10 PM), **Afternoon** at 3 PM and **Evening** at 10 PM, each covering the hours since the one before, plus a **Last 6 hours** edition rebuilt every hour. Each has a headline, per-house moves (market value and lowest buyout of liquid items weighted by gold traded, gold and units listed, gold traded against the same hours yesterday), sectors, top 5 risers and fallers per house, lowest-buyout swings, supply shifts, new and open dips and recent hotfixes, with every item linking to its window. F1 is the page the site opens on: a news-style front page for the edition picked, in four sections (Top, Horde, Alliance, Blackwater), with a 48-hour price chart for each lead story, item icons and sparklines on the others, and a 24-hour liquid-items index per house; the full report with every table follows below it. Patch notes get their own generated articles (one per Blizzard note that names items: headline, the note, the rule's call, how it scored, the price since, and a daily price chart marking the note) above the full patch-notes table. On phones the sections become swipeable tabs, the other stories a row of cards, and a bottom bar (News, Prices, Flips, Trades, More) replaces the F-key tabs. Wording comes from 313 phrasings in four tones (`collector/bulletin_text.py`); an edition takes one tone, and a phrasing isn't reused within a week where the lists allow. 14 days of editions are kept in `bulletin.json`, carried forward from the live site. Code in `collector/bulletin.py`.
- **Trades (F8):** a profit tracker. Log buys, sells, materials used in crafts and lost listing fees (from the + on F3 and F4 rows, "+ Log trade" in an item window, or by hand) and see realized profit, unrealized value of what you hold at current prices after the cut, gold tied up, and profit and return by strategy and by item. First in, first out per item. Saved in your browser (`localStorage`), with CSV export and import for backups. It also tracks your characters' wallet gold, gold in bids and listed auctions, and charts net worth (those plus items held) over time. All of it stays in your browser; "Backup all" saves it to one file. Code in `site/trades.js`.

- **Sync between devices:** the **Sync** button at the top right (or *Sync devices* on F7) keeps your watchlist, trades, characters and net worth, price alerts, chosen houses, professions and the Portfolio value setting the same on your phone and other browsers. *Turn on sync* gives you a permanent 6-digit code; enter it under Sync on another device to link it. No account needed. Data is encrypted in the browser (AES-GCM, key derived from the code) before it goes to a small Cloudflare Worker (`sync-worker/`), so the server stores scrambled text; it's basic protection, since anyone with the code can use it, and each visitor gets at most 20 wrong codes per 10 minutes. Each sync is a three-way merge per record against the last synced copy, and the server only accepts saves made on top of its latest version, so trades logged on two devices both survive and deletes carry over; if one record was changed differently on both, the device syncing wins. It syncs on opening the page, on returning to the tab, a few seconds after a change, and every 5 minutes. Code in `site/sync.js`. The buttons stay hidden until the sync server is set up (below).

## One-time setup

1. **Blizzard API client.** Sign in at https://develop.battle.net/access/clients, choose *Create client*, give it any name, and use `http://localhost` as the redirect URL. Copy the client ID and secret.
2. **Repo secrets.** In this repo: *Settings → Secrets and variables → Actions → New repository secret*. Add `BLIZZARD_CLIENT_ID` and `BLIZZARD_CLIENT_SECRET`. Never commit them or paste them anywhere else.
3. **Pages.** *Settings → Pages → Build and deployment → Source: GitHub Actions* (skip if it's already set).
4. **First run.** *Actions → Update prices and deploy → Run workflow*. After that it runs by itself every hour.

History starts building from the first run. Hourly points are kept for 14 days, then rolled up into daily points kept for a year.

## Sync server (optional, free)

Sync between devices needs somewhere to keep the data, so it runs on Cloudflare's free Workers plan (100,000 requests a day, far more than this needs). One-time setup:

1. Create a free account at https://dash.cloudflare.com/sign-up and verify your email.
2. Go to *My Profile → API Tokens → Create Token*, pick the **Edit Cloudflare Workers** template, set *Account Resources* to your account and *Zone Resources* to All zones, then *Continue to summary → Create Token*. Copy the token.
3. In this repo: *Settings → Secrets and variables → Actions → New repository secret*, name `CLOUDFLARE_API_TOKEN`, paste the token.
4. *Actions → Deploy sync server → Run workflow*. It deploys `sync-worker/` (registering a workers.dev subdomain if your account has none), then starts a site update, which writes the server's address into `site/sync.json`. The Sync button appears a few minutes later.

The workflow runs again by itself when `sync-worker/` changes. If the token is missing, the site simply has no Sync button.

## Visitor stats (optional, free)

The site sends cookieless visitor stats to [Umami Cloud](https://cloud.umami.is) (site id in `site/index.html`). Each F-key tab counts as its own page (`/wow-forever-dashboard/invest` and so on) and opening an item window sends an "Item opened" event with the item's name. Nothing from the watchlist, portfolio, trades or sync code is sent.

To see the stats inside the dashboard, open `https://trenkost.github.io/wow-forever-dashboard/#admin` and enter the admin passcode. Nothing on the site links there. The window shows Umami's share page for the site, and the share link comes from the sync server, which only hands it out with the right passcode (10 wrong tries per 10 minutes per visitor), so it never appears in the page source. Unlocking also stops Umami counting that browser's own visits. This works on Umami's free plan, which has no API access. One-time setup, after the sync server above is set up:

1. In Umami Cloud: open the website's *Edit* / settings page, turn on *Share URL*, and copy the link.
2. In this repo: *Settings → Secrets and variables → Actions*, add `UMAMI_SHARE_URL` (the link) and `ADMIN_PASSCODE` (a long passcode of your choice).
3. *Actions → Deploy sync server → Run workflow*. It copies both secrets to the worker.

Anyone who has the share link itself can read the stats, so don't post it anywhere. If it leaks, turn the share URL off and on again in Umami to get a new one, update the secret and rerun the workflow.

## Seeding past price history (one-off)

The dashboard's own history starts from its first run. To fill in the time before that, go to *Actions → Update prices and deploy → Run workflow*, tick **backfill**, and run it once. It pulls [Umbral Market](https://umbralmarket.com/forever)'s daily history for each house (up to 90 days, so back to Forever's launch) and adds it as daily points, only for days before the dashboard's own data. Running it again does no harm.

## Sales figures before our own tracking builds up

Our sales numbers come from comparing hourly snapshots, so a house needs a few days of tracking first. Until a house has 72 hours of its own data in the last 7 days, tracked items use outside figures where we have them, tagged by source on the page (`collector/sales_seed.py`); every other item uses our own snapshots, however short:

- **WoWAuctions** (Alliance and Horde, WoW Forever Normal, per house): units sold and expired over the last 7 days plus WoWAuctions' market value, from the public item pages of tracked items (the Invest tab's items, then the most-listed items, 150 in all). At most 25 pages per house per run, 3 seconds apart, each item once a day. Credit in the footer.
- **TSM figures are not used** (since Dec 11 2026). Umbral Market serves TradeSkillMaster's region values per item id without saying which game version they cover, and they don't match Forever (Fused Wiring: TSM 13s average sale, 56s market; every Forever house lists it at 1g 60s or more). Old TSM rows are removed on the next run.

Sale prices are always this house's own once we've seen 3 sales there; an outside price more than 3x from the current listing value is ignored.

After 72 hours our own numbers take over automatically and the outside fetches stop. `--no-fallback` turns both off.

## Retail prices around expansion launches (optional)

The Invest tab's "Same point after launch" lines show what each tracked item (Forever items only, by item id) did in retail after the Dragonflight, The War Within and Midnight launches, lined up by days since launch, using real daily prices from [Undermine Exchange](https://undermine.exchange/)'s API. Items with no retail history around a launch are listed under `missing` in `retail_launches.json`; no other items are pulled.

1. Sign in with Patreon at https://undermine.exchange/api.html (free; no paid membership needed) and reveal your API key.
2. Add it as the repo secret `UNDERMINE_API_KEY` (same place as the Blizzard secrets).
3. Run *Actions → Update prices and deploy → Run workflow* once. The data is written to `site/data/retail_launches.json` and carried forward from the live site after that. It is fetched again only when you add items or launches to the notes, or when you tick **refresh_retail**.

## Classic on the same day after launch

The Classic line and the Invest tab's "vs Classic" ratio come from [Warcraft Maps' price outlook](https://warcraftmaps.com/auction-house/price-outlook), which shows what each material cost in Classic 2019 on the day after launch Forever is on today. That page only shows today, so the collector (`collector/classic_outlook.py`) reads it every few hours and keeps one point per day in `site/data/classic_points.json`, carried forward from the live site. "vs Classic" divides today's price by the Classic point nearest Forever's day (none if the nearest is more than a week away). The hand-kept day-34 figures in `invest_notes.json` are the starting point, labelled as from write-ups.

## Population sample (daily, for the pricing models)

`population.yml` runs once a day (09:10 UTC, or *Actions → Population sample → Run workflow*) and writes one file the item-usefulness models read: `population.json` on the **population** branch (`https://raw.githubusercontent.com/Trenkost/wow-forever-dashboard/population/population.json`). Code in `collector/population.py`. It uses the same Blizzard secrets as the price job and costs nothing.

- **Class mix** from [WoWCensus](https://wowcensus.io/forever/)'s public Markdown (`index.md`, about 7.9M characters surveyed), plus its guild figures (share of characters in a guild, about 53%) and its zone sightings from the last 30 days (end-game / leveling / capital / starting mix and the busiest places' average level). Those sightings include characters without a guild, so they're kept as an outside check on the sample.
- **Level sample** from Blizzard's profile API: every day it reads the rosters of the ~490 US, AU and EU guilds WoWCensus lists (top 25 per faction on each realm; about 280k characters on the first run), up to 2,000 more guilds found along the way, then checks 15,000 character profiles for level, class, last login and guild (never-checked names first, then the longest since last check). Names and guilds are kept on the population branch, so the list grows each day. About 16k API calls, roughly 35 minutes, against a limit of 36k an hour.
- **Groups:** `sample` has `all`, `us`, `eu` and region/ruleset groups (`us/Normal` is the auction houses this site tracks), each with all known characters and those active in the last 7 days: level histogram (levels 1–60; Blizzard only shows characters from level 10), share at 60, median, class mix. `headline` picks `us/Normal` once it has 500 active characters.
- **Bias:** a guild sample leans toward higher levels and very active players (first test, Dec 14: US Normal known characters median level 31 and 10.8% at 60, active ones median 36 and 14.6% at 60; aotc.gg had 25 / 9.7% and 32 / 14.3%). `calibration` is `none` for now, so use the raw numbers for trends, not levels. `history.json` keeps the headline per day.

## How it works

```
GitHub Actions (hourly) ──▶ collector/collect.py ──▶ site/data/*.json ──▶ GitHub Pages
        ▲                                                                     │
        └──────────── reads the previous history back from the live site ◀────┘
```

- `collector/collect.py` (Python standard library only) gets an OAuth token with the client credentials, downloads each house plus its commodities, and computes per item: lowest buyout, market value, median, units and listings. It merges the new hour into the history it downloads from the live site, so nothing is committed to git and the repo stays small. If that download fails, the run stops instead of wiping history.
- **Velocity** (`collector/velocity.py`): the job keeps last hour's listings in the Actions cache and compares each new snapshot with it. Auction ids persist for a listing's life and prices never change, so a listing that shrank was partly bought, and one that vanished is classified by its last time-left bucket and price: from under 2 hours left it may have expired and is never counted as sold; a commodity that leaves while priced at or below the cheapest listing still up, and within 3x the price at the cheapest 15% of last hour's units, was bought (the house fills cheapest first), otherwise cancelled; gear is counted as sold unless a cheaper repost of it appeared. Sales are therefore a floor. Daily totals live in each item's history entry (`v`), with hours covered per house in `meta.json`. Losing the cache only skips one hour.
- **Recipes and crafting** (`collector/crafting.py`): recipes come from Blizzard's profession endpoints, fetched incrementally (up to 1,500 calls a run) and re-walked weekly into `recipes.json`. Each run writes `crafting.json` with cost, sale price, profit, sales per day and suggested quantity per recipe and house. Vendor-sold reagents (thread, vials, flux, dyes and similar) use a short hand-kept list in `crafting.py`, since the API can't say what vendors sell.
- **Patch notes** (`collector/patchnotes.py`): each run reads the World of Warcraft feed on news.blizzard.com for Forever hotfix and patch-note articles (plus the living "WoW: Forever Hotfixes" post, id 24315281), parses the dated sections from the server-rendered HTML, and matches item names exactly against `items.json` (a short stoplist skips names that are also spell or place names). Parsed articles are kept in `patchnotes_src.json` and carried forward, so a failed fetch or an article leaving the feed loses nothing. `patchnotes.json` holds the notes, the guesses and the scored outcomes. Pass `--no-patchnotes` to skip the fetch.
- Item names and icons come from Blizzard's `static-forever` item data first, up to 3,000 new items per run. Blizzard is missing many Forever items, so any item still unnamed is filled from [Umbral Market](https://umbralmarket.com/forever)'s free per-house item lists (one request per house per run, no key), including its category (class and subclass ids, mapped to Blizzard's names in `collector/classify.py`). Their terms ask for a visible "Data by Umbral Market" link, which is in the site footer. Pass `--no-fallback` to skip it.
- **Tooltips** (`collector/tooltips.py`, `site/data/tooltips.json`): from Blizzard's Forever item data where it has the item. About 6,500 listed items aren't there; those get the full tooltip from [Umbral Market](https://umbralmarket.com/forever)'s documented, free tooltip API (`/api/forever/v1/item/{id}/tooltip`, credit in the footer), up to 500 items per run, 0.4 s apart, each fetched once. Umbral reads items Blizzard's API lacks from the Forever game client and marks them as estimates; the item window says so.
- **Suffix variants** (`collector/variants.py`): Forever gear auctions carry the rolled suffix as one bonus id (`"bonus_lists": [12722]` = "of the Bear"). Each run also computes stats, listings and velocity per `<item>:<bonus>` from the same listings, writes them to `variants.json` and `vhistory/*.json` (hourly points roll up to daily after 48 hours), and leaves the item history and market totals untouched. Suffix names per bonus id come from Umbral Market's item prices, seeded in the code and topped up for new ids (at most 5 lookups a run).
- `site/` is a plain HTML/JS dashboard that reads the JSON files.

### Blizzard endpoints used (undocumented, community-mapped)

| What | Request |
|---|---|
| Token | `POST https://oauth.battle.net/token` (`grant_type=client_credentials`) |
| House | `GET /data/wow/ruleset/2/auctions/{house}?namespace=dynamic-forever-us` |
| Commodities | `GET /data/wow/ruleset/2/auctions/{house}/commodities?namespace=dynamic-forever-us` |
| Item | `GET /data/wow/item/{id}?namespace=static-forever-us` |
| Professions | `GET /data/wow/profession/index`, `/profession/{id}`, `/profession/{id}/skill-tier/{tier}` (`static-forever-us`) |
| Recipe | `GET /data/wow/recipe/{id}?namespace=static-forever-us` |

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
