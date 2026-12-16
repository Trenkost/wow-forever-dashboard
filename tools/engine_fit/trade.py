"""Trading benchmark on Dec 1-12 (held out): old snipe/dip rules vs engine-picked trades, same fill simulation."""
import numpy as np, pandas as pd, lightgbm as lgb, sys, statistics as st
sys.path.insert(0, '/home/user/engine'); import load
SPLIT = 20788 * 24
CUT = {114: .05, 111: .05, 117: .15}; DEPF = {114: .6, 111: .6, 117: 3.0}
FEATS = [l.split("'")[1] for l in []]
import fit_feats; FEATS = fit_feats.FEATS
MAXH = 48
import os
STRICT = os.environ.get('STRICT') == '1'

def dense(house):
    d = load.load(house); it = load.items(house)
    return d, it

def sim(MIN, Q, i, t, low, target, dep):
    """fill = first hour j in (t, t+48] with lowest >= target and units fell; else dump at 0.99x lowest at t+48."""
    T = MIN.shape[1]
    for j in range(t + 1, min(t + MAXH + 1, T)):
        if np.isnan(MIN[i, j]) or np.isnan(MIN[i, j - 1]): continue
        if MIN[i, j] >= target and Q[i, j] < Q[i, j - 1] and (not STRICT or MIN[i, j - 1] >= target):
            return j - t, None
    if t + MAXH >= T: return None, 'censored'
    j = t + MAXH
    while j > t and np.isnan(MIN[i, j]): j -= 1
    return 0, MIN[i, j]

