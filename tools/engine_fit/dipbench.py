import os; os.environ['STRICT']='1'
import numpy as np, pandas as pd, trade
trade.MAXH = 72
HT = pd.read_pickle('/home/user/engine/hourly_pred2.pkl'); HT = HT[HT.t % 24 == 0]
for house in (114,111,117):
    d,it = trade.dense(house); MIN,Q,H,ids = d['MIN'],d['Q'],d['H'],d['ids']
    days = H//24; ud = np.unique(days)
    dm = np.stack([np.nanmean(np.where(days==x, MIN, np.nan),1) if (days==x).sum()>=12 else np.full(len(ids),np.nan) for x in ud],1)
    qd = np.stack([np.nanmean(np.where(days==x, Q, np.nan),1) for x in ud],1)
    out=[]
    for k in range(7,len(ud)-1):
        if ud[k]+1 < 20788: continue
        usual = np.nanmedian(dm[:,k-7:k],1); qq = np.nanmean(qd[:,k-7:k],1)
        dip = dm[:,k] <= .75*usual; prevdip = dm[:,k-1] <= .75*np.nanmedian(dm[:,k-8:k-1],1)
        t = int(np.searchsorted(H,(ud[k]+1)*24))
        if t>=len(H): continue
        for i in np.nonzero(dip & ~prevdip & (qq>=20) & (usual>=100))[0]:
            m=it.get(int(ids[i]),{})
            if m.get('item_class') in ('Armor','Weapon') or np.isnan(MIN[i,t]): continue
            r=trade.pnl_of(house,MIN,Q,i,t,MIN[i,t],usual[i]*.9,float(m.get('sell_price') or 0))
            if r: r.update(low=MIN[i,t]); out.append(r)
    print(f'== {house} daily, 72h hold, strict sold test, Dec 1-12')
    trade.summ(out,'old dip day1 (25% under 7d median, relist .90x)')
    P=HT[HT.house==house]
    for mg in (.10,.20):
        rs=[r for r in trade.engine_trades(house,d,it,P.assign(p24=P.p72),mg,1.0,'p24') if not r['gear']]
        trade.summ(rs,f'engine once a day, 3-day forecast, margin {int(mg*100)}%')
