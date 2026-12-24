"""Build the engine's feature table from the Forever AH hourly export.

Every feature uses only data up to hour t. Targets are forward: where the price settles
(median p10 over the 24h window ending t+h) relative to the current smoothed p10.
"""
import numpy as np, pandas as pd, csv, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
WORK = os.environ.get('ENGINE_WORK', '/home/user/engine')
import load

HOUSES = [114, 111, 117]
STEP = 5          # sample every 5th hour (covers every hour of day)
RESET_H = 15      # US weekly reset Tuesday 15:00 UTC
CATS = ['consumable', 'material', 'speculative', 'recipe', 'gear', 'cosmetic', 'vendor trash', 'crates & writs', 'quest', 'bags', 'other']

def rsi(lx, n=14):
    d = lx.diff().fillna(0.0); g, l = d.clip(lower=0), (-d).clip(lower=0)
    cush = 0.005 / n
    ag = g.ewm(alpha=1/n, adjust=False, min_periods=n).mean(); al = l.ewm(alpha=1/n, adjust=False, min_periods=n).mean()
    return 100 - 100 / (1 + (ag + cush) / (al + cush))

def util_table():
    # item-utility inputs were tried and dropped (no gain); kept for the old experiments when the file is there.
    f = '/mnt/project-files/item-utility/item-utility.csv'
    if not os.path.exists(f):
        return pd.DataFrame()
    u = pd.read_csv(f)
    u = u.drop_duplicates('item_id').set_index('item_id')
    return u[['share_of_classes_who_can_use', 'demand_index_now_day40', 'demand_index_day130', 'projection_score_next_3_months']]

def house_frames(house):
    d = load.load(house); it = load.items(house)
    cover = (~np.isnan(d['P10'])).mean(1)
    keep = cover >= 0.3
    ids = d['ids'][keep]; H = d['H']
    P = pd.DataFrame(d['P10'][keep].T, index=H, columns=ids)
    MN = pd.DataFrame(d['MIN'][keep].T, index=H, columns=ids)
    MD = pd.DataFrame(d['MED'][keep].T, index=H, columns=ids)
    Q = pd.DataFrame(d['Q'][keep].T, index=H, columns=ids)
    return P, MN, MD, Q, it

