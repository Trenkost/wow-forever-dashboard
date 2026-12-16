import numpy as np, pandas as pd, lightgbm as lgb, sys, json
D = pd.read_pickle('/home/user/engine/table.pkl')
SPLIT = 20788 * 24  # Dec 1 00:00 UTC
FEATS = ['dev24','dev7d','bb7d','bb20h','rsi_h','mom24','mom72','mom7d','min_gap','spread','supply','supply24','turnover24',
         'lqty','vol7d','lprice','vs_vendor','xhouse','sec_mom24','sec_dev7d','quality','ilvl','reqlvl',
         'u_share_of_classes_who_can_use','u_demand_index_now_day40','u_demand_index_day130','u_projection_score_next_3_months',
         'hod','since_reset','cat_code','house_code']
import os
DROP = [f for f in os.environ.get('DROP','').split(',') if f]
FEATS = [f for f in FEATS if not any(f.startswith(x) for x in DROP)]
TAG = os.environ.get('TAG','')
CATS = ['consumable','material','speculative','recipe','gear','cosmetic','vendor trash','crates & writs','quest','bags']

def rank_ic(df, col, y):
    """mean over hours of cross-sectional spearman, per category (house pooled by averaging houses)"""
    res = {}
    for c in CATS:
        vals = []
        for hs in (114, 111, 117):
            s = df[(df.cat == c) & (df.house == hs)][['t', col, y]].dropna()
            if len(s) < 100: continue
            r = s.groupby('t')[[col, y]].rank()
            r['t'] = s['t']
            g = r.groupby('t')
            ic = g.apply(lambda x: x[col].corr(x[y]) if len(x) >= 8 else np.nan, include_groups=False).dropna()
            vals.append(ic.mean())
        res[c] = np.nanmean(vals) if vals else np.nan
    return res

def run(h):
    y = f'y{h}'
    d = D.dropna(subset=[y]).copy()
    d[y] = d[y].clip(-3, 3)
    tr = d[d.t + h <= SPLIT]; te = d[d.t >= SPLIT]
    params = dict(objective='huber', alpha=0.3, learning_rate=0.05, num_leaves=63, min_data_in_leaf=500,
                  feature_fraction=0.8, bagging_fraction=0.7, bagging_freq=1, lambda_l2=10, verbose=-1, num_threads=4)
    m = lgb.train(params, lgb.Dataset(tr[FEATS], tr[y], categorical_feature=['cat_code','house_code']), 400)
    te = te.copy(); te['pred'] = m.predict(te[FEATS])
    te['neg_bb7d'] = -te['bb7d']; te['neg_dev7d'] = -te['dev7d']; te['neg_rsi'] = -te['rsi_h']
    out = {}
    for col in ('pred', 'neg_bb7d', 'neg_dev7d', 'neg_rsi'):
        out[col] = rank_ic(te, col, y)
    mae = {'naive': te[y].abs().median(), 'engine': (te[y]-te.pred).abs().median(),
           'to_7d_median': (te[y] + te.dev7d.fillna(0)).abs().median()}
    imp = sorted(zip(m.feature_importance('gain'), FEATS), reverse=True)[:15]
    m.save_model(f'/home/user/engine/model_y{h}{TAG}.txt')
    te[['t','item','house','cat',y,'pred']].to_pickle(f'/home/user/engine/pred_y{h}{TAG}.pkl')
    return out, mae, imp, len(tr), len(te)

for h in map(int, sys.argv[1:] or [24, 72]):
    out, mae, imp, ntr, nte = run(h)
    print(f'\n=== h={h}  train {ntr} rows, test {nte} rows')
    print(pd.DataFrame(out).round(3).to_string())
    print('median abs error (log):', {k: round(v, 4) for k, v in mae.items()})
    print('top features:', [f for _, f in imp])
