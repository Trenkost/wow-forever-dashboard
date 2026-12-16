import os; os.environ['STRICT']='1'
import numpy as np, pandas as pd, trade
HT = pd.read_pickle('/home/user/engine/hourly_pred2.pkl')
Y = pd.read_pickle('/home/user/engine/hourly_test.pkl')[['t','item','house','y24']]
HT = HT.merge(Y, on=['t','item','house'], how='left')
for house in (114,111,117):
    d,it = trade.dense(house); P = HT[HT.house==house]
    old = [r for r in trade.old_snipe(house,d,it,.25,.90) if not r['gear'] and r['lpd']>=20 and r['lone']]
    eng = trade.engine_trades(house,d,it,P,.10,1.0,'p24')
    eng = [r for r in eng if not r['gear'] and r['lpd']>=20]
    keys = pd.DataFrame([(r['t'],r['item']) for r in eng], columns=['t','item']).merge(P, on=['t','item'])
    err = (keys.p24 - keys.y24).dropna()
    inr = ((keys.y24 >= keys.q20_24) & (keys.y24 <= keys.q80_24))[keys.y24.notna()]
    hs = lambda rs: np.median([r['hrs'] for r in rs if r['sold']])
    print(house, 'eng hrs', hs(eng), 'old hrs', hs(old), '| fair err on buys median', round(float(np.median(np.abs(err))),3),
          'bias', round(float(np.median(err)),3), 'in range', round(float(inr.mean()),2),
          '| sold within 24h eng', round(np.mean([r['sold'] and r['hrs']<=24 for r in eng]),2), 'old', round(np.mean([r['sold'] and r['hrs']<=24 for r in old]),2))