def build(step=STEP, tmin=None):
    U = util_table()
    frames = {h: house_frames(h) for h in HOUSES}
    # common hour grid
    H = sorted(set().union(*[set(f[0].index) for f in frames.values()]))
    H = pd.Index(H)
    lx_all = {}
    for h, (P, MN, MD, Q, it) in frames.items():
        P = P.reindex(H); lraw = np.log(P.ffill(limit=6))
        lx_all[h] = lraw.rolling(6, min_periods=3).median()
    out = []
    for house, (P, MN, MD, Q, it) in frames.items():
        P, MN, MD, Q = (x.reindex(H) for x in (P, MN, MD, Q))
        ids = P.columns
        lraw = np.log(P.ffill(limit=6)); lx = lx_all[house]
        lmin = np.log(MN.ffill(limit=6)); lmed = np.log(MD.ffill(limit=6))
        Qf = Q.ffill(limit=6); lq = np.log1p(Qf)
        F = {}
        F['dev24'] = lx - lx.rolling(24, min_periods=12).median()
        med7 = lx.rolling(168, min_periods=72).median()
        F['dev7d'] = lx - med7
        m, s = lx.rolling(168, min_periods=84).mean(), lx.rolling(168, min_periods=84).std()
        F['bb7d'] = (lx - m) / (2 * s.where(s > 1e-4))
        m, s = lx.rolling(20, min_periods=10).mean(), lx.rolling(20, min_periods=10).std()
        F['bb20h'] = (lx - m) / (2 * s.where(s > 1e-4))
        F['rsi_h'] = rsi(lx)
        F['mom24'] = lx - lx.shift(24); F['mom72'] = lx - lx.shift(72)
        F['mom7d'] = med7 - med7.shift(72)   # slow trend of the weekly median
        F['min_gap'] = lmin - lx
        F['spread'] = lmed - lraw
        F['supply'] = lq - lq.rolling(168, min_periods=72).median()
        F['supply24'] = lq - lq.shift(24)
        leave = (Qf.shift(1) - Qf).clip(lower=0)
        qm = Qf.rolling(24, min_periods=12).mean()
        F['turnover24'] = leave.rolling(24, min_periods=12).sum() / qm.where(qm > 0)
        F['lqty'] = lq
        F['vol7d'] = lx.diff().rolling(168, min_periods=72).std()
        F['lprice'] = lx
        vend = pd.Series({i: float(it.get(i, {}).get('sell_price') or 0) for i in ids})
        F['vs_vendor'] = (lx - np.log(vend.where(vend > 0)).reindex(ids).values).clip(-1, 8)
        # cross-house: this house vs the mean of the other houses that list it
        others = [lx_all[o].reindex(columns=ids) for o in HOUSES if o != house]
        oth = pd.concat(others).groupby(level=0).mean() if others else None
        F['xhouse'] = lx - oth.reindex(H)
        cat = pd.Series({i: load.category(it.get(i, {}), i) for i in ids})
        # sector moves: category median of 24h and 7d momentum at each hour
        for nm in ('mom24', 'dev7d'):
            sec = pd.DataFrame(index=H, columns=ids, dtype=float)
            for c in cat.unique():
                cols = cat.index[cat == c]
                sec[cols] = np.repeat(F[nm][cols].median(axis=1).values[:, None], len(cols), 1)
            F['sec_' + nm] = sec
        # targets
        fut = lraw.rolling(24, min_periods=12).median()
        Y = {h: fut.shift(-h) - lx for h in (24, 72, 168)}
        # sampled rows
        rows = H[::step]
        rows = rows[(rows - H[0]) >= 72]
        if tmin is not None: rows = rows[rows >= tmin]
        idx = pd.MultiIndex.from_product([rows, ids], names=['t', 'item'])
        df = pd.DataFrame(index=idx)
        for k, v in F.items():
            df[k] = v.loc[rows].values.ravel()
        for h, v in Y.items():
            df[f'y{h}'] = v.loc[rows].values.ravel()
        df['lmin'] = lmin.loc[rows].values.ravel()
        df['lraw'] = lraw.loc[rows].values.ravel()
        df = df.reset_index()
        df['house'] = house
        df['cat'] = df['item'].map(cat)
        meta = pd.DataFrame.from_dict({i: it.get(i, {}) for i in ids}, orient='index')
        qmap = {'POOR': 0, 'COMMON': 1, 'UNCOMMON': 2, 'RARE': 3, 'EPIC': 4, 'LEGENDARY': 5}
        df['quality'] = df['item'].map(meta['quality'].map(qmap))
        df['ilvl'] = pd.to_numeric(df['item'].map(meta['item_level']), errors='coerce')
        df['reqlvl'] = pd.to_numeric(df['item'].map(meta['required_level']), errors='coerce')
        df['vendor'] = df['item'].map(vend)
        for c in U.columns:
            df['u_' + c] = df['item'].map(U[c])
        out.append(df.dropna(subset=['lprice']))
    D = pd.concat(out, ignore_index=True)
    D['hod'] = D['t'] % 24
    D['since_reset'] = ((D['t'] - (RESET_H + 24 * 5)) % 168)  # hour 0 = Thu 00:00 UTC epoch; Tue = day 5
    D['cat_code'] = D['cat'].map({c: i for i, c in enumerate(CATS)}).fillna(len(CATS) - 1).astype(int)
    D['house_code'] = D['house'].map({114: 0, 111: 1, 117: 2})
    return D

if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'hourly':
        D = build(1, 20788 * 24); D.to_pickle(f'{WORK}/hourly_test.pkl'); print(D.shape); sys.exit()
    D = build()
    D.to_pickle(f'{WORK}/table.pkl')
    print(D.shape); print(D.describe().T.to_string())
