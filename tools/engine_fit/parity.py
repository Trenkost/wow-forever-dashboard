import sys, time, math, numpy as np, pandas as pd, lightgbm as lgb
sys.path.insert(0,'/home/user/engine'); sys.path.insert(0,'/home/user/wow-forever-dashboard/collector')
import load, engine
T0 = 20792*24 + 13   # Dec 5 13:00 UTC
hist = {0: {}}; items = {}; vendor = {}
for hid in (114,111,117):
    d = load.load(hid); it = load.items(hid)
    H = d['H']; j1 = int(np.searchsorted(H, T0)); j0 = max(0, j1-300)
    for i, iid in enumerate(d['ids']):
        pts = [[int(H[j]), int(d['MIN'][i,j]), int(d['P10'][i,j]), int(d['Q'][i,j]), int(d['P10'][i,j])] for j in range(j0, j1+1) if not np.isnan(d['MIN'][i,j])]
        if pts: hist[0].setdefault(str(iid), {})[str(hid)] = {'h': pts}
        m = it.get(int(iid), {})
        items[str(iid)] = [m.get('name',''), m.get('quality',''), m.get('item_class',''), m.get('item_subclass',''), '', int(m.get('item_level') or 0)]
        if m.get('sell_price'): vendor[str(iid)] = int(m['sell_price'])
t=time.time()
out = engine.build(hist, 1, [(114,'Horde'),(111,'Alliance'),(117,'Blackwater')], T0, items, vendor, {'Horde':.05,'Alliance':.05,'Blackwater':.15})
print('build secs', round(time.time()-t,1), 'items', len(out['items']), 'buys', {k: len(v) for k,v in out['buys'].items()})
HT = pd.read_pickle('/home/user/engine/hourly_test.pkl'); HT = HT[HT.t == T0]
feats = out['features']
m24 = lgb.Booster(model_file='/home/user/engine/final_p_72.txt')
HT = HT.assign(p24=m24.predict(HT[feats]))
diffs = []
for r in HT.itertuples():
    rec = out['items'].get(str(r.item), {}).get(str(r.house))
    if rec: diffs.append((r.p24, rec[6]))
a = np.array(diffs); print('n', len(a), 'corr', np.corrcoef(a[:,0], a[:,1])[0,1], 'median abs diff', np.median(np.abs(a[:,0]-a[:,1])), 'p95', np.percentile(np.abs(a[:,0]-a[:,1]),95))
