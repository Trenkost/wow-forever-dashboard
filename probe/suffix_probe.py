"""One-off probe 2: Umbral suffix names per bonus id."""
import collections, json, sys
sys.path.insert(0, "collector")
from collect import http_get
B = "https://umbralmarket.com/api/forever/v1"
m, seen = {}, collections.Counter()
for iid in [8212, 8215, 865, 2072, 15213, 9877]:
    try:
        body, _ = http_get(f"{B}/item/{iid}?region=us", retries=1, timeout=30)
    except Exception as e:
        print(iid, "ERR", e); continue
    d = json.loads(body)
    print(iid, "top keys", list(d.keys()), "item", d.get("item"), "region", d.get("region"))
    pr = d.get("prices") or []
    if pr: print(" price row keys", list(pr[0].keys()))
    for k, v in d.items():
        if k not in ("prices", "item"): print(" ", k, json.dumps(v)[:600])
    for p in pr:
        m.setdefault(p.get("bkey"), p.get("sfx"))
        seen[(p.get("set"), p.get("faction"), p.get("house"))] += 1
print("houses", seen)
print("MAP", json.dumps(dict(sorted(m.items(), key=lambda kv: str(kv[0])))))
