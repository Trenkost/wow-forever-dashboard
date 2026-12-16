import os; os.environ['STRICT']='1'
import pandas as pd, numpy as np, trade, collections
HT = pd.read_pickle('/home/user/engine/hourly_pred.pkl')
for house in (114,111,117):
    d,it = trade.dense(house); P = HT[HT.house==house]
    rs = [r for r in trade.engine_trades(house,d,it,P,.10,1.0,'p24') if not r['gear'] and r['lpd']>=20]
    by = collections.Counter(); n = collections.Counter()
    for r in rs: by[r['item']] += r['pnl']; n[r['item']] += 1
    tot = sum(by.values()); top = by.most_common(10)
    print(house, 'items', len(by), 'total', round(tot/1e4,1), 'top10 share', round(sum(v for _,v in top)/tot,2), 'top1', [(it.get(i,{}).get('name'), round(v/1e4,1), n[i]) for i,v in top[:5]])
    # profit excluding top 10 items
    # by price band
    for lo,hi in ((0,1e3),(1e3,1e4),(1e4,1e5),(1e5,1e9)):
        s=[r for r in rs if lo<=r['low']<hi]
        if s: print('   buy price', lo/1e4,'-',hi/1e4,'g  n',len(s),'win',round(np.mean([r['pnl']>0 for r in s]),2),'total',round(sum(r['pnl'] for r in s)/1e4,1))
    # days
    days = collections.defaultdict(float)
    for r in rs: days[r['t']//24] += r['pnl']
    print('   per day g:', [round(v/1e4) for k,v in sorted(days.items())])
