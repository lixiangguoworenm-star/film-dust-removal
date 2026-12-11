"""Turn QA findings into repair masks / review candidates.
python fix_findings.py WK STAGE.npy QA_DIR workflow_output.json ROUND
 - sky findings  -> mask_fix<ROUND>_sky.npy  (aggressive local detection around each reported point)
 - other findings-> fix<ROUND>_cands.pkl     (components near each point, to be reviewed before repair)"""
import sys, os, json, pickle, numpy as np, cv2
CODE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, CODE)
import nf, det
from film_formats import detect_values
WK, STAGE, QA, OUTJ, RND = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5]
st = np.load(STAGE, mmap_mode='r'); H, W = st.shape[:2]
sv = np.load(WK + "/skyvalid.npy", mmap_mode='r')
tiles = {t['id']: t for t in json.load(open(QA + "/tiles.json"))["tiles"]}
for t in json.load(open(QA + "/people.json")): tiles[t['id']] = t
res = json.load(open(OUTJ))["result"]
F = []
for r in res:
    for item in r["f"].split(";"):
        p = item.split(",")
        if len(p) != 5 or p[0] not in tiles: continue
        t = tiles[p[0]]
        x, y = int(p[1]), int(p[2])
        if not (-20 <= x <= t['w'] + 20 and -20 <= y <= t['h'] + 20): continue
        F.append(dict(tile=p[0], X=int(np.clip(t['x'] + x, 0, W - 1)), Y=int(np.clip(t['y'] + y, 0, H - 1)), kind=p[3], conf=int(p[4]), src=r["kind"]))
print("raw findings", len(F), {k: sum(f['src'] == k for f in F) for k in ('sky', 'scene', 'people')}, "by kind", {k: sum(f['kind'] == k for f in F) for k in ('speck', 'line', 'hair', 'cluster', 'blob', 'dark', 'damage')})
# dedupe (same spot reported from overlapping tiles / both sweeps)
F.sort(key=lambda f: -f['conf']); keep = []
for f in F:
    if any(abs(f['X'] - g['X']) <= 30 and abs(f['Y'] - g['Y']) <= 30 for g in keep): continue
    keep.append(f)
F = keep
for f in F:
    ya, yb, xa, xb = max(0, f['Y'] - 12), min(H, f['Y'] + 13), max(0, f['X'] - 12), min(W, f['X'] + 13)
    f['sky'] = bool((np.asarray(sv[ya:yb, xa:xb]) > 0).mean() >= 0.5)
print("deduped", len(F), "sky", sum(f['sky'] for f in F), "non-sky", sum(not f['sky'] for f in F), "damage", sum(f['kind'] == 'damage' for f in F))
P_LOW = dict(F=(3.6, 2.1), M=(3.4, 2.0), C=(3.8, 2.3), lF=(3.8, 2.5), lM=(3.6, 2.4), zh=4.5)
PAD = 160; RAD_SKY = 48; RAD_GEN = 40
mfix = np.lib.format.open_memmap(WK + f"/mask_fix{RND}_sky.npy", mode='w+', dtype=np.uint8, shape=(H, W)); mfix[:] = 0
k2 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
cands = []; nsky_hit = 0; nsky_miss = []
for f in F:
    if f['kind'] == 'damage': continue
    x0, y0 = max(0, f['X'] - PAD), max(0, f['Y'] - PAD); x1, y1 = min(W, f['X'] + PAD), min(H, f['Y'] + PAD)
    J = detect_values(np.asarray(st[y0:y1, x0:x1]).astype(np.float32) / 65535.0)
    yy, xx = np.mgrid[y0:y1, x0:x1]
    if f['sky']:
        V = np.asarray(sv[y0:y1, x0:x1]) > 0
        R = det.responses2m(J, V.astype(np.float32))
        M = det.sky_masks(R, P_LOW)
        m = np.zeros(J.shape[:2], bool)
        for v in M.values(): m |= v
        if f['kind'] in ('dark', 'blob'):
            for kk, (hi, lo) in (("zF", (4.0, 2.3)), ("zM", (4.0, 2.3)), ("zC", (4.5, 2.6))):
                m |= det.hysteresis(-R[kk] > hi, -R[kk] > lo)
        m &= V
        disk = (xx - f['X']) ** 2 + (yy - f['Y']) ** 2 <= RAD_SKY ** 2
        n, lab = cv2.connectedComponents(m.astype(np.uint8), connectivity=8)
        ids = np.unique(lab[disk & m]); ids = ids[ids > 0]
        sel = np.isin(lab, ids)
        if sel.any():
            sel = (cv2.dilate(sel.astype(np.uint8), k2) > 0) & V
            mfix[y0:y1, x0:x1] |= sel.astype(np.uint8); nsky_hit += 1
        else:
            nsky_miss.append((f['X'], f['Y'], f['kind'], f['conf'], f['tile']))
    else:
        hp = det.highpass(J, 2.0); sig = det.robust_sigma_map(hp, 65); z = hp / sig; zmin = z.min(2)
        m = det.hysteresis(zmin > 3.0, zmin > 1.3)
        R = det.responses2(J)
        m |= det.hysteresis(R['lF'] > 4.5, R['lF'] > 2.8) | det.hysteresis(R['zF'] > 4.5, R['zF'] > 2.5)
        disk = (xx - f['X']) ** 2 + (yy - f['Y']) ** 2 <= RAD_GEN ** 2
        n, lab, stt, cen = cv2.connectedComponentsWithStats(m.astype(np.uint8), connectivity=8)
        ids = np.unique(lab[disk & m]); ids = ids[ids > 0]
        for i in ids:
            x, y, w, h, a = stt[i]
            if a > 1500: continue
            sub = lab[y:y + h, x:x + w] == i
            ys, xs = np.nonzero(sub)
            zz = np.where(sub, zmin[y:y + h, x:x + w], -1e9); py, px = np.unravel_index(np.argmax(zz), zz.shape)
            cands.append(dict(x=int(px + x) + x0, y=int(py + y) + y0, bx=int(x) + x0, by=int(y) + y0, bw=int(w), bh=int(h), area=int(a),
                              py=(ys + y + y0).astype(np.int32), px=(xs + x + x0).astype(np.int32), zmin=float(zz.max()),
                              zF=float(R['zF'][y:y + h, x:x + w][sub].max()), fX=f['X'], fY=f['Y'], kind=f['kind'], conf=f['conf'], tile=f['tile'], src=f['src']))
mfix.flush()
# dedupe candidate components (same component reached from two findings)
seen = set(); uc = []
for c in cands:
    key = (c['bx'], c['by'], c['bw'], c['bh'], c['area'])
    if key in seen: continue
    seen.add(key); uc.append(c)
for i, c in enumerate(uc): c['id'] = i
pickle.dump(dict(findings=F, cands=uc, sky_miss=nsky_miss), open(WK + f"/fix{RND}.pkl", "wb"))
print("sky findings with a detected mark:", nsky_hit, "| without:", len(nsky_miss), "| sky fix mask px:", int(np.asarray(mfix).sum()))
print("non-sky candidate components:", len(uc))
print("damage reports:", [(f['tile'], f['X'], f['Y'], f['conf']) for f in F if f['kind'] == 'damage'])
print("sky misses (first 30):", nsky_miss[:30])
