import os; os.environ['STRICT']='1'
import numpy as np, pandas as pd, trade, warnings; warnings.filterwarnings('ignore')
SPLIT=20788*24
HT=pd.read_pickle('/home/user/engine/hourly_pred2.pkl')
D={h:trade.dense(h) for h in (114,111,117)}
def grid(h):
    d,it=D[h]; H=d['H']; ids=d['ids']
    M=pd.DataFrame(d['MIN'].T,index=H,columns=ids); Q=pd.DataFrame(d['Q'].T,index=H,columns=ids)
    med=M.rolling(24,min_periods=16).median().shift(1)
    drops=np.nan_to_num(np.clip(d['Q'][:,:-1]-d['Q'][:,1:],0,None)); lpd=pd.Series(drops.sum(1)/d['Q'].shape[1]*24,index=ids)
    return M,Q,med,lpd
G={h:grid(h) for h in D}
FA={}
for h in D:
    P=HT[HT.house==h]; FA[h]=pd.Series(np.exp(P.lprice+P.p24).values,index=pd.MultiIndex.from_arrays([P.t,P.item]))
for bx,sy in ((114,117),(111,117),(117,114),(117,111)):
    Mx,Qx,medx,_=G[bx]; My,Qy,medy,lpdy=G[sy]; d,it=D[sy]
    Hs=[t for t in Mx.index if t>=SPLIT and t in My.index]
    common=[i for i in Mx.columns if i in set(My.columns)]
    Mx=Mx.loc[Hs,common]; Mya=My.loc[Hs,common]; Qya=Qy.loc[Hs,common]; mx=medx.loc[Hs,common]; my=medy.loc[Hs,common]
    tgt=Mya-1; m=(tgt*(1-trade.CUT[sy])-Mx)/Mx
    op=(m>=.10)&(Qya>=5)&my.notna()&mx.notna()
    new=op&~op.shift(1,fill_value=False)
    col={int(x):k for k,x in enumerate(d['ids'])}; hix={int(x):k for k,x in enumerate(d['H'])}
    ag,dis=[],[]
    for t,iid in zip(*np.nonzero(new.values)):
        T=Hs[t]; I=common[iid]; meta=it.get(int(I),{})
        if meta.get('item_class') in ('Armor','Weapon') or lpdy[I]<20: continue
        buy=Mx.iat[t,iid]; target=tgt.iat[t,iid]; vend=float(meta.get('sell_price') or 0)
        r=trade.pnl_of(sy,d['MIN'],d['Q'],col[int(I)],hix[int(T)],buy,target,vend)
        if not r: continue
        r['low']=buy
        f=FA[sy].get((T,I))
        if f is None or np.isnan(f): continue
        en=(f*(1-trade.CUT[sy])-trade.DEPF[sy]*vend-buy)/buy
        (ag if en>=.05 else dis).append(r)
    trade.summ(ag,f'{bx}->{sy} engine agrees'); trade.summ(dis,f'{bx}->{sy} engine disagrees')
