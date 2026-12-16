import os; os.environ['STRICT']='1'
import numpy as np, pandas as pd, trade
HT = pd.read_pickle('/home/user/engine/hourly_pred2.pkl')
for house in (114,111,117):
    d,it = trade.dense(house); P = HT[HT.house==house].set_index(['t','item'])
    for gap,tf in ((.15,.95),(.25,.90)):
        rs=[r for r in trade.old_snipe(house,d,it,gap,tf) if not r['gear'] and r['lpd']>=20]
        cut=trade.CUT[house]; dep=trade.DEPF[house]
        for r in rs:
            try: p=P.loc[(r['t'],r['item'])]
            except KeyError: r['en']=None; continue
            fair=np.exp(p.lprice+p.p24); vend=float(it.get(r['item'],{}).get('sell_price') or 0)
            r['en']=(fair*(1-cut)-dep*vend-r['low'])/r['low']
        for lone in (True, False):
            sub=[r for r in rs if r['lone']==lone and r.get('en') is not None]
            lab=f"{house} {'lone' if lone else 'book'} {int(gap*100)}%"
            trade.summ([r for r in sub if r['en']>=0.05], lab+' engine agrees (>=5%)')
            trade.summ([r for r in sub if r['en']<0.05], lab+' engine disagrees')
