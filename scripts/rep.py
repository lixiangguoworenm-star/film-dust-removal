"""Repair (inpaint + re-grain) for masked defect pixels.  Float32 RGB tiles in [0,1]."""
import numpy as np, cv2

OFFS = np.array([(8, 3), (-9, 5), (4, -10), (-5, -9), (11, -6), (-12, 2), (3, 12), (-7, 11),
                 (10, 9), (-10, -8), (13, 0), (0, -13), (-14, -3), (6, -14), (14, 6), (-3, 14),
                 (17, 4), (-16, 7), (5, -18), (-6, 17), (19, -9), (-20, -5), (9, 19), (-11, -19)], np.int64)


def _nconv(I, valid, s):
    w = cv2.GaussianBlur(valid, (0, 0), s, borderType=cv2.BORDER_REFLECT)
    n = cv2.GaussianBlur(I * valid[..., None], (0, 0), s, borderType=cv2.BORDER_REFLECT)
    return n / np.maximum(w, 1e-6)[..., None], w


def repair(I, mask, grain=1.0, sig0=3.0, src_block=None, src_valid=None, phantom=None, key=None, origin=(0, 0)):
    """Return repaired copy of I.

    mask      : bool HxW, pixels to replace (already dilated to cover halos)
    src_block : optional bool HxW of pixels that must not be used as grain source
                (in addition to the mask itself)
    The low-frequency part is a mask-aware Gaussian interpolation from valid
    neighbours (growing sigma until enough support); the grain is copied from a
    nearby clean location so the film-grain statistics are preserved.
    phantom   : optional bool HxW of pixels that are NOT repaired but must not serve as sources either
                (repairs the user undid: their neighbours then come out exactly as before the undo)
    key       : 'pos' picks each spot's grain offset from its position (origin = this tile's offset in the
                image), so adding or removing one spot never changes the others; None = the older choice by
                component number (kept for projects built that way)
    """
    out = I.copy()
    if not mask.any():
        return out
    pm = mask if phantom is None else (mask | phantom)
    vb = ~pm if src_valid is None else (~pm & src_valid)
    valid = vb.astype(np.float32)
    if src_valid is not None:
        src_block = (~src_valid) if src_block is None else (src_block | ~src_valid)
    # low-frequency estimate everywhere (ignoring masked pixels)
    bg0, w0 = _nconv(I, valid, sig0)
    bg = bg0.copy()
    need = mask & (w0 < 0.30)
    s = sig0
    while need.any() and s < 64:
        s *= 2
        b, w = _nconv(I, valid, s)
        ok = need & (w >= 0.30)
        if s >= 48:
            ok = need
        bg[ok] = b[ok]
        need &= ~ok
    g = I - bg0                                  # grain layer (valid only where unmasked)
    # grain source must be clean and a little away from any defect
    k = np.ones((5, 5), np.uint8)
    blocked = cv2.dilate(pm.astype(np.uint8), k) > 0
    if src_block is not None:
        blocked |= src_block
    src_ok = ~blocked
    # 撤销一块时，保留原连通域的锚点，否则框外仍在修补的颗粒会换取样位置。
    anchors=pm if key=='pos' else mask
    n_lab, lab = cv2.connectedComponents(anchors.astype(np.uint8), connectivity=8)
    ys, xs = np.nonzero(mask)
    lb = lab[ys, xs].astype(np.int64)
    H, W = mask.shape
    if key == 'pos':      # anchor = the component's first pixel in raster order, in image coordinates
        ys0,xs0=np.nonzero(anchors) if phantom is not None else (ys,xs)
        labels,first=np.unique(lab[ys0,xs0],return_index=True)
        kc=np.zeros(n_lab,np.int64)
        ay=ys0[first].astype(np.int64)+int(origin[0]); ax=xs0[first].astype(np.int64)+int(origin[1])
        kc[labels]=((ay*73856093)^(ax*19349663))%len(OFFS); base=kc[lb]
    else: base = lb * 7
    remaining = np.ones(len(ys), bool)
    vals = bg[ys, xs].copy()
    n = len(OFFS)
    for mult in (1, 2, 3, 4, 6, 8, 12):          # larger steps only for pixels deep inside big holes
        for r in range(n):
            kk = (base + r) % n
            sy = ys + OFFS[kk, 0] * mult
            sx = xs + OFFS[kk, 1] * mult
            inb = (sy >= 0) & (sy < H) & (sx >= 0) & (sx < W)
            syc = np.clip(sy, 0, H - 1)
            sxc = np.clip(sx, 0, W - 1)
            ok = remaining & inb & src_ok[syc, sxc]
            if ok.any():
                vals[ok] += grain * g[syc[ok], sxc[ok]]
                remaining &= ~ok
            if not remaining.any():
                break
        if not remaining.any():
            break
    out[ys, xs] = np.clip(vals, 0.0, 1.0)
    return out


