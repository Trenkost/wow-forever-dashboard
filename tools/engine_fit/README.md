# Pricing engine: fitting and backtests

Offline scripts behind `collector/engine.py` and `collector/engine_model.json`. They need numpy, pandas and lightgbm (the hourly job does not).

Data: the `hourly-data` branch (Forever AH hourly listing snapshots, Nov 13 - Dec 12 2026, plus `delta-dec16/` for Dec 12 - 16 copied in as `part-5NN.csv.gz`), checked out at `/home/user/hdsrc`. Paths are hard-coded to `/home/user/hdsrc` and `/home/user/engine`; edit them to run elsewhere.

1. `features.py` builds the feature table (every 5th hour) and `features.py hourly` the every-hour table for Dec 1-12.
2. `fit.py 24 72` fits on Nov 13-30 and scores Dec 1-12: rank correlation by item type against single indicators (`DROP=u_,spread TAG=_nospread` drops inputs).
3. `fitq.py` fits the 20%/80% range models and writes hourly predictions for the trade tests.
4. `trade.py` (with `STRICT=1 PRED=.../hourly_pred2.pkl`) runs the old snipe rules and engine buys through the same fill simulation; `dipbench.py` does the daily dip rule; `conc.py` checks how spread the profit is.
5. `final.py check` scores the production-size models; `final.py final` refits on all days and exports `engine_model.json` (copy it to `collector/`).
6. `parity.py` rebuilds one hour of history in the dashboard's format and checks `collector/engine.py` against LightGBM (correlation 0.998).

Results: `engine-scorecard.md` in the project files, summarised in the main README.

Retrain, Dec 16: `evalcmp.py` (needs `features.build(1, 20799*24+18)` saved as `hourly_new.pkl`) scores the production engine on the unseen Dec 12 18:00 - Dec 16 hours. It held up: rank correlation 0.58 at 1 day (0.59 on Dec 1-12), 3-day median error 14.4% against 17.2% for "price stays put", big calls right 80% (1 day) and 76% (3 days). `final.py final` was then refit on Nov 13 - Dec 16. `parity.py` now compares the 3-day forecast (engine.json no longer stores the 1-day one): correlation 0.999.
