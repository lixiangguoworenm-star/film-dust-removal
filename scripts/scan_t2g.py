"""Candidates outside the smooth-zone gate + the 'review' comps from scan_gate.  python scan_t2g.py WK STAGE"""
import sys, os, pickle, numpy as np, cv2
from multiprocessing import Pool
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import nf, det
from film_formats import detect_values
WK, STAGE = sys.argv[1], sys.argv[2]; TS, HALO = 1536, 192; _g = {}
def init(): _g['st'] = np.load(STAGE, mmap_mode='r'); _g['gf'] = np.load(WK + "/gate_full.npy", mmap_mode='r'); cv2.setNumThreads(1)
def work(t):
    tx, ty = t; st = _g['st']; H, W = st.shape[:2]; cw, ch = min(TS, W - tx), min(TS, H - ty)
    x0, y0 = max(0, tx - HALO), max(0, ty - HALO); x1, y1 = min(W, tx + TS + HALO), min(H, ty + TS + HALO)
    gate = np.asarray(_g['gf'][y0:y1, x0:x1]) > 0
    cs = (slice(ty - y0, ty - y0 + ch), slice(tx - x0, tx - x0 + cw))
    if gate[cs].all(): return []
    I = detect_values(np.asarray(st[y0:y1, x0:x1]).astype(np.float32) / 65535.0)
    lab, F = det.tier2_candidates(I); out = []
    for f in F:
        if not (cs[1].start <= f['x'] < cs[1].stop and cs[0].start <= f['y'] < cs[0].stop) or gate[f['y'], f['x']]: continue
        ys, xs = np.nonzero(lab[f['by']:f['by']+f['bh'], f['bx']:f['bx']+f['bw']] == f['lab'])
        f['py'] = (ys + f['by'] + y0).astype(np.int32); f['px'] = (xs + f['bx'] + x0).astype(np.int32)
        f['x'] += x0; f['y'] += y0; f['bx'] += x0; f['by'] += y0; f['kind'] = 'a'; out.append(f)
    return out
if __name__ == "__main__":
    st = np.load(STAGE, mmap_mode='r'); H, W = st.shape[:2]
    with Pool(max(1, int(os.environ.get('DUST_WORKERS', '6'))), initializer=init) as pool:
        from station_progress import emit
        tiles = [(tx,ty) for ty in range(0,H,TS) for tx in range(0,W,TS)]
        A = []
        for done, found in enumerate(pool.imap_unordered(work,tiles),1):
            A.extend(found)
            emit('检测纹理区',50+10*done/len(tiles),done,len(tiles),'纹理区单遍')
    G = [c for c in pickle.load(open(WK + "/smooth_comps.pkl", "rb")) if c.get('review')]
    for c in G: c['kind'] = 'g'
    zm = np.array([c['zmin'] for c in A]); al = np.array([c['alpha'] for c in A]); sh = np.array([c['sharp'] for c in A])
    print("outside-gate candidates", len(A), "| zmin>=5:", int((zm >= 5).sum()), "| zmin>=6:", int((zm >= 6).sum()), "| sharp>=.42&zm<5:", int(((sh >= .42) & (zm < 5)).sum()))
    gz = np.array([c['zmin'] for c in G]); print("gate review comps", len(G), "| zF>=5:", int((gz >= 5).sum()), "| zF>=7:", int((gz >= 7).sum()))
    pickle.dump(dict(A=A, G=G), open(WK + "/cands.pkl", "wb"))
