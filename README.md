# Hourly price history (Forever AH export)

One-off export for flip backtests. Source: Forever AH (forever-ah.com) public API,
`/v1/houses/{key}/items/{id}/history?resolution=hour`. Credit: Forever AH and
Blizzard's Battle.net API. Not used by the dashboard.

Region US, ruleset 2 (Normal). Houses: `114` Horde, `111` Alliance, `117` Blackwater.
Coverage: from Forever AH's first snapshot (about 2026-11-13 17:00 UTC) to the
`to` time in each house's `progress.json`. Roughly one point per hour; some hours
are missing where Forever AH missed a scan (gaps of 1.25 to 4 h occur).

## Files

- `<house_id>/part-NNN.csv.gz`: hourly rows, 500 items per file, gzip CSV.
- `<house_id>/progress.json`: item list, counts, `empty` (no history) and
  `failed` (request errors) item ids.
- `<house_id>/items.csv`: item_id, name, quality, item_class, item_subclass,
  item_level, required_level, sell_price (vendor price, copper). The root
  `items.csv` is an older copy from Horde's first pass.

Totals: 114 Horde 7,590 items / 4.43M rows; 111 Alliance 7,638 / 4.55M;
117 Blackwater 6,699 / 2.59M. No failed requests. Snapshots run from
2026-11-13 17:22 UTC to 2026-12-12 18:00 UTC (Horde) or 23:00 UTC
(Alliance, Blackwater), per the `to` in each progress.json.

## Columns (part files)

| column | meaning |
|---|---|
| house_id | Blizzard house id (114, 111, 117) |
| item_id | item id |
| ts | snapshot time, Unix seconds UTC (Forever AH's scan time, not on the hour) |
| min_unit | lowest buyout per unit, copper |
| p10_unit | 10th percentile unit buyout, copper (as Forever AH computes it) |
| median_unit | median unit buyout, copper |
| mean_unit | mean unit buyout, copper (may be blank) |
| quantity | units listed |
| listings | auctions listed |

Only listing snapshots are available (no sales). Our dashboard's "market value"
(cheapest 15% of units) cannot be rebuilt exactly; `p10_unit` is the nearest.

Read all parts with pandas:

```python
import glob, pandas as pd
df = pd.concat(pd.read_csv(f) for f in glob.glob("*/part-*.csv.gz"))
```
