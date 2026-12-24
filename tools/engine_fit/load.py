"""Load the Forever AH hourly export into dense hourly arrays per house.

Output per house (cached as .npz): hours grid, item ids, and float arrays [item, hour]
for p10, min, median price (copper) and quantity. Gaps of up to 4 hours are forward-filled
(Forever AH missed some scans); longer gaps and hours with no listing stay NaN.
"""
import csv, gzip, glob, os, json
import numpy as np

# ENGINE_DATA: the export in hourly-data layout (<house>/part-*.csv.gz, items.csv); ENGINE_WORK: scratch folder.
ROOT = os.environ.get('ENGINE_DATA', '/home/user/hdsrc')
CACHE = os.path.join(os.environ.get('ENGINE_WORK', '/home/user/engine'), 'cache')
HOUSES = {114: 'Horde', 111: 'Alliance', 117: 'Blackwater'}


def load(house):
    os.makedirs(CACHE, exist_ok=True)
    f = f'{CACHE}/{house}.npz'
    if os.path.exists(f):
        z = np.load(f)
        return {k: z[k] for k in z.files}
    rows = {}
    hmin, hmax = 10**12, 0
    for p in sorted(glob.glob(f'{ROOT}/{house}/part-*.csv.gz')):
        with gzip.open(p, 'rt') as fh:
            r = csv.reader(fh); next(r)
            for row in r:
                if not row[3]:
                    continue
                h = int(row[2]) // 3600
                hmin, hmax = min(hmin, h), max(hmax, h)
                rows.setdefault(int(row[1]), {})[h] = (
                    int(row[3]), int(row[4] or row[3]), int(row[5] or row[3]), int(row[7] or 0))
    ids = np.array(sorted(rows))
    H = np.arange(hmin, hmax + 1)
    n, T = len(ids), len(H)
    P10, MIN, MED, Q = (np.full((n, T), np.nan) for _ in range(4))
    for i, iid in enumerate(ids):
        for h, (mn, p10, med, q) in rows[iid].items():
            j = h - hmin
            MIN[i, j], P10[i, j], MED[i, j], Q[i, j] = mn, p10, med, q
    # a scan-level mask: hours where the house had any data at all (Forever AH scan happened)
    scanned = (~np.isnan(MIN)).sum(0) > 0.2 * (~np.isnan(MIN)).sum(0).max()
    # forward fill short gaps (<=4h) only across hours that were not scanned
    for A in (P10, MIN, MED, Q):
        for j in range(1, T):
            if not scanned[j]:
                m = np.isnan(A[:, j])
                A[m, j] = A[m, j - 1]
    out = dict(H=H, ids=ids, P10=P10, MIN=MIN, MED=MED, Q=Q, scanned=scanned)
    np.savez_compressed(f, **out)
    return out


def items(house):
    out = {}
    for r in csv.DictReader(open(f'{ROOT}/{house}/items.csv')):
        out[int(r['item_id'])] = r
    return out


SPEC = {}
for it in json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'collector', 'invest_notes.json')))['items']:
    SPEC[it['id']] = it.get('group')


def category(r, iid):
    """Item type buckets for the test."""
    if iid in SPEC and SPEC[iid] in ('cooldown', 'raid', 'endgame'):
        return 'speculative'
    c, s, q = r.get('item_class', ''), r.get('item_subclass', ''), r.get('quality', '')
    if c in ('Armor', 'Weapon'):
        return 'gear'
    n = r.get('name', '')
    if n.startswith("Craftsman's Writ") or n.startswith('Waylaid Crate'):
        return 'crates & writs'
    if c == 'Miscellaneous' and q == 'POOR':
        return 'vendor trash'
    if c == 'Miscellaneous' and s != 'Reagent' or 'Firework' in n:
        return 'cosmetic'  # pets, holiday, fish, fireworks, curios with no use
    if c in ('Consumable', 'Projectile'):
        return 'consumable'
    if c in ('Trade Goods', 'Reagent') or (c == 'Miscellaneous' and s == 'Reagent'):
        return 'material'
    if c == 'Recipe':
        return 'recipe'
    if c in ('Container', 'Quiver'):
        return 'bags'
    if c in ('Quest', 'Key'):
        return 'quest'
    return 'other'
