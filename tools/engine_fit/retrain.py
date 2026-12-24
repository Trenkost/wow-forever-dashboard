"""Weekly retrain of the pricing engine (.github/workflows/engine-retrain.yml).

1. Archive: the site keeps 14 days of hourly points, so each run saves the new ones (with p10, the engine's
   price, recorded from Dec 16 2026) to the hourly-data branch as dash/<house>/<first>-<last>.csv.gz,
   in the same columns as the Forever AH export.
2. Data: the export (<house>/part-*.csv.gz and delta-*/<house>/part-*.csv.gz) plus the archive. Where both
   have an hour, the export wins.
3. Test on unseen days: a candidate is fitted on everything but the last 3 days that have 3-day outcomes
   (HOLDOUT_H), then it and the live model (collector/engine_model.json) are scored on those days.
4. Ship only if the candidate beats the live model: lower 3-day median error, and 1-day median error no more
   than 0.5% (relative) worse. Then refit on every day and write engine_model.json. Either way the result is
   appended to retrain-log.json.

    python retrain.py --hourly-data DIR --site URL [--work DIR] [--model PATH] [--log PATH] [--no-archive]
"""
import argparse, csv, datetime, glob, gzip, json, math, os, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..'))
HOUSES = (114, 111, 117)
SHARDS = 64
HOLDOUT_H = 72          # hours of rows held out (each with its full 3-day outcome)
MIN_HOLDOUT = 5000      # rows per horizon, or no decision
SAMPLE = 25000          # rows scored per horizon (the live model is walked in pure Python)
LIQUID = math.log1p(20)
SLACK24 = 1.005
COLS = ['house_id', 'item_id', 'ts', 'min_unit', 'p10_unit', 'median_unit', 'mean_unit', 'quantity', 'listings']


def get(url, tries=4):
    for k in range(tries):
        try:
            with urllib.request.urlopen(url + f'?t={int(time.time())}', timeout=120) as r:
                return json.loads(r.read())
        except Exception:
            if k == tries - 1:
                raise
            time.sleep(5 * (k + 1))


def fetch_site(site, dest):
    os.makedirs(dest, exist_ok=True)
    base = site.rstrip('/') + '/data/'
    for name in ('items.json', 'vendor.json', 'patchnotes.json', 'recipes.json'):
        json.dump(get(base + name), open(f'{dest}/{name}', 'w'))
    with ThreadPoolExecutor(8) as pool:
        shards = list(pool.map(lambda i: get(f'{base}history/{i}.json'), range(SHARDS)))
    return shards


def archive(shards, hd):
    """Write hourly points newer than what dash/<house>/ already holds. Returns {house: rows written}."""
    out = {}
    for hid in HOUSES:
        d = f'{hd}/dash/{hid}'
        os.makedirs(d, exist_ok=True)
        done = max([int(os.path.basename(f).split('-')[1].split('.')[0]) for f in glob.glob(f'{d}/*.csv.gz')] or [0])
        rows = []
        for sh in shards:
            for key, per in sh.items():
                if ':' in key:
                    continue
                for p in (per.get(str(hid)) or {}).get('h') or ():
                    if p[0] > done and len(p) > 4 and p[4] and p[1]:
                        rows.append((hid, int(key), p[0] * 3600, p[1], p[4], p[2], p[2], p[3], ''))
        if not rows:
            out[hid] = 0
            continue
        rows.sort(key=lambda r: (r[2], r[1]))
        first, last = rows[0][2] // 3600, rows[-1][2] // 3600
        with gzip.open(f'{d}/{first}-{last}.csv.gz', 'wt', newline='') as fh:
            w = csv.writer(fh); w.writerow(COLS); w.writerows(rows)
        out[hid] = len(rows)
    return out


def merge(hd, site_dir, dest):
    """dest/<house>/: links to every source part (archive first, export last, so the export wins an hour both
    have) and an items.csv with the export's rows plus items it lacks from the site's items.json."""
    items_site = json.load(open(f'{site_dir}/items.json'))
    vendor = json.load(open(f'{site_dir}/vendor.json'))
    for hid in HOUSES:
        d = f'{dest}/{hid}'
        os.makedirs(d, exist_ok=True)
        for f in glob.glob(f'{d}/part-*'):
            os.remove(f)
        srcs = [('a', f) for f in sorted(glob.glob(f'{hd}/dash/{hid}/*.csv.gz'))]
        srcs += [('x0', f) for f in sorted(glob.glob(f'{hd}/{hid}/part-*.csv.gz'))]
        srcs += [('x1', f) for f in sorted(glob.glob(f'{hd}/delta-*/{hid}/part-*.csv.gz'))]
        for i, (tag, f) in enumerate(srcs):
            os.symlink(os.path.abspath(f), f'{d}/part-{tag}-{i:05d}.csv.gz')
        rows, seen = [], set()
        for f in [f'{hd}/{hid}/items.csv'] + sorted(glob.glob(f'{hd}/delta-*/{hid}/items.csv')):
            if os.path.exists(f):
                for r in csv.DictReader(open(f)):
                    if r['item_id'] not in seen:
                        seen.add(r['item_id']); rows.append(r)
        for key, info in items_site.items():
            if key not in seen and key.isdigit():
                seen.add(key)
                rows.append({'item_id': key, 'name': info[0], 'quality': info[1], 'item_class': info[2],
                             'item_subclass': info[3], 'item_level': info[5] if len(info) > 5 else '',
                             'required_level': '', 'sell_price': vendor.get(key, '')})
        with open(f'{d}/items.csv', 'w', newline='') as fh:
            w = csv.DictWriter(fh, fieldnames=['item_id', 'name', 'quality', 'item_class', 'item_subclass',
                                               'item_level', 'required_level', 'sell_price'])
            w.writeheader(); w.writerows(rows)


