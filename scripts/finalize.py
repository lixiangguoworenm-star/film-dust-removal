"""python finalize.py WK PREFIX verdicts.json|none OUT.tiff   (NF_ORIG = original)
verdicts = the reviewers' result file; "none" (level 1, or no candidates were collected) builds from the smooth-zone mask alone."""
import sys, os, json, pickle, subprocess, numpy as np, cv2, tifffile
CODE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, CODE); import nf
from station_progress import emit
WK, PRE, VJ, OUT = sys.argv[1:5]
emit('修补',65)
NOREV = VJ.lower() in ("none", "-", "") or not os.path.exists(WK + "/review.pkl")
res = [] if NOREV else json.load(open(VJ))["result"]; VA = {}; VB = {}
for r in res:
    for src, dst in ((r.get("a", ""), VA), (r.get("b", ""), VB)):
        for it in src.split(","):
            if ":" in it: k, v = it.split(":"); dst[k] = v
R = [] if NOREV else pickle.load(open(WK + "/review.pkl", "rb")); o = nf.orig(); H, W, _ = o.shape
m = np.lib.format.open_memmap(WK + "/mask_t2.npy", mode='w+', dtype=np.uint8, shape=(H, W)); m[:] = 0
k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)); na = nd = miss = 0
for c in R:
    a, b = VA.get(c['code']), VB.get(c['code'])
    if a is None: miss += 1
    nd += a == 'd'; c['vA'], c['vB'] = a, b; c['accept'] = (a == 'd' and b == 'd')
    if not c['accept']: continue
    na += 1; x0, y0 = c['bx'] - 4, c['by'] - 4; w, h = c['bw'] + 8, c['bh'] + 8
    xa, ya = max(0, x0), max(0, y0); xb, yb = min(W, x0 + w), min(H, y0 + h)
    sub = np.zeros((h, w), np.uint8); sub[c['py'] - y0, c['px'] - x0] = 1
    m[ya:yb, xa:xb] |= cv2.dilate(sub, k)[ya - y0:yb - y0, xa - x0:xb - x0]
SKYP = WK + "/mask_smooth.npy"
# the user's rework decisions (written by rework.py): boxes where repairs are undone or switched to the generic method, plus extra pixels to repair
ED = json.load(open(WK + "/user_edits.json")) if os.path.exists(WK + "/user_edits.json") else []   # older projects: box lists
UM = {k: np.load(f"{WK}/user_{k}.npy", mmap_mode='r') for k in ('restore', 'togen', 'gen', 'ghost') if os.path.exists(f"{WK}/user_{k}.npy")}   # per-pixel masks
# 稳定取样源（新项目）：天空补法只看原始天空蒙版和候选蒙版。用户框里换补法、补修、撤销都不改变框外天空斑块的
# 锚点、取样位置和背景估计，所以框外已修像素逐位不变（撤销早已用 phantom 这样处理）。
STABLE = os.environ.get('DUST_STABLE_SOURCES') == '1'
CAND = WK + "/mask_t2_cand.npy"
if STABLE and (ED or UM):
    cand = np.lib.format.open_memmap(CAND, mode='w+', dtype=np.uint8, shape=(H, W))
    for y in range(0, H, 1024): cand[y:y+1024] = m[y:y+1024]
    cand.flush(); del cand
elif os.path.exists(CAND): os.remove(CAND)
if ED or UM:
    ms0 = np.load(SKYP, mmap_mode='r'); se = np.lib.format.open_memmap(WK + "/mask_sky_eff.npy", mode='w+', dtype=np.uint8, shape=(H, W))
    ph = np.lib.format.open_memmap(WK + "/mask_phantom.npy", mode='w+', dtype=np.uint8, shape=(H, W)) if 'restore' in UM else None
    for y in range(0, H, 1024): se[y:y+1024] = np.asarray(ms0[y:y+1024]) > 0
    for e in ED:
        sl = (slice(max(0, e['y']), min(H, e['y'] + e['h'])), slice(max(0, e['x']), min(W, e['x'] + e['w'])))
        if e['op'] == 'togen': m[sl] |= (np.asarray(se[sl]) > 0).astype(np.uint8); se[sl] = 0
        elif e['op'] == 'restore': m[sl] = 0; se[sl] = 0
    for y in range(0, H, 1024):   # switch to the texture-aware method, then undo (undo wins), then the user's extra pixels (they win inside an undo box)
        s = slice(y, y + 1024); sv = np.asarray(se[s]) > 0; mv = np.asarray(m[s]) > 0
        if 'togen' in UM: t = np.asarray(UM['togen'][s]) > 0; mv |= sv & t; sv &= ~t
        if 'restore' in UM: r = np.asarray(UM['restore'][s]) > 0; ph[s] = (mv | sv) & r; mv &= ~r; sv &= ~r
        if 'gen' in UM: mv |= np.asarray(UM['gen'][s]) > 0
        if ph is not None: ph[s] = ((np.asarray(ph[s]) > 0) | ((np.asarray(UM['ghost'][s]) > 0) if 'ghost' in UM else False)) & ~mv & ~sv
        m[s] = mv; se[s] = sv
    se.flush(); del se; SKYP = WK + "/mask_sky_eff.npy"
    if ph is not None: ph.flush(); del ph; print(PRE, "user edits applied:", len(ED), "boxes,", ", ".join(f"{k} {int(sum(int((np.asarray(v[y:y+1024]) > 0).sum()) for y in range(0, H, 1024)))} px" for k, v in UM.items()))
