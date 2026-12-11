"""Final apply: python apply2.py WK OUT.npy  sky=mask1.npy,mask2.npy  [gen=maskg.npy]
Sky masks are repaired using only valid-sky pixels as sources (skyvalid.npy); generic masks use any clean pixel."""
import sys, os, time, numpy as np, cv2
from multiprocessing import Pool
CODE = os.path.join(os.path.dirname(os.path.abspath(__file__)),".."); sys.path.insert(0, CODE)
import nf, rep
WK, OUT = sys.argv[1], sys.argv[2]
SKY = []; GEN = []; SMO = []; BASE = None; VALID = WK + "/skyvalid.npy"
for a in sys.argv[3:]:
    if a.startswith("base="): BASE = a[5:]
    if a.startswith("valid="): VALID = a[6:]
    if a.startswith("sky="): SKY = [p for p in a[4:].split(",") if p]
    if a.startswith("gen="): GEN = [p for p in a[4:].split(",") if p]
    if a.startswith("smo="): SMO = [p for p in a[4:].split(",") if p]
TS, HALO = 1536, 192
_g = {}
def init():
    _g['o'] = nf.orig() if BASE is None else np.load(BASE, mmap_mode='r'); _g['sky'] = [np.load(p, mmap_mode='r') for p in SKY]; _g['gen'] = [np.load(p, mmap_mode='r') for p in GEN]; _g['smo'] = [np.load(p, mmap_mode='r') for p in SMO]
    _g['sv'] = np.load(VALID, mmap_mode='r'); cv2.setNumThreads(1)
def work(t):
    tx, ty = t; o = _g['o']; H, W = o.shape[:2]
    cw, ch = min(TS, W - tx), min(TS, H - ty)
    x0, y0 = max(0, tx - HALO), max(0, ty - HALO); x1, y1 = min(W, tx + TS + HALO), min(H, ty + TS + HALO)
    ms = np.zeros((y1 - y0, x1 - x0), bool); mg = np.zeros_like(ms)
    for m in _g['sky']: ms |= np.asarray(m[y0:y1, x0:x1]) > 0
    for m in _g['gen']: mg |= np.asarray(m[y0:y1, x0:x1]) > 0
    mo = np.zeros_like(ms)
    for m in _g['smo']: mo |= np.asarray(m[y0:y1, x0:x1]) > 0
    mo &= ~ms; mg &= ~(ms | mo)
    if not (ms.any() or mg.any() or mo.any()): return (t, None, 0, 0)
    I = np.asarray(o[y0:y1, x0:x1]).astype(np.float32) / 65535.0
    J = I
    if ms.any():
        sv = np.asarray(_g['sv'][y0:y1, x0:x1]) > 0
        J = rep.repair(J, ms, src_valid=sv & ~mg & ~mo)
    if mo.any():
        J = rep.repair(J, mo, src_block=mg | ms)
    if mg.any():
        J = rep.repair_generic(J, mg, block=ms | mo)
    cs = (slice(ty - y0, ty - y0 + ch), slice(tx - x0, tx - x0 + cw))
    out = np.asarray(o[ty:ty+ch, tx:tx+cw]).astype(np.uint16)
    mc = (ms | mg | mo)[cs]
    out[mc] = np.clip(np.rint(J[cs][mc] * 65535.0), 0, 65535).astype(np.uint16)
    return (t, out, int(ms[cs].sum()), int((mg | mo)[cs].sum()))
if __name__ == "__main__":
    o = nf.orig() if BASE is None else np.load(BASE, mmap_mode='r'); H, W = o.shape[:2]
    res = np.lib.format.open_memmap(OUT, mode='w+', dtype=np.uint16, shape=(H, W, 3))
    t0 = time.time()
    for y in range(0, H, 512): res[y:y+512] = o[y:y+512]
    tiles = [(tx, ty) for ty in range(0, H, TS) for tx in range(0, W, TS)]
    ns = ng = 0
    with Pool(6, initializer=init) as pool:
        for t, out, a, b in pool.imap_unordered(work, tiles):
            ns += a; ng += b
            if out is not None:
                tx, ty = t; res[ty:ty+out.shape[0], tx:tx+out.shape[1]] = out
    res.flush(); print("done", round(time.time() - t0, 1), "s  sky px", ns, "generic px", ng)