def score(te, y, pred, feats):
    import numpy as np, pandas as pd
    g = te.assign(pr=pred)
    ic = g.groupby(['house', 't'])[['pr', y]].corr(method='spearman').xs('pr', level=2)[y].mean()
    big = np.abs(pred) >= 0.10
    return {'medErr': round(float(np.median(np.abs(te[y].values - pred))), 4), 'ic': round(float(ic), 3),
            'bigRight': round(float(np.mean(np.sign(te[y].values[big]) == np.sign(pred[big]))), 3) if big.any() else None}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--hourly-data', required=True)
    ap.add_argument('--site', required=True)
    ap.add_argument('--work', default='/tmp/engine-retrain')
    ap.add_argument('--model', default=f'{ROOT}/collector/engine_model.json')
    ap.add_argument('--log', default=f'{HERE}/retrain-log.json')
    ap.add_argument('--no-archive', action='store_true')
    a = ap.parse_args()
    os.makedirs(a.work, exist_ok=True)
    os.environ['ENGINE_WORK'] = a.work
    os.environ['ENGINE_DATA'] = f'{a.work}/data'
    site_dir = f'{a.work}/site'
    shards = fetch_site(a.site, site_dir)
    if not a.no_archive:
        print('archived', archive(shards, a.hourly_data))
    del shards
    merge(a.hourly_data, site_dir, f'{a.work}/data')
    for f in glob.glob(f'{a.work}/cache/*.npz'):
        os.remove(f)

    sys.path.insert(0, HERE); sys.path.insert(0, f'{ROOT}/collector')
    import numpy as np
    import features, final, engine
    D = features.build()
    D = final.drop_shocks(D, site_dir)
    t72 = int(D.t[D.y72.notna()].max())
    ho = t72 - HOLDOUT_H
    print('rows', len(D), 'hours', int(D.t.min()), '-', int(D.t.max()), 'holdout from', ho)
    cand = final.fit(D, split=ho, kinds=[('p', None)])
    live = json.load(open(a.model))
    res = {'live': {}, 'candidate': {}}
    for h in (24, 72):
        y = f'y{h}'
        te = D[(D.t > ho) & D[y].notna() & (D.lqty >= LIQUID)]
        te = te.assign(**{y: te[y].clip(-3, 3)})
        if len(te) < MIN_HOLDOUT:
            print(f'holdout too small for {h}h: {len(te)} rows'); res = None; break
        te = te.sample(min(SAMPLE, len(te)), random_state=0)
        X = te[final.FEATS]
        pl = np.array([engine.predict(live['models'][f'p_{h}'], [None if v != v else float(v) for v in row])
                       for row in X.itertuples(index=False)])
        pc = cand[f'p_{h}'].predict(X)
        res['live'][h], res['candidate'][h] = score(te, y, pl, final.FEATS), score(te, y, pc, final.FEATS)
        res['n%d' % h] = len(te)
    ship = bool(res) and res['candidate'][72]['medErr'] < res['live'][72]['medErr'] \
        and res['candidate'][24]['medErr'] <= res['live'][24]['medErr'] * SLACK24
    day = lambda hr: datetime.datetime.fromtimestamp(hr * 3600, datetime.timezone.utc).strftime('%b %-d %Y')
    entry = {'ran': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%MZ'),
             'data': [int(D.t.min()), int(D.t.max())], 'holdoutFrom': ho, 'result': res, 'shipped': ship,
             'liveTrained': live.get('trained')}
    if ship:
        models = final.fit(D)
        trained = f'Forever AH export + dashboard history, {day(int(D.t.min()))} - {day(int(D.t.max()))} (weekly retrain)'
        size = final.export(models, a.model, trained)
        entry['trained'] = trained
        print('shipped new model', size, 'bytes')
    else:
        print('kept the live model')
    log = json.load(open(a.log)) if os.path.exists(a.log) else []
    log.append(entry)
    json.dump(log[-52:], open(a.log, 'w'), indent=1)
    msg = (f"Engine retrain: {'shipped a new model' if ship else 'kept the live model'}. "
           + (f"Unseen days, 1-day median error live {res['live'][24]['medErr']:.2%} vs new {res['candidate'][24]['medErr']:.2%}; "
              f"3-day live {res['live'][72]['medErr']:.2%} vs new {res['candidate'][72]['medErr']:.2%}." if res else 'Not enough unseen rows.'))
    print(msg)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        open(os.environ['GITHUB_STEP_SUMMARY'], 'a').write(msg + '\n')
    if os.environ.get('GITHUB_OUTPUT'):
        open(os.environ['GITHUB_OUTPUT'], 'a').write(f"shipped={'true' if ship else 'false'}\n")


if __name__ == '__main__':
    main()
