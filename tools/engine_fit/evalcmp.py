"""Same metrics, every hour: (a) production engine on unseen Dec 12 18:00+ ; (b) check model (fit to Dec 1) on Dec 1-12 and on Dec 12 18:00+."""
import numpy as np, pandas as pd, lightgbm as lgb, sys
FEATS = ['dev24','dev7d','bb7d','bb20h','rsi_h','mom24','mom72','mom7d','min_gap','supply','supply24','turnover24',
         'lqty','vol7d','lprice','vs_vendor','xhouse','sec_mom24','sec_dev7d','quality','ilvl','hod','since_reset','cat_code','house_code']
NEW = pd.read_pickle('hourly_new.pkl'); OLD = pd.read_pickle('hourly_test.pkl'); START = 20799*24+18
OLD = OLD[OLD.t < START - 72]
def score(tag, te, h, p):
    y = f'y{h}'
    g = te.assign(pr=p)
    ic = g.groupby(['house','cat','t'])[['pr', y]].corr(method='spearman').xs('pr', level=3)[y].mean()
    big = np.abs(p) >= 0.10
    print(f'{tag:34s} h={h} hours={te.t.nunique():3d} IC={ic:.3f} medAE={np.median(np.abs(te[y]-p)):.4f} naive={np.median(np.abs(te[y])):.4f} '
          f'big-call dir={np.mean(np.sign(te[y][big])==np.sign(p[big])):.3f}')
D = pd.read_pickle('table.pkl'); SPLIT = 20788*24
params = dict(learning_rate=0.06, num_leaves=31, min_data_in_leaf=500, feature_fraction=0.8, bagging_fraction=0.7,
              bagging_freq=1, lambda_l2=10, verbose=-1, num_threads=4, max_bin=127, objective='huber', alpha=0.3)
for h in (24, 72):
    y = f'y{h}'
    prep = lambda d: d.dropna(subset=[y]).assign(**{y: lambda x: x[y].clip(-3, 3)})
    n, o = prep(NEW), prep(OLD)
    prod = lgb.Booster(model_file=f'final_p_{h}.txt')
    score('production engine, unseen Dec 13-16', n, h, prod.predict(n[FEATS]))
    d = prep(D); tr = d[d.t + h <= SPLIT]
    m = lgb.train(params, lgb.Dataset(tr[FEATS], tr[y]), 200)
    score('fit to Dec 1, on Dec 1-12', o, h, m.predict(o[FEATS]))
    score('fit to Dec 1, on Dec 13-16', n, h, m.predict(n[FEATS]))