# 这两份蒙版只由本次的用户编辑派生：没有对应编辑时（如放弃返工、蒙版已还原）删掉旧的，免得原格式写出沿用过期蒙版
for name, used in (("mask_sky_eff.npy", bool(ED or UM)), ("mask_phantom.npy", 'restore' in UM)):
    if not used and os.path.exists(WK + "/" + name): os.remove(WK + "/" + name)
m.flush()
if not NOREV: pickle.dump(R, open(WK + "/review.pkl", "wb"))
print(PRE, "no review step (smooth-zone repairs only) |" if NOREV else "", "reviewed", len(R), "| first reviewer dust", int(nd), "| both agree -> repaired", na, "| missing verdicts", miss)
PHP = WK + "/mask_phantom.npy" if UM.get('restore') is not None and os.path.exists(WK + "/mask_phantom.npy") else ""
STABLE_ARGS = (["sky0=" + WK + "/mask_smooth.npy", "skyblock=" + (CAND if os.path.exists(CAND) else WK + "/mask_t2.npy")] if STABLE else [])
subprocess.run([sys.executable, "-IB", CODE + "/apply2.py", WK, WK + "/final.npy", "valid=" + WK + "/gate_full.npy", "sky=" + SKYP, "gen=" + WK + "/mask_t2.npy"] + (["phantom=" + PHP] if PHP else []) + STABLE_ARGS, check=True)
st = np.load(WK + "/final.npy", mmap_mode='r'); ms = np.load(SKYP, mmap_mode='r')
ch = out = ncomp = 0
for y in range(0, H, 1024):
    c = (np.asarray(o[y:y+1024]) != np.asarray(st[y:y+1024])).any(2); u = (np.asarray(ms[y:y+1024]) > 0) | (np.asarray(m[y:y+1024]) > 0)
    ch += int(c.sum()); out += int((c & ~u).sum()); ncomp += cv2.connectedComponents(u.astype(np.uint8), connectivity=8)[0] - 1
print("changed px", ch, "(%.3f%%)" % (100.0 * ch / (H * W)), "| outside masks", out, "| repaired spots ~", ncomp)
kw = {}; ex = []
with tifffile.TiffFile(nf.O) as t:
    tg = t.pages[0].tags
    if 282 in tg and 283 in tg:      # some scanners and editors write no resolution tags
        fr = lambda v: v[0] / v[1] if isinstance(v, tuple) else float(v)
        kw['resolution'] = (fr(tg[282].value), fr(tg[283].value))
        if 296 in tg: kw['resolutionunit'] = int(tg[296].value)
    if 270 in tg and str(tg[270].value).isascii(): kw['description'] = tg[270].value
    for code in (271, 272, 306, 315):      # Make, Model, DateTime, Artist: plain ASCII tags are carried over (Exif sub-IFD and maker notes are not; XMP keeps the shooting data)
        if code in tg and isinstance(tg[code].value, str) and tg[code].value.isascii(): ex.append((code, 's', 0, tg[code].value, True))
    if 274 in tg and int(tg[274].value) in range(2, 9): ex.append((274, 'H', 1, int(tg[274].value), True))   # orientation: pixels stay as stored
    for code, dt in ((700, 1), (33723, 7), (34675, 7)):
        if code in tg: v = bytes(tg[code].value); ex.append((code, dt, len(v), v, True))
if os.path.exists(OUT): raise SystemExit("exists: " + OUT)
emit('生成成片',86)
w = tifffile.memmap(OUT, shape=(H, W, 3), dtype=np.uint16, photometric='rgb', metadata=None, software='dust and scratch cleanup of the original scan', extratags=ex, **kw)
for y in range(0, H, 512):
    w[y:y+512] = st[y:y+512]
    end = min(y+512,H)
    emit('生成成片',86+8*end/H,end,H)
w.flush(); del w
emit('逐位核对',94)
r = tifffile.memmap(OUT, mode='r')
same = True
for y in range(0,H,1024):
    if not np.array_equal(r[y:y+1024],st[y:y+1024]):
        same = False
        break
    end = min(y+1024,H)
    emit('逐位核对',94+5*end/H,end,H)
with tifffile.TiffFile(OUT) as t: p = t.pages[0]; print("written", os.path.basename(OUT), p.shape, p.dtype, "icc", 34675 in p.tags, "res", p.tags[282].value if 282 in p.tags else None, "| verified identical:", same)
