"""Dust / scratch detector for the 16-bit film scan.

All functions work on float32 RGB tiles in [0,1].  The detector produces
noise-normalised response maps; thresholds are in units of local robust sigma.
"""
import numpy as np, cv2

EPS = 1e-6


def grain_ratio(m, ksz=7):
    """形态学开运算后比较中频与细颗粒能量，供纯颗粒分区和导入示意共用。"""
    mo = cv2.morphologyEx(m, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (ksz, ksz)))
    g2 = cv2.GaussianBlur(mo, (0, 0), 2.0)
    aF = np.abs(mo - g2); aM = np.abs(g2 - cv2.GaussianBlur(mo, (0, 0), 8.0))
    sF = cv2.blur(aF, (33, 33)); sM = cv2.blur(aM, (33, 33))
    eF = cv2.blur(np.minimum(aF, 3 * sF), (33, 33)); eM = cv2.blur(np.minimum(aM, 3 * sM), (33, 33))
    return eM / np.maximum(eF, 1e-6)

def robust_sigma_map(hp, win=65, clip=4.0):
    """Local robust sigma of a zero-mean high-pass map (HxW or HxWxC).

    Mean-absolute-deviation in a box window, computed twice with clipping so
    that defects (large outliers) barely inflate the estimate.
    """
    a = np.abs(hp)
    s = cv2.blur(a, (win, win), borderType=cv2.BORDER_REFLECT) * 1.2533
    a2 = np.minimum(a, clip * s)
    s = cv2.blur(a2, (win, win), borderType=cv2.BORDER_REFLECT) * 1.2533
    # correction for the clipping at 4 sigma is negligible (<1%)
    return np.maximum(s, 1e-5)


def highpass(I, sigma=2.0):
    return I - cv2.GaussianBlur(I, (0, 0), sigma, borderType=cv2.BORDER_REFLECT)


def line_kernels(n_orient=16, sig_u=5.0, sig_v=0.75, sig_bg=2.5, size=None):
    """Zero-mean matched filters for thin bright ridges at n orientations."""
    if size is None:
        size = int(2 * np.ceil(3 * sig_u) + 1)
    r = size // 2
    yy, xx = np.mgrid[-r:r + 1, -r:r + 1].astype(np.float32)
    ks = []
    for i in range(n_orient):
        th = np.pi * i / n_orient
        u = xx * np.cos(th) + yy * np.sin(th)
        v = -xx * np.sin(th) + yy * np.cos(th)
        gu = np.exp(-0.5 * (u / sig_u) ** 2)
        k1 = gu * np.exp(-0.5 * (v / sig_v) ** 2)
        k2 = gu * np.exp(-0.5 * (v / sig_bg) ** 2)
        k = k1 / k1.sum() - k2 / k2.sum()
        k /= np.sqrt((k ** 2).sum())          # unit response variance for white noise
        ks.append(k.astype(np.float32))
    return ks


_KS = {}


def line_response(m, n_orient=16, sig_u=5.0, sig_v=0.75):
    """Max over orientations of the matched ridge filter on a noise-normalised map m."""
    key = (n_orient, sig_u, sig_v)
    if key not in _KS:
        _KS[key] = line_kernels(n_orient, sig_u, sig_v)
    best = None
    for k in _KS[key]:
        r = cv2.filter2D(m, cv2.CV_32F, k, borderType=cv2.BORDER_REFLECT)
        best = r if best is None else np.maximum(best, r)
    return best


def hline_response(m, length=96):
    """Matched filter for long, exactly horizontal 1-px lines (film transport scratches)."""
    # vertical profile: centre row minus mean of rows at +-2,+-3
    kv = np.array([-0.25, -0.25, 0, 1.0, 0, -0.25, -0.25], np.float32).reshape(-1, 1)
    d = cv2.filter2D(m, cv2.CV_32F, kv, borderType=cv2.BORDER_REFLECT)
    r = cv2.blur(d, (length, 1), borderType=cv2.BORDER_REFLECT) * np.sqrt(length)
    return r / np.sqrt((kv ** 2).sum())


def hysteresis(hi_mask, lo_mask):
    """Keep connected components of lo_mask that contain at least one hi_mask pixel."""
    n, lab = cv2.connectedComponents(lo_mask.astype(np.uint8), connectivity=8)
    if n <= 1:
        return np.zeros_like(lo_mask, bool)
    keep = np.zeros(n, bool)
    keep[np.unique(lab[hi_mask])] = True
    keep[0] = False
    return keep[lab]


