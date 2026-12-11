"""Final apply: python apply2.py WK OUT.npy  sky=mask1.npy,mask2.npy  [gen=maskg.npy]
Sky masks are repaired using only valid-sky pixels as sources (skyvalid.npy); generic masks use any clean pixel."""
import sys, os, time, numpy as np, cv2
from multiprocessing import Pool
CODE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, CODE)
import nf, rep
WK, OUT = sys.argv[1], sys.argv[2]
SKY = []; GEN = []; BASE = None; VALID = WK + "/skyvalid.npy"; PH = None; KEY = os.environ.get('DUST_GRAIN_KEY') or None; SKY0 = None; SKYBLOCK = None
for a in sys.argv[3:]:
    if a.startswith("base="): BASE = a[5:]
    if a.startswith("valid="): VALID = a[6:]
    if a.startswith("sky="): SKY = [p for p in a[4:].split(",") if p]
    if a.startswith("gen="): GEN = [p for p in a[4:].split(",") if p]
    if a.startswith("phantom="): PH = a[8:] or None
    if a.startswith("sky0="): SKY0 = a[5:] or None          # stable sources: the original sky mask (anchors, blocked sources)
    if a.startswith("skyblock="): SKYBLOCK = a[9:] or None  # stable sources: generic pixels that may not feed sky grain
TS, HALO = 1536, 192
_g = {}
def init():
    _g['o'] = nf.orig() if BASE is None else np.load(BASE, mmap_mode='r'); _g['sky'] = [np.load(p, mmap_mode='r') for p in SKY]; _g['gen'] = [np.load(p, mmap_mode='r') for p in GEN]
    _g['sv'] = np.load(VALID, mmap_mode='r'); _g['ph'] = np.load(PH, mmap_mode='r') if PH else None; cv2.setNumThreads(1)
    _g['s0'] = np.load(SKY0, mmap_mode='r') if SKY0 else None; _g['sb'] = np.load(SKYBLOCK, mmap_mode='r') if SKYBLOCK else None
def work(t):
    tx, ty = t; o = _g['o']; H, W = o.shape[:2]
    cw, ch = min(TS, W - tx), min(TS, H - ty)
    x0, y0 = max(0, tx - HALO), max(0, ty - HALO); x1, y1 = min(W, tx + TS + HALO), min(H, ty + TS + HALO)
    ms = np.zeros((y1 - y0, x1 - x0), bool); mg = np.zeros_like(ms)
    for m in _g['sky']: ms |= np.asarray(m[y0:y1, x0:x1]) > 0
    for m in _g['gen']: mg |= np.asarray(m[y0:y1, x0:x1]) > 0
    mg &= ~ms
    if not (ms.any() or mg.any()): return (t, None, 0, 0)
    I = np.asarray(o[y0:y1, x0:x1]).astype(np.float32) / 65535.0
    J = I; ph = (np.asarray(_g['ph'][y0:y1, x0:x1]) > 0) & ~ms & ~mg if _g['ph'] is not None else None   # undone repairs: neither repaired nor used as sources
    if ms.any():
        sv = np.asarray(_g['sv'][y0:y1, x0:x1]) > 0
        if _g['s0'] is not None:   # stable sources: every sky spot sees exactly what it saw before any user edit
            s0 = np.asarray(_g['s0'][y0:y1, x0:x1]) > 0; sb = np.asarray(_g['sb'][y0:y1, x0:x1]) > 0
            J = rep.repair(J, ms, src_valid=sv & ~sb, phantom=s0 & ~ms, key=KEY, origin=(y0, x0))
        else:
            J = rep.repair(J, ms, src_valid=sv & ~mg, phantom=ph, key=KEY, origin=(y0, x0))
    if mg.any():
        J = rep.repair_generic(J, mg, block=ms if ph is None else (ms | ph))
    cs = (slice(ty - y0, ty - y0 + ch), slice(tx - x0, tx - x0 + cw))
    out = np.asarray(o[ty:ty+ch, tx:tx+cw]).astype(np.uint16)
    mc = (ms | mg)[cs]
    out[mc] = np.clip(np.rint(J[cs][mc] * 65535.0), 0, 65535).astype(np.uint16)
    return (t, out, int(ms[cs].sum()), int(mg[cs].sum()))
if __name__ == "__main__":
    o = nf.orig() if BASE is None else np.load(BASE, mmap_mode='r'); H, W = o.shape[:2]
    res = np.lib.format.open_memmap(OUT, mode='w+', dtype=np.uint16, shape=(H, W, 3))
    t0 = time.time()
    for y in range(0, H, 512): res[y:y+512] = o[y:y+512]
    tiles = [(tx, ty) for ty in range(0, H, TS) for tx in range(0, W, TS)]
    ns = ng = 0
    with Pool(max(1, int(os.environ.get('DUST_WORKERS', '6'))), initializer=init) as pool:
        from station_progress import emit
        final = os.path.basename(OUT) == 'final.npy'
        for done, (t, out, a, b) in enumerate(pool.imap_unordered(work, tiles),1):
            if final: emit('修补',65+18*done/len(tiles),done,len(tiles))
            ns += a; ng += b
            if out is not None:
                tx, ty = t; res[ty:ty+out.shape[0], tx:tx+out.shape[1]] = out
    res.flush(); print("done", round(time.time() - t0, 1), "s  sky px", ns, "generic px", ng)
