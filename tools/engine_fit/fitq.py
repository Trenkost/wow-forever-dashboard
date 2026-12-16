import numpy as np, pandas as pd, lightgbm as lgb, sys
from fit_feats import FEATS
FEATS = [f for f in FEATS if not f.startswith('u_') and f != 'spread']
D = pd.read_pickle('/home/user/engine/table.pkl'); SPLIT = 20788*24
for h in (24, 72):
    y=f'y{h}'; d=D.dropna(subset=[y]); tr=d[d.t+h<=SPLIT]
    for a in (0.2, 0.8):
        p=dict(objective='quantile',alpha=a,learning_rate=0.05,num_leaves=63,min_data_in_leaf=500,feature_fraction=0.8,bagging_fraction=0.7,bagging_freq=1,verbose=-1,num_threads=4)
        m=lgb.train(p,lgb.Dataset(tr[FEATS],tr[y].clip(-3,3),categorical_feature=['cat_code','house_code']),400)
        m.save_model(f'/home/user/engine/model_q{int(a*100)}_y{h}.txt')
        te=d[d.t>=SPLIT]; pr=m.predict(te[FEATS]); print(h,a,'coverage below',round(float(np.mean(te[y].clip(-3,3)<pr)),3))
HT = pd.read_pickle('/home/user/engine/hourly_test.pkl')
out = HT[['t','item','house','lprice','lmin','cat']].copy()
for h in (24,72):
    out[f'p{h}'] = lgb.Booster(model_file=f'/home/user/engine/model_y{h}_nospread.txt').predict(HT[FEATS])
    for a in (20,80): out[f'q{a}_{h}'] = lgb.Booster(model_file=f'/home/user/engine/model_q{a}_y{h}.txt').predict(HT[FEATS])
out.to_pickle('/home/user/engine/hourly_pred2.pkl')
