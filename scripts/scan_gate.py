"""Smooth-zone pass: sky-grade detection inside pure-grain zones outside the sky (puddle, flat water, flat walls).
The gate is computed on a morphologically opened image so that the dust itself cannot break the gate."""
import sys, os, pickle, time, numpy as np, cv2
from multiprocessing import Pool
CODE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, CODE)
import nf, det, rep
from film_formats import detect_values
from station_progress import emit
WK, STAGE = sys.argv[1], sys.argv[2]
THR = float(sys.argv[3]) if len(sys.argv) > 3 else 1.35
YMIN = float(os.environ.get("NF_YMIN", 0.40))
TS, HALO = 1536, 192
P = dict(F=(4.0, 2.3), M=(3.8, 2.2), lF=(4.2, 2.7), lM=(4.0, 2.6), zh=5.0)
_g = {}
def up(z, f, x0, y0, x1, y1):
    ys = (np.arange(y0, y1) // f).clip(0, z.shape[0] - 1); xs = (np.arange(x0, x1) // f).clip(0, z.shape[1] - 1)
    return z[np.ix_(ys, xs)]
def build_gate():
    st = np.load(STAGE, mmap_mode='r'); H, W = st.shape[:2]; F = 4; h4, w4 = H // F, W // F
    if min(h4,w4)==0:
        shape=(max(1,h4),max(1,w4)); empty=np.zeros(shape,bool)
        np.save(WK+'/gate_smooth4.npy',empty); np.save(WK+'/gate_top4.npy',empty); np.save(WK+'/Y4.npy',empty.astype(np.float32))
        return empty
    R7 = np.zeros((h4, w4), np.float32); Y4 = np.zeros((h4, w4), np.float32); band = 256; pad = 64
    for y0 in range(0, H, band):
        ya, yb = max(0, y0 - pad), min(H, y0 + band + pad)
        m = detect_values(np.asarray(st[ya:yb]).astype(np.float32) / 65535.0).mean(2)
        ys = slice(y0 - ya, min(y0 + band, H) - ya); hh = ((min(y0 + band, H) - y0) // F) * F
        dn = lambda a: a[ys][:hh, :w4 * F].reshape(hh // F, F, w4, F).mean((1, 3))
        R7[y0 // F:y0 // F + hh // F] = dn(det.grain_ratio(m, 7)); Y4[y0 // F:y0 // F + hh // F] = dn(m)
    hh4 = (H // F)
    ok = Y4 > YMIN
    if not ok.any():
        np.save(WK+'/gate_smooth4.npy',ok); np.save(WK+'/gate_top4.npy',ok); np.save(WK+'/Y4.npy',Y4)
        return ok
    rho0 = float(os.environ.get("NF_RHO0", 0)) or float(np.percentile(R7[ok], 15))
    rel7 = R7 / max(rho0,1e-6)
    print("rho0:", round(rho0, 4), "rel pct 10/30/50/70/90:", np.percentile(rel7[ok], [10, 30, 50, 70, 90]).round(2))
    g = (rel7 < THR) & ok
    n, lab, stt, _ = cv2.connectedComponentsWithStats((~g).astype(np.uint8), connectivity=4)
    filled = 0
    for i in range(1, n):
        x, y, w, h, a = stt[i]
        if a > 300 or x == 0 or y == 0 or x + w >= w4 or y + h >= h4: continue
        xa_, ya_, xb_, yb_ = max(0, x - 16), max(0, y - 16), min(w4, x + w + 16), min(h4, y + h + 16)
        gl = g[ya_:yb_, xa_:xb_]
        if gl.sum() < 0.5 * gl.size: continue
        ref = float(np.median(Y4[ya_:yb_, xa_:xb_][gl]))
        hole = lab[y:y + h, x:x + w] == i
        if float(Y4[y:y + h, x:x + w][hole].min()) < ref - 0.02: continue
        g[y:y + h, x:x + w] |= hole; filled += 1
    g = cv2.erode(g.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    n, lab = cv2.connectedComponents(g.astype(np.uint8), connectivity=8)
    top = np.unique(lab[0:3, :]); top = top[top > 0]
    np.save(WK + "/gate_smooth4.npy", g); np.save(WK + "/gate_top4.npy", np.isin(lab, top)); np.save(WK + "/Y4.npy", Y4)
    print("holes filled:", filled, "| gate frac", round(float(g.mean()), 3), "| top-connected frac", round(float(np.isin(lab, top).mean()), 3))
    return g
def init():
    _g['st'] = np.load(STAGE, mmap_mode='r'); _g['gate4'] = np.load(WK + "/gate_smooth4.npy"); _g['top4'] = np.load(WK + "/gate_top4.npy"); cv2.setNumThreads(1)
def work(t):
    tx, ty = t; st = _g['st']; H, W = st.shape[:2]
    cw, ch = min(TS, W - tx), min(TS, H - ty)
    x0, y0 = max(0, tx - HALO), max(0, ty - HALO); x1, y1 = min(W, tx + TS + HALO), min(H, ty + TS + HALO)
    cs = (slice(ty - y0, ty - y0 + ch), slice(tx - x0, tx - x0 + cw))
    gate = up(_g['gate4'], 4, x0, y0, x1, y1); top = up(_g['top4'], 4, x0, y0, x1, y1)
    if not gate[cs].any(): return (t, None, None, [], [0, 0, 0, 0])
    J = detect_values(np.asarray(st[y0:y1, x0:x1]).astype(np.float32) / 65535.0)
    Vf = gate.astype(np.float32)
    k2 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)); k5 = np.ones((5, 5), np.uint8)
    gate_in = cv2.erode(gate.astype(np.uint8), k5) > 0            # components must stay >= 2 px inside the gate
    mask = np.zeros(J.shape[:2], bool); Jc = J; comps = []; stats = [0, 0, 0, 0]
    for it in range(3):
        # 每个瓦片每遍仅向父进程管道播报一次，不在候选循环写文件。
        emit('检测',12,detail=f'区块 ({tx},{ty}) 第 {it+1} 遍')
        R = det.responses2m(Jc, Vf)
        kinds = {}
        for k in ("F", "M"):
            kinds[k] = det.hysteresis(R["z" + k] > P[k][0], R["z" + k] > P[k][1])
        for k in ("lF", "lM"):
            kinds[k] = det.hysteresis(R[k] > P[k][0], R[k] > P[k][1])
        kinds["zh"] = (R["zh"] > P["zh"]) & top
        m = np.zeros(J.shape[:2], bool)
        for v in kinds.values(): m |= v
        m &= gate & ~mask
        n, lab, stt, cen = cv2.connectedComponentsWithStats(m.astype(np.uint8), connectivity=8)
        acc = np.zeros(J.shape[:2], bool)
        hp = J - det.nblur(J, Vf, 2.5)
        for i in range(1, n):
            x, y, w, h, a = stt[i]
            sub = lab[y:y + h, x:x + w] == i
            if not gate_in[y:y + h, x:x + w][sub].all(): stats[1] += 1; continue          # touches the gate boundary -> may be real structure
            L = max(w, h); linelike = (L >= 8) and (L / max(1.0, a / L) >= 3.0)
            cyi, cxi = int(cen[i][1]), int(cen[i][0])
            if linelike and w > 2.5 * h and not top[cyi, cxi]: stats[2] += 1; continue      # near-horizontal streak outside the sky: may be a real ripple
            zf_ = float(R['zF'][y:y + h, x:x + w][sub].max())
            big = (L > 40 or a > 250) and not (w > 6 * h and top[cyi, cxi])
            if big or (linelike and zf_ < 3.5):                                              # long / large / soft lines: send to review instead
                cx, cy = cen[i]
                if cs[1].start <= cx < cs[1].stop and cs[0].start <= cy < cs[0].stop and it == 0:
                    ys_, xs_ = np.nonzero(sub)
                    comps.append(dict(review=True, x=int(round(cx)) + x0, y=int(round(cy)) + y0, bx=int(x) + x0, by=int(y) + y0, bw=int(w), bh=int(h), area=int(a), py=(ys_ + y + y0).astype(np.int32), px=(xs_ + x + x0).astype(np.int32), zmin=zf_))
                stats[1] += 1; continue
            zf = float(R['zF'][y:y + h, x:x + w][sub].max()); zm = float(R['zM'][y:y + h, x:x + w][sub].max())
            shift = 0.0
            if not linelike and max(zf, zm) >= 6.0 and L <= 9:
                ya_, yb_, xa_, xb_ = max(0, y - 3), min(J.shape[0], y + h + 3), max(0, x - 3), min(J.shape[1], x + w + 3)
                reg = cv2.dilate((lab[ya_:yb_, xa_:xb_] == i).astype(np.uint8), k5) > 0
                yy, xx = np.mgrid[ya_:yb_, xa_:xb_]
                cents = []
                for c in (0, 2):
                    wgt = np.where(reg, np.maximum(hp[ya_:yb_, xa_:xb_, c], 0), 0)
                    s = wgt.sum()
                    cents.append((float((wgt * xx).sum() / s), float((wgt * yy).sum() / s)) if s > 1e-6 else None)
                if cents[0] and cents[1]: shift = float(np.hypot(cents[0][0] - cents[1][0], cents[0][1] - cents[1][1]))
                if shift > 0.8: stats[2] += 1; continue                                       # colour fringe -> real glint
            acc[y:y + h, x:x + w] |= sub; stats[0] += 1
            cx, cy = cen[i]
            if cs[1].start <= cx < cs[1].stop and cs[0].start <= cy < cs[0].stop:
                comps.append(dict(review=False, x=int(round(cx)) + x0, y=int(round(cy)) + y0, bw=int(w), bh=int(h), area=int(a), zF=zf, zM=zm, line=bool(linelike), shift=shift, it=it))
        if not acc.any(): break
        acc = (cv2.dilate(acc.astype(np.uint8), k2) > 0) & gate
        mask |= acc
        Jc = rep.repair(J, mask, src_valid=gate)
    stats[3] = int(mask[cs].sum())
    return (t, np.packbits(mask[cs]), np.packbits(gate[cs]), comps, stats)
if __name__ == "__main__":
    st = np.load(STAGE, mmap_mode='r'); H, W = st.shape[:2]
    emit('找纯颗粒区',5)
    g4 = build_gate(); print("gate frac of image (1/4 map):", float(g4.mean()))
    mo = np.lib.format.open_memmap(WK + "/mask_smooth.npy", mode='w+', dtype=np.uint8, shape=(H, W)); mo[:] = 0
    gf = np.lib.format.open_memmap(WK + "/gate_full.npy", mode='w+', dtype=np.uint8, shape=(H, W)); gf[:] = 0
    tiles = [(tx, ty) for ty in range(0, H, TS) for tx in range(0, W, TS)]
    t0 = time.time(); allc = []; tot = np.zeros(4, np.int64)
    with Pool(max(1, int(os.environ.get('DUST_WORKERS', '6'))), initializer=init) as pool:
        for done, (t, pm, pg, comps, stats) in enumerate(pool.imap_unordered(work, tiles),1):
            emit('检测',12+38*done/len(tiles),done,len(tiles),f'已完成 {done}/{len(tiles)} 个区块')
            tot += np.array(stats)
            if pm is None: continue
            tx, ty = t; cw, ch = min(TS, W - tx), min(TS, H - ty)
            mo[ty:ty+ch, tx:tx+cw] = np.unpackbits(pm)[:cw*ch].reshape(ch, cw); gf[ty:ty+ch, tx:tx+cw] = np.unpackbits(pg)[:cw*ch].reshape(ch, cw)
            allc += comps
    mo.flush(); gf.flush(); pickle.dump(allc, open(WK + "/smooth_comps.pkl", "wb"))
    print("accepted comps (incl. halo dupes)", int(tot[0]), "| rejected: boundary", int(tot[1]), "chroma", int(tot[2]), "| mask px", int(tot[3]), "| unique comps", len(allc), "| time", round(time.time() - t0, 1))
    if allc:
        print("auto comps", sum(not c['review'] for c in allc), "review comps", sum(c['review'] for c in allc))
        ys = np.array([c['y'] for c in allc]); xs = np.array([c['x'] for c in allc]); ar = np.array([c['area'] for c in allc])
        print("by y-band (8 equal bands, top to bottom):", np.histogram(ys, bins=8, range=(0, max(1, int(ys.max()) + 1)))[0]); print("by x-band (8 equal bands, left to right):", np.histogram(xs, bins=8, range=(0, max(1, int(xs.max()) + 1)))[0])
        