def responses(I, hp_sigma=2.0, win=65):
    """Return dict of normalised response maps for tile I (HxWx3 float32)."""
    hp = highpass(I, hp_sigma)
    sig = robust_sigma_map(hp, win)
    z = hp / sig                                   # per-channel z
    zmin = z.min(2)
    zmax = z.max(2)
    m = z.mean(2)
    # normalise the channel-mean by its own robust sigma (channels are correlated)
    ms = robust_sigma_map(m, win)
    zm = m / ms
    lr = line_response(zm)
    lrs = robust_sigma_map(lr, win)
    # line response of pure noise is the max of 16 correlated gaussians: remove its offset
    lmed = cv2.blur(lr, (win, win), borderType=cv2.BORDER_REFLECT)
    zl = (lr - lmed) / np.maximum(lrs, 1e-3)
    hl = hline_response(zm)
    hls = robust_sigma_map(hl, win)
    zh = hl / np.maximum(hls, 1e-3)
    return dict(hp=hp, sig=sig, z=z, zmin=zmin, zmax=zmax, zm=zm, zl=zl, zh=zh)


# ---------------------------------------------------------------- v2: multi-scale
def _orient_kernels(n_orient, sig_u, sig_v):
    size = int(2 * np.ceil(3 * sig_u) + 1)
    r = size // 2
    yy, xx = np.mgrid[-r:r + 1, -r:r + 1].astype(np.float32)
    ks = []
    for i in range(n_orient):
        th = np.pi * i / n_orient
        u = xx * np.cos(th) + yy * np.sin(th)
        v = -xx * np.sin(th) + yy * np.cos(th)
        k = np.exp(-0.5 * (u / sig_u) ** 2) * np.exp(-0.5 * (v / sig_v) ** 2)
        k /= np.sqrt((k ** 2).sum())
        ks.append(k.astype(np.float32))
    return ks


_OK = {}


def ridge(zmap, sig_u, sig_v, n_orient=16, win=65):
    """Oriented integration of an (already band-passed, normalised) map.
    Returns z-score of the max-over-orientation response."""
    key = (n_orient, sig_u, sig_v)
    if key not in _OK:
        _OK[key] = _orient_kernels(n_orient, sig_u, sig_v)
    best = None
    for k in _OK[key]:
        r = cv2.filter2D(zmap, cv2.CV_32F, k, borderType=cv2.BORDER_REFLECT)
        best = r if best is None else np.maximum(best, r)
    med = cv2.blur(best, (win, win), borderType=cv2.BORDER_REFLECT)
    d = best - med
    return d / robust_sigma_map(d, win)


def band(I, s1, s2, w=None, win=65):
    """Band-pass of the tile, combined over channels with weights w (HxWx3), z-normalised."""
    a = I if s1 <= 0 else cv2.GaussianBlur(I, (0, 0), s1, borderType=cv2.BORDER_REFLECT)
    b = a - cv2.GaussianBlur(I, (0, 0), s2, borderType=cv2.BORDER_REFLECT)
    c = b.mean(2) if w is None else (b * w).sum(2)
    return c / robust_sigma_map(c, win), b


def responses2(I, win=65):
    hp = highpass(I, 2.0)
    sig = robust_sigma_map(hp, win)
    w = 1.0 / (sig * sig)
    w /= w.sum(2, keepdims=True)
    z = hp / sig
    zF, _ = band(I, 0.0, 2.0, w, win)
    zM, _ = band(I, 1.0, 5.0, w, win)
    zC, _ = band(I, 2.0, 8.0, w, win)
    lF = ridge(zF, 5.0, 0.6, win=win)
    lM = ridge(zM, 7.0, 0.5, win=win)
    hl = hline_response(zF)
    zh = hl / robust_sigma_map(hl, win)
    return dict(z=z, zmin=z.min(2), zmax=z.max(2), zF=zF, zM=zM, zC=zC, lF=lF, lM=lM, zh=zh, sig=sig)


SKY_P = dict(F=(4.5, 2.5), M=(4.5, 2.5), C=(5.0, 3.0), lF=(4.8, 3.0), lM=(4.8, 3.0), zh=5.0)