def pnl_of(house, MIN, Q, i, t, low, target, vend):
    dep = DEPF[house] * vend
    hrs, dump = sim(MIN, Q, i, t, low, target, dep)
    if hrs is None: return None
    if hrs > 0: return dict(pnl=target * (1 - CUT[house]) - low - dep * (hrs // 24), hrs=hrs, sold=True)
    return dict(pnl=dump * .99 * (1 - CUT[house]) - low - dep * (MAXH // 24), hrs=None, sold=False)

def summ(rs, lab):
    if len(rs) < 15: print(f'  {lab:46} n={len(rs)} (too few)'); return
    roi = [r['pnl'] / r['low'] for r in rs]
    print(f"  {lab:46} n={len(rs):6} sold={100*np.mean([r['sold'] for r in rs]):3.0f}% win={100*np.mean([r['pnl']>0 for r in rs]):3.0f}% "
          f"medROI={100*np.median(roi):6.1f}% meanROI={100*np.mean(np.clip(roi,-1,5)):6.1f}% profit/trade={np.mean([r['pnl'] for r in rs])/1e4:7.3f}g total={sum(r['pnl'] for r in rs)/1e4:9.1f}g")
    return rs

def old_snipe(house, d, it, gap, tf):
    MIN, P10, Q, H, ids = d['MIN'], d['P10'], d['Q'], d['H'], d['ids']
    M = pd.DataFrame(MIN.T); ref = M.rolling(24, min_periods=16).median().shift(1).values.T
    qm = pd.DataFrame(Q.T).rolling(24, min_periods=1).mean().shift(1).values.T
    drops = np.nan_to_num(np.clip(Q[:, :-1] - Q[:, 1:], 0, None)); lpd = drops.sum(1) / Q.shape[1] * 24
    dip = MIN <= ref * (1 - gap)
    first = dip & ~np.concatenate([np.zeros((len(ids), 1), bool), dip[:, :-1]], 1)
    t0 = int(np.searchsorted(H, SPLIT))
    out = []
    for i, t in zip(*np.nonzero(first[:, t0:])):
        t += t0
        if not (qm[i, t] >= 20 and ref[i, t] >= 100): continue
        meta = it.get(int(ids[i]), {}); gear = meta.get('item_class') in ('Armor', 'Weapon')
        r = pnl_of(house, MIN, Q, i, t, MIN[i, t], ref[i, t] * tf, float(meta.get('sell_price') or 0))
        if r is None: continue
        r.update(item=int(ids[i]), t=int(H[t]), low=MIN[i, t], gear=gear, lpd=lpd[i], lone=P10[i, t] >= .92 * ref[i, t], house=house)
        out.append(r)
    return out

def engine_trades(house, d, it, P, margin, tf, use='p24', universe=None):
    """P: hourly predictions frame for this house with columns t,item,lprice,p24,p72."""
    MIN, Q, H, ids = d['MIN'], d['Q'], d['H'], d['ids']
    col = {int(x): k for k, x in enumerate(ids)}; hix = {int(h): k for k, h in enumerate(H)}
    qm = pd.DataFrame(Q.T).rolling(24, min_periods=1).mean().shift(1).values.T
    drops = np.nan_to_num(np.clip(Q[:, :-1] - Q[:, 1:], 0, None)); lpd = drops.sum(1) / Q.shape[1] * 24
    P = P.copy()
    pr = P['p24'] if use == 'p24' else (np.minimum(P['p24'], P['p72']) if use == 'min' else (P['p24'] + P['p72']) / 2)
    P['settle'] = np.exp(P['lprice'] + pr)
    if use == 'q20':
        P['settle'] = np.exp(P['lprice'] + P['p24'])
        P['cons'] = np.exp(P['lprice'] + P['q20_24'])
    else:
        P['cons'] = P['settle']
    P['vend'] = P['item'].map(lambda x: float(it.get(int(x), {}).get('sell_price') or 0))
    P['low'] = np.exp(P['lmin'])
    P['net'] = (P['cons'] * tf * (1 - CUT[house]) - DEPF[house] * P['vend'] - P['low']) / P['low']
    P['sig'] = P['net'] >= margin
    P = P.sort_values(['item', 't'])
    prev = P.groupby('item')['sig'].shift(1, fill_value=False)
    prevt = P.groupby('item')['t'].shift(1)
    P['first'] = P['sig'] & ~(prev & (P['t'] - prevt <= 2))
    out = []
    for r in P[P['first']].itertuples():
        i = col.get(int(r.item)); t = hix.get(int(r.t))
        if i is None or t is None or np.isnan(MIN[i, t]): continue
        if not (qm[i, t] >= 20 and r.low >= 100): continue
        meta = it.get(int(r.item), {}); gear = meta.get('item_class') in ('Armor', 'Weapon')
        x = pnl_of(house, MIN, Q, i, t, MIN[i, t], r.settle * tf, r.vend)
        if x is None: continue
        x.update(item=int(r.item), t=int(r.t), low=MIN[i, t], gear=gear, lpd=lpd[i], house=house, net=r.net)
        out.append(x)
    return out

if __name__ == '__main__':
    HT = pd.read_pickle(os.environ.get('PRED', '/home/user/engine/hourly_pred.pkl'))
    for house in (114, 111, 117):
        d, it = dense(house)
        print(f'\n===== house {house}  (Dec 1-12, held out)')
        print(' OLD RULES (non-gear, 20+ units leave/day)')
        for gap, tf in ((.15, .95), (.25, .90)):
            rs = [r for r in old_snipe(house, d, it, gap, tf) if not r['gear'] and r['lpd'] >= 20]
            summ([r for r in rs if r['lone']], f'snipe lone {int(gap*100)}% / relist {tf}x')
            summ([r for r in rs if not r['lone']], f'snipe whole-bottom {int(gap*100)}% / relist {tf}x')
        P = HT[HT.house == house]
        print(' ENGINE (same universe)')
        for margin in ([.10, .20] if os.environ.get('M') is None else [float(x) for x in os.environ['M'].split(',')]):
            for tf in (1.0,):
                for use in os.environ.get('USE','p24').split(','):
                    rs = [r for r in engine_trades(house, d, it, P, margin, tf, use) if not r['gear'] and r['lpd'] >= 20]
                    summ(rs, f'engine {use} margin {int(margin*100)}% relist {tf}x')
