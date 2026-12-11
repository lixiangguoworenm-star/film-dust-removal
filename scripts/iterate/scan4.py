"""Whole-image scan of the current result (no zone gate).  python scan4.py WK BASE.npy OUT.pkl
Bright localised marks at 7 scales, z-scored against the local (robust) band energy. For every component it stores
the local fine/coarse band sigma and brightness so a second step can tell 'grain-only surroundings' from texture."""
import sys, os, pickle, time, numpy as np, cv2
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from film_formats import detect_values
from multiprocessing import Pool
CODE=os.path.join(os.path.dirname(os.path.abspath(__file__)),'..'); sys.path.insert(0, CODE)
import det
TS, HALO = 1536, 192
P = dict(zF=(4.5, 2.5), zM=(4.5, 2.5), zC=(4.8, 2.8), lF=(4.8, 3.0), lM=(4.8, 3.0), zL=(4.8, 2.8), zX=(5.0, 3.0))
_g = {}
def G(x, s): return cv2.GaussianBlur(x, (0, 0), s, borderType=cv2.BORDER_REFLECT)
def seven_scales(J):
    """全幅四档搜查与导入示意共用相同的七尺度响应。"""
    R = det.responses2(J)
    m3 = J.mean(2)
    cL = G(m3, 4.0) - G(m3, 16.0); sL = det.robust_sigma_map(cL, 129); R['zL'] = cL / sL
    cX = G(m3, 8.0) - G(m3, 32.0); sX = det.robust_sigma_map(cX, 257); R['zX'] = cX / sX
    return R, m3, sL, sX

def component_mask(R):
    kinds = {k: det.hysteresis(R[k] > hi, R[k] > lo) for k, (hi, lo) in P.items()}
    mask = np.zeros_like(kinds['zF'])
    for kind in kinds.values():
        mask |= kind
    return mask, kinds

def init():
    WK, BASE = sys.argv[1:3]
    _g['st'] = np.load(BASE, mmap_mode='r'); _g['gate'] = np.load(WK + "/gate_full.npy", mmap_mode='r'); _g['top4'] = np.load(WK + "/gate_top4.npy"); cv2.setNumThreads(1)
def work(t):
    tx, ty = t; st = _g['st']; H, W = st.shape[:2]
    cw, ch = min(TS, W - tx), min(TS, H - ty)
    x0, y0 = max(0, tx - HALO), max(0, ty - HALO); x1, y1 = min(W, tx + TS + HALO), min(H, ty + TS + HALO)
    cs = (slice(ty - y0, ty - y0 + ch), slice(tx - x0, tx - x0 + cw))
    J = detect_values(np.asarray(st[y0:y1, x0:x1]).astype(np.float32) / 65535.0)
    if os.environ.get('POL') == '-1': J = 1.0 - J
    gate = np.asarray(_g['gate'][y0:y1, x0:x1]) > 0
    R, m3, sL, sX = seven_scales(J)
    cF = m3 - G(m3, 2.0); s65 = det.robust_sigma_map(cF, 65); s25 = det.robust_sigma_map(cF, 25)
    cM = G(m3, 1.0) - G(m3, 5.0); sM = det.robust_sigma_map(cM, 65)
    Lb = G(m3, 8.0)
    m, kinds = component_mask(R)
    # grain table samples (pure-grain zones only)
    ge = cv2.erode(gate.astype(np.uint8), np.ones((33, 33), np.uint8)) > 0
    sub = np.zeros_like(ge); sub[8::16, 8::16] = True; sub &= ge; sub[:cs[0].start] = False; sub[cs[0].stop:] = False; sub[:, :cs[1].start] = False; sub[:, cs[1].stop:] = False
    samp = np.stack([Lb[sub], s65[sub], sM[sub], sL[sub], sX[sub]], 1).astype(np.float32) if sub.any() else np.zeros((0, 5), np.float32)
    n, lab, stt, cen = cv2.connectedComponentsWithStats(m.astype(np.uint8), connectivity=8)
    out = []
    Jb = G(J, 6.0)
    for i in range(1, n):
        x, y, w, h, a = stt[i]; cx, cy = cen[i]
        if not (cs[1].start <= cx < cs[1].stop and cs[0].start <= cy < cs[0].stop): continue
        sl = (slice(y, y + h), slice(x, x + w)); sub_ = lab[sl] == i
        ys_, xs_ = np.nonzero(sub_); icx, icy = int(round(cx)), int(round(cy))
        # local sigma: minimum over a small ring of sample points so a neighbouring edge on one side does not spoil it
        pts = [(icy, icx)] + [(int(np.clip(icy + dy, 0, J.shape[0] - 1)), int(np.clip(icx + dx, 0, J.shape[1] - 1))) for dy, dx in ((-10, 0), (10, 0), (0, -10), (0, 10))]
        d = dict(x=icx + x0, y=icy + y0, bx=int(x) + x0, by=int(y) + y0, bw=int(w), bh=int(h), area=int(a),
                 gate=float(gate[sl][sub_].mean()), top=bool(_g['top4'][min((icy + y0) // 4, _g['top4'].shape[0] - 1), min((icx + x0) // 4, _g['top4'].shape[1] - 1)]),
                 Lb=float(Lb[icy, icx]), s65=float(s65[icy, icx]), s25=float(s25[icy, icx]), s25n=[float(s25[p]) for p in pts], sM=float(sM[icy, icx]), sL=float(sL[icy, icx]), sX=float(sX[icy, icx]),
                 kinds=''.join(k[1] if k[0] == 'z' else k[1].lower() for k, v in kinds.items() if v[sl][sub_].any()),
                 exc=[float((J[sl][sub_][:, c] - Jb[sl][sub_][:, c]).mean()) for c in range(3)], peak=float(J[sl][sub_].max()))
        for k in P: d[k] = float(R[k][sl][sub_].max())
        if a <= 8000: d['py'] = (ys_ + y + y0).astype(np.int32); d['px'] = (xs_ + x + x0).astype(np.int32)
        out.append(d)
    return out, samp
if __name__ == "__main__":
    WK, BASE, OUT = sys.argv[1:4]
    st = np.load(BASE, mmap_mode='r'); H, W = st.shape[:2]
    tiles = [(tx, ty) for ty in range(0, H, TS) for tx in range(0, W, TS)]
    if len(sys.argv) > 4: tiles = [tuple(map(int, s.split(':'))) for s in sys.argv[4:]]
    t0 = time.time(); allc = []; samps = []
    with Pool(4, initializer=init) as pool:
        for r, s in pool.imap_unordered(work, tiles): allc += r; samps.append(s)
    samp = np.concatenate(samps) if samps else np.zeros((0, 5), np.float32)
    pickle.dump(dict(comps=allc, samp=samp), open(OUT, "wb"))
    print(os.path.basename(WK), "comps", len(allc), "gate samples", len(samp), "t", round(time.time() - t0, 1))