def sky_masks(R, P=SKY_P, sign=+1):
    """Aggressive masks for smooth zones.  sign=-1 detects dark defects."""
    out = {}
    for k in ("F", "M", "C"):
        zz = sign * R["z" + k]
        out[k] = hysteresis(zz > P[k][0], zz > P[k][1])
    for k in ("lF", "lM"):
        zz = sign * R[k] if sign > 0 else None
        if zz is not None:
            out[k] = hysteresis(zz > P[k][0], zz > P[k][1])
    if sign > 0:
        out["zh"] = R["zh"] > P["zh"]
    return out


# ---------------------------------------------------------------- tier-2 candidates
def tier2_candidates(I, hi=4.0, lo=1.5, win=65, max_area=4000):
    """Bright compact candidates with features.  I: float32 RGB tile (with halo).
    Returns (label image, list of feature dicts)."""
    hp = highpass(I, 2.0)
    sig = robust_sigma_map(hp, win)
    z = hp / sig
    zmin = z.min(2)
    m = hysteresis(zmin > hi, zmin > lo)
    n, lab, st, cen = cv2.connectedComponentsWithStats(m.astype(np.uint8), connectivity=8)
    if n <= 1:
        return lab, []
    mean = I.mean(2)
    hp07 = mean - cv2.GaussianBlur(mean, (0, 0), 0.7, borderType=cv2.BORDER_REFLECT)
    hp20 = hp.mean(2)
    # background that ignores the candidates themselves
    md = cv2.dilate(m.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    valid = (~md).astype(np.float32)
    wgt = cv2.GaussianBlur(valid, (0, 0), 4.0, borderType=cv2.BORDER_REFLECT)
    bg = cv2.GaussianBlur(I * valid[..., None], (0, 0), 4.0, borderType=cv2.BORDER_REFLECT) / np.maximum(wgt, 1e-4)[..., None]
    feats = []
    H, W = lab.shape
    for i in range(1, n):
        x, y, w, h, a = st[i]
        if a > max_area:
            continue
        sl = (slice(y, y + h), slice(x, x + w))
        cm = lab[sl] == i
        zz = np.where(cm, zmin[sl], -1e9)
        py, px = np.unravel_index(np.argmax(zz), zz.shape)
        py += y; px += x
        d = I[py, px] - bg[py, px]
        tow = 1.0 - bg[py, px]
        alpha = float((d * tow).sum() / max((tow * tow).sum(), 1e-9))
        cosw = float((d * tow).sum() / max(np.linalg.norm(d) * np.linalg.norm(tow), 1e-9))
        p07 = float(hp07[sl][cm].max()); p20 = float(hp20[sl][cm].max())
        # chroma of the delta: spread between channels relative to its mean
        dm = float(d.mean()); dsp = float(d.max() - d.min())
        feats.append(dict(lab=i, x=int(px), y=int(py), bx=int(x), by=int(y), bw=int(w), bh=int(h), area=int(a),
                          zmin=float(zmin[py, px]), z=[float(v) for v in z[py, px]],
                          peak=[float(v) for v in I[py, px]], bg=[float(v) for v in bg[py, px]],
                          alpha=alpha, cosw=cosw, sharp=p07 / max(p20, 1e-6), dmean=dm, dspread=dsp,
                          sig=[float(v) for v in sig[py, px]]))
    return lab, feats


def dark_structures(I, thr=5.0, win=65, se=11):
    """Dark thin/compact structures via black top-hat (no side lobes from bright specks)."""
    m = cv2.GaussianBlur(I.mean(2), (0, 0), 1.0, borderType=cv2.BORDER_REFLECT)
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (se, se))
    bth = cv2.morphologyEx(m, cv2.MORPH_CLOSE, k) - m
    med = cv2.blur(bth, (win, win), borderType=cv2.BORDER_REFLECT)
    d = bth - med
    z = d / robust_sigma_map(d, win)
    return hysteresis(z > thr, z > 0.5 * thr), z


def large_scale(I, s1=4.0, s2=16.0, win=129):
    """Large-scale band z-map (both polarities) for blobs like drying marks."""
    m = I.mean(2)
    b = cv2.GaussianBlur(m, (0, 0), s1, borderType=cv2.BORDER_REFLECT) - cv2.GaussianBlur(m, (0, 0), s2, borderType=cv2.BORDER_REFLECT)
    return b / robust_sigma_map(b, win)


