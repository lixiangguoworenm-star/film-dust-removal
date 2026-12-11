"""python mkfix.py WK  (NF_ORIG = GPT image). Saves wk/mask_v3fix.npy = pixels where the v3 base (final.npy) differs from the GPT image outside the v3 mask files
(mask_sky3 was regenerated slightly smaller after v3 was built; v3 base was proven bit-identical to the delivered v3 TIFF on 2026-12-08)."""
import sys, os, numpy as np
CODE = os.path.join(os.path.dirname(os.path.abspath(__file__)),".."); sys.path.insert(0, CODE); import nf
WK = sys.argv[1]
V3M = ["mask_smooth.npy", "mask_sky3.npy", "mask_extra_sky.npy", "mask_t2.npy", "mask_extra.npy", "mask_sky3g.npy", "mask_edge.npy"]
o = nf.orig(); H, W, _ = o.shape; v3 = np.load(WK + "/final.npy", mmap_mode='r')
M3 = [np.load(WK + "/" + p, mmap_mode='r') for p in V3M if os.path.exists(WK + "/" + p)]
fix = np.zeros((H, W), np.uint8)
for y in range(0, H, 1024):
    c = (np.asarray(v3[y:y+1024]) != np.asarray(o[y:y+1024])).any(2); u = np.zeros(c.shape, bool)
    for m in M3: u |= np.asarray(m[y:y+1024]) > 0
    fix[y:y+1024] = c & ~u
n = int(fix.sum()); print(os.path.basename(WK), "drift px", n)
if n: np.save(WK + "/mask_v3fix.npy", fix)
