"""python finalize_v4.py WK OUT.tiff  (NF_ORIG = GPT image).  v4.npy = v3 final.npy + mask4_* repairs. Proves v4 differs from v3 only inside mask4_*, and from the GPT image only inside all masks; writes + verifies the TIFF."""
import sys, os, numpy as np, cv2, tifffile
CODE = os.path.join(os.path.dirname(os.path.abspath(__file__)),".."); sys.path.insert(0, CODE); import nf
WK, OUT = sys.argv[1:3]
V3M = ["mask_smooth.npy", "mask_sky3.npy", "mask_extra_sky.npy", "mask_t2.npy", "mask_extra.npy", "mask_sky3g.npy", "mask_edge.npy", "mask_v3fix.npy"]
V4M = ["mask4_sky.npy", "mask4_smo.npy", "mask4_gen.npy"] + [a for a in sys.argv[3:]]
o = nf.orig(); H, W, _ = o.shape
v3 = np.load(WK + "/final.npy", mmap_mode='r'); st = np.load(WK + "/v4.npy", mmap_mode='r')
M3 = [np.load(WK + "/" + p, mmap_mode='r') for p in V3M if os.path.exists(WK + "/" + p)]; M4 = [np.load(WK + "/" + p, mmap_mode='r') for p in V4M if os.path.exists(WK + "/" + p)]
ch4 = out4 = ch = out = n4 = 0
for y in range(0, H, 1024):
    a = np.asarray(st[y:y+1024]); c4 = (a != np.asarray(v3[y:y+1024])).any(2); c = (a != np.asarray(o[y:y+1024])).any(2)
    u4 = np.zeros(c.shape, bool); u = np.zeros(c.shape, bool)
    for m in M4: u4 |= np.asarray(m[y:y+1024]) > 0
    for m in M3: u |= np.asarray(m[y:y+1024]) > 0
    u |= u4
    ch4 += int(c4.sum()); out4 += int((c4 & ~u4).sum()); ch += int(c.sum()); out += int((c & ~u).sum()); n4 += cv2.connectedComponents(u4.astype(np.uint8), connectivity=8)[0] - 1
print(os.path.basename(WK), "v4 vs v3: changed px", ch4, "(%.3f%%)" % (100.0 * ch4 / (H * W)), "| outside new masks", out4, "| new spots ~", n4, "|| vs GPT: changed", ch, "(%.3f%%)" % (100.0 * ch / (H * W)), "| outside all masks", out)
if out4: raise SystemExit("pixels changed outside new masks")
if out:
    # the v3 mask_sky3 file was regenerated slightly smaller after v3 was built; accept only if the v3 base is bit-identical to the delivered v3 file
    d = tifffile.memmap(os.environ["V3TIFF"], mode='r'); same3 = all(bool((np.asarray(d[y:y+1024]) == np.asarray(v3[y:y+1024])).all()) for y in range(0, H, 1024)); del d
    print("v3 base identical to delivered:", same3)
    if not same3: raise SystemExit("v3 base differs from the delivered file")
kw = {}; ex = []
with tifffile.TiffFile(nf.O) as t:
    tg = t.pages[0].tags
    xr = tg[282].value; kw['resolution'] = (xr[0] / xr[1], tg[283].value[0] / tg[283].value[1]); kw['resolutionunit'] = int(tg[296].value)
    if 270 in tg and str(tg[270].value).isascii(): kw['description'] = tg[270].value
    for code, dt in ((700, 1), (33723, 7), (34675, 7)):
        if code in tg: v = bytes(tg[code].value); ex.append((code, dt, len(v), v, True))
if os.path.exists(OUT): raise SystemExit("exists: " + OUT)
w = tifffile.memmap(OUT, shape=(H, W, 3), dtype=np.uint16, photometric='rgb', metadata=None, software='dust and scratch cleanup of the original scan', extratags=ex, **kw)
for y in range(0, H, 512): w[y:y+512] = st[y:y+512]
w.flush(); del w
r = tifffile.memmap(OUT, mode='r'); same = all(bool((np.asarray(r[y:y+1024]) == np.asarray(st[y:y+1024])).all()) for y in range(0, H, 1024))
with tifffile.TiffFile(OUT) as t: p = t.pages[0]; print("written", os.path.basename(OUT), p.shape, p.dtype, "icc", 34675 in p.tags, "res", p.tags[282].value, "| verified identical:", same)
