"""Fit the production models: 1-day and 3-day settle forecasts plus 20%/80% quantiles. Export as compact JSON trees.

    python final.py check   fit on rows whose targets end by SPLIT, score the rest
    python final.py final   fit on every row and write engine_model.json to ENGINE_WORK

Also imported by retrain.py (the weekly retrain). ENGINE_WORK (default /home/user/engine) holds table.pkl.
"""
import numpy as np, pandas as pd, lightgbm as lgb, json, sys, os

FEATS = ['dev24','dev7d','bb7d','bb20h','rsi_h','mom24','mom72','mom7d','min_gap','supply','supply24','turnover24',
         'lqty','vol7d','lprice','vs_vendor','xhouse','sec_mom24','sec_dev7d','quality','ilvl','hod','since_reset','cat_code','house_code']
WORK = os.environ.get('ENGINE_WORK', '/home/user/engine')
SPLIT = 20788 * 24   # Dec 1 00:00 UTC, for "check"
NT = {'p': 200, 'q': 120}
NAMES = [('p', None), ('q', .2), ('q', .8)]


def params(kind, a=None):
    p = dict(learning_rate=0.06, num_leaves=31, min_data_in_leaf=500, feature_fraction=0.8, bagging_fraction=0.7,
             bagging_freq=1, lambda_l2=10, verbose=-1, num_threads=4, max_bin=127)
    p.update(objective='huber', alpha=0.3) if kind == 'p' else p.update(objective='quantile', alpha=a)
    return p


def drop_shocks(D, src):
    """Hotfix supply shocks stay out of training: rows of a shocked item (and what's crafted from it) from 3 days
    before the change, whose targets straddle it, to a week after. src: a folder with the site's patchnotes.json
    and recipes.json. Dec 17 2026's herb change is one."""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'collector'))
    import engine
    sh = engine.shocks(json.load(open(f'{src}/patchnotes.json')), json.load(open(f'{src}/recipes.json')),
                       10**9, lambda i: 1, days=None)  # no prices here: reagent share by count
    bad = np.zeros(len(D), bool)
    for k, v in sh.items():
        bad |= ((D['item'] == int(k)) & (D['t'] >= v[0] - 72) & (D['t'] < v[0] + engine.SHOCK_DAYS * 24)).values
    print('shock rows dropped', int(bad.sum()), 'of', len(D))
    return D[~bad]


def fit(D, split=None, kinds=NAMES, horizons=(24, 72)):
    """{name: Booster}. split: only rows whose target window ends by that hour (t + h <= split)."""
    models = {}
    for h in horizons:
        y = f'y{h}'; d = D.dropna(subset=[y]); d = d.assign(**{y: d[y].clip(-3, 3)})
        tr = d[d.t + h <= split] if split is not None else d
        for kind, a in kinds:
            name = f'{kind}{"" if a is None else int(a * 100)}_{h}'
            models[name] = lgb.train(params(kind, a), lgb.Dataset(tr[FEATS], tr[y]), NT[kind])
    return models


def _tree(node, out):
    if 'leaf_value' in node:
        out.append([round(node['leaf_value'], 6)]); return len(out) - 1
    k = len(out); out.append(None)
    l = _tree(node['left_child'], out); r = _tree(node['right_child'], out)
    mt = {'None': 0, 'Zero': 1, 'NaN': 2}[node['missing_type']]
    out[k] = [node['split_feature'], round(node['threshold'], 6), l, r, 1 if node['default_left'] else 0, mt, round(node['internal_value'], 6)]
    return k


def export(models, path, trained):
    """Write the models as engine_model.json (collector/engine.py walks these trees)."""
    exp = {'features': FEATS, 'trained': trained, 'models': {}}
    for name, m in models.items():
        trees = []
        for t in m.dump_model()['tree_info']:
            out = []; _tree(t['tree_structure'], out); trees.append(out)
        exp['models'][name] = trees
    json.dump(exp, open(path, 'w'), separators=(',', ':'))
    return os.path.getsize(path)


if __name__ == '__main__':
    MODE = sys.argv[1]  # 'check' (fit on Nov, score Dec) or 'final' (fit on all)
    D = pd.read_pickle(f'{WORK}/table.pkl')
    if os.environ.get('SHOCKS'):
        D = drop_shocks(D, os.environ['SHOCKS'])
    models = fit(D, SPLIT if MODE == 'check' else None)
    if MODE == 'check':
        for name, m in models.items():
            h = int(name.split('_')[1]); y = f'y{h}'
            d = D.dropna(subset=[y]); d = d.assign(**{y: d[y].clip(-3, 3)}); te = d[d.t >= SPLIT]
            pr = m.predict(te[FEATS])
            if name.startswith('p'):
                g = te.assign(pr=pr)
                ic = g.groupby(['house', 'cat', 't'])[['pr', y]].corr(method='spearman').xs('pr', level=3)[y].groupby(level=1).mean()
                print(name, ic.round(3).to_dict(), 'medAE', round(float(np.median(np.abs(te[y] - pr))), 4))
            else:
                print(name, 'share below', round(float(np.mean(te[y] < pr)), 3))
    else:
        for name, m in models.items():
            m.save_model(f'{WORK}/final_{name}.txt')
        print('bytes', export(models, f'{WORK}/engine_model.json', 'Forever AH hourly snapshots, Nov 13 - Dec 16 2026'))