# ---------------------------------------------------------------- masked (sky-only) responses
def nblur(X, V, s):
    """Gaussian smoothing using only pixels where V>0 (normalised convolution)."""
    w = cv2.GaussianBlur(V, (0, 0), s, borderType=cv2.BORDER_REFLECT)
    if X.ndim == 3:
        n = cv2.GaussianBlur(X * V[..., None], (0, 0), s, borderType=cv2.BORDER_REFLECT)
        return n / np.maximum(w, 1e-4)[..., None]
    return cv2.GaussianBlur(X * V, (0, 0), s, borderType=cv2.BORDER_REFLECT) / np.maximum(w, 1e-4)


def rsm_masked(hp, V, win=65, clip=4.0):
    """robust_sigma_map restricted to valid pixels."""
    wv = np.maximum(cv2.blur(V, (win, win), borderType=cv2.BORDER_REFLECT), 1e-3)
    a = np.abs(hp)
    Vx = V[..., None] if hp.ndim == 3 else V
    wx = wv[..., None] if hp.ndim == 3 else wv
    s = cv2.blur(a * Vx, (win, win), borderType=cv2.BORDER_REFLECT) / wx * 1.2533
    a2 = np.minimum(a, clip * s)
    s = cv2.blur(a2 * Vx, (win, win), borderType=cv2.BORDER_REFLECT) / wx * 1.2533
    return np.maximum(s, 1e-5)


def ridge_masked(zmap, V, sig_u, sig_v, n_orient=16, win=65):
    key = (n_orient, sig_u, sig_v)
    if key not in _OK:
        _OK[key] = _orient_kernels(n_orient, sig_u, sig_v)
    zz = zmap * V
    best = None
    for k in _OK[key]:
        r = cv2.filter2D(zz, cv2.CV_32F, k, borderType=cv2.BORDER_REFLECT)
        best = r if best is None else np.maximum(best, r)
    wv = np.maximum(cv2.blur(V, (win, win), borderType=cv2.BORDER_REFLECT), 1e-3)
    med = cv2.blur(best * V, (win, win), borderType=cv2.BORDER_REFLECT) / wv
    d = best - med
    return d / rsm_masked(d, V, win)


def responses2m(I, V, win=65):
    """Same maps as responses2 but every filter ignores pixels with V==0 (V float32 HxW in {0,1})."""
    hp = I - nblur(I, V, 2.0)
    sig = rsm_masked(hp, V, win)
    w = 1.0 / (sig * sig)
    w /= w.sum(2, keepdims=True)
    def bnd(s1, s2):
        a = I if s1 <= 0 else nblur(I, V, s1)
        c = ((a - nblur(I, V, s2)) * w).sum(2)
        return c / rsm_masked(c, V, win)
    zF = bnd(0.0, 2.0); zM = bnd(1.0, 5.0); zC = bnd(2.0, 8.0)
    lF = ridge_masked(zF, V, 5.0, 0.6, win=win)
    lM = ridge_masked(zM, V, 7.0, 0.5, win=win)
    hl = hline_response(zF * V)
    zh = hl / rsm_masked(hl, V, win)
    out = dict(zF=zF, zM=zM, zC=zC, lF=lF, lM=lM, zh=zh, sig=sig)
    for k in ("zF", "zM", "zC", "lF", "lM", "zh"):
        out[k] = np.where(V > 0, out[k], 0.0).astype(np.float32)
    return out


def dark_structures_clipped(J, S, thr=4.5, margin=0.0, win=65, se=11, min_len=12):
    """Thin dark structures (twigs, cables, antennas), computed after clipping everything brighter
    than the sky model S so that bright dust cannot create fake dark gaps.  Components shorter than
    min_len px are dropped: real thin structures are long, pseudo-gaps inside dust rings are not."""
    m = np.minimum(J.mean(2), S.mean(2) + margin)
    m = cv2.GaussianBlur(m, (0, 0), 1.0, borderType=cv2.BORDER_REFLECT)
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (se, se))
    bth = cv2.morphologyEx(m, cv2.MORPH_CLOSE, k) - m
    med = cv2.blur(bth, (win, win), borderType=cv2.BORDER_REFLECT)
    d = bth - med
    z = d / robust_sigma_map(d, win)
    g = hysteresis(z > thr, z > 0.5 * thr)
    n, lab, st, _ = cv2.connectedComponentsWithStats(g.astype(np.uint8), connectivity=8)
    if n <= 1:
        return g
    keep = np.maximum(st[:, 2], st[:, 3]) >= min_len
    keep[0] = False
    return keep[lab]