def enhance(I, s1=1.0, s2=20.0, gain=6.0):
    """Contrast-amplified view that makes faint specks / scratches obvious."""
    from film_formats import detect_values
    m = detect_values(I).mean(2)
    d = cv2.GaussianBlur(m, (0, 0), s1) - cv2.GaussianBlur(m, (0, 0), s2)
    return np.clip(0.5 + gain * d, 0, 1)


def repair_generic(I, mask, block=None, win_pad=28):
    """Repair small defects on textured / structured background, one component at a time.

    Low-frequency content: Telea inpainting (continues edges into the hole).
    Fine texture + grain: copied from the nearby offset whose surroundings look most like the
    surroundings of the hole, so a speck on a rail gets rail texture and one on grass gets grass.
    block: optional bool mask of pixels that must not be used as sources (other defects).
    """
    out = I.copy()
    if not mask.any():
        return out
    H, W = mask.shape
    bad = mask if block is None else (mask | block)
    n, lab, st, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    k7 = np.ones((7, 7), np.uint8)
    offs = np.concatenate([OFFS, OFFS * 2])
    for i in range(1, n):
        x, y, w, h, a = st[i]
        x0, y0 = max(0, x - win_pad), max(0, y - win_pad); x1, y1 = min(W, x + w + win_pad), min(H, y + h + win_pad)
        sub = I[y0:y1, x0:x1]
        m = lab[y0:y1, x0:x1] == i
        badw = bad[y0:y1, x0:x1]
        mu8 = m.astype(np.uint8)
        # Telea needs all defect pixels in the window masked so they are not used as sources
        inp_mask = badw.astype(np.uint8)
        # cv2.inpaint is only reliable on integer data: go through uint16 and back
        sub16 = np.clip(np.rint(sub * 65535.0), 0, 65535).astype(np.uint16)
        tel = np.dstack([cv2.inpaint(np.ascontiguousarray(sub16[..., c]), inp_mask, 4, cv2.INPAINT_TELEA) for c in range(3)]).astype(np.float32) / 65535.0
        # high-frequency layer of the window, computed ignoring defect pixels
        valid = (~badw).astype(np.float32)
        wv = cv2.GaussianBlur(valid, (0, 0), 1.5)
        lo = cv2.GaussianBlur(sub * valid[..., None], (0, 0), 1.5) / np.maximum(wv, 1e-4)[..., None]
        hf = sub - lo
        ring = (cv2.dilate(mu8, k7) > 0) & ~badw
        ys, xs = np.nonzero(m); ry, rx = np.nonzero(ring)
        hh, ww = m.shape
        best = None; best_cost = 1e9
        if len(ry):
            ring_val = lo[ry, rx]
            for dy, dx in offs:
                sy, sx = ys + dy, xs + dx
                if sy.min() < 0 or sx.min() < 0 or sy.max() >= hh or sx.max() >= ww: continue
                if badw[sy, sx].any(): continue
                qy, qx = ry + dy, rx + dx
                okq = (qy >= 0) & (qy < hh) & (qx >= 0) & (qx < ww)
                if okq.sum() < 0.6 * len(ry): continue
                okq &= ~badw[np.clip(qy, 0, hh - 1), np.clip(qx, 0, ww - 1)]
                if okq.sum() < 0.5 * len(ry): continue
                cost = float(np.abs(lo[qy[okq], qx[okq]] - ring_val[okq]).mean())
                if cost < best_cost: best_cost, best = cost, (dy, dx)
        vals = tel[ys, xs]
        if best is not None:
            vals = vals + hf[ys + best[0], xs + best[1]]
        out[ys + y0, xs + x0] = np.clip(vals, 0.0, 1.0)
    return out
