"""audit_pack.py - the check sheets a REVIEWER looks at for one image (the reviewer never changes pixels).

  audit_pack.py WK OUTDIR NAME [--regions N] [--tiles N]      (NF_ORIG = original; WK/final.npy = current result)

Writes into OUTDIR:
  修补检查_01.jpg ...  the largest repairs, 6 per sheet. Each: original | result | result with contrast x4, the repair
                       outlined in cyan, labelled "#k (x,y) w x h". Look for real detail removed and for bad patches.
  搜查_01.jpg ...      1:1 tiles of the result where bright leftovers are most likely (ranked by a speck count), plain on
                       top and contrast x4 below, with rulers in ABSOLUTE image coordinates (no adding of offsets needed).
  index.json           every repair region and every tile with its score, which ones were packed, and the image size.
Coordinates everywhere are full-image pixels: x to the right, y down, box = top-left corner + width x height."""
import sys, os, json, numpy as np, cv2
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import nf, cms
from film_formats import detect_values

def arg(k, d):
    a = sys.argv
    if k in a: i = a.index(k); v = a[i + 1]; del a[i:i + 2]; return v
    return d
NREG = int(arg('--regions', 24)); NTILE = int(arg('--tiles', 16))
WK, OUT, NAME = sys.argv[1:4]
os.makedirs(OUT, exist_ok=True)
o = nf.orig(); r = np.load(os.path.join(WK, 'final.npy'), mmap_mode='r'); H, W = r.shape[:2]
cv = cms.for_orig()
def to8(a):
    if os.environ.get('NF_POLARITY')=='negative': return np.rint(detect_values(a.astype(np.float32)/65535)*255).astype(np.uint8)
    return cv((np.asarray(a).astype(np.float32) / 257.0 + 0.5).clip(0, 255).astype(np.uint8))
def boost(a8, med): return np.clip((a8.astype(np.float32) - med) * 4 + 128, 0, 255).astype(np.uint8)
def label(img, text, scale=0.5):
    (tw, th), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, 1)
    cv2.rectangle(img, (0, 0), (tw + 10, th + 10), (0, 0, 0), -1); cv2.putText(img, text, (5, th + 5), cv2.FONT_HERSHEY_SIMPLEX, scale, (255, 255, 255), 1, cv2.LINE_AA)

# ---- where the result differs from the original: 4x4 blocks, merged with their neighbours (as on the review page)
B = 4; h4, w4 = (H + B - 1) // B, (W + B - 1) // B; cnt = np.zeros((h4, w4), np.int32)
for y in range(0, H, 1024):
    y1 = min(H, y + 1024); c = (np.asarray(o[y:y1]) != np.asarray(r[y:y1])).any(2).astype(np.int32)
    ph, pw = (-c.shape[0]) % B, (-c.shape[1]) % B
    if ph or pw: c = np.pad(c, ((0, ph), (0, pw)))
    cnt[y // B:y // B + c.shape[0] // B] = c.reshape(c.shape[0] // B, B, c.shape[1] // B, B).sum((1, 3))
n, lab, stats, _ = cv2.connectedComponentsWithStats(cv2.dilate((cnt > 0).astype(np.uint8), np.ones((5, 5), np.uint8)), connectivity=8)
px = np.bincount(lab.ravel(), weights=cnt.ravel(), minlength=n)
regs = []
for i in range(1, n):
    if px[i] <= 0: continue
    x, y, w, h = (int(v) * B for v in stats[i, :4]); regs.append({'x': x, 'y': y, 'w': min(w, W - x), 'h': min(h, H - y), 'px': int(px[i])})
regs.sort(key=lambda d: -d['px'])
for k, d in enumerate(regs): d['k'] = k + 1

# ---- sheets of the largest repairs
P = 200; CELL_W = 3 * P + 12; CELLS = 6; sheets = []
def cell(d):
    cx, cy = d['x'] + d['w'] // 2, d['y'] + d['h'] // 2; side = int(min(360, max(96, max(d['w'], d['h']) + 48)))
    x0 = max(0, min(W - side, cx - side // 2)); y0 = max(0, min(H - side, cy - side // 2)); x1, y1 = min(W, x0 + side), min(H, y0 + side)
    A = to8(o[y0:y1, x0:x1]); R = to8(r[y0:y1, x0:x1]); med = np.median(A.reshape(-1, 3), 0); f = P / max(x1 - x0, y1 - y0)
    panels = []
    for a, name in ((A, 'original'), (R, 'result'), (boost(R, med), 'result x4')):
        t = cv2.resize(a, (int((x1 - x0) * f), int((y1 - y0) * f)), interpolation=cv2.INTER_NEAREST if f >= 1 else cv2.INTER_AREA)[:, :, ::-1].copy()
        t = cv2.copyMakeBorder(t, 0, P - t.shape[0], 0, P - t.shape[1], cv2.BORDER_CONSTANT, value=(30, 30, 30))
        bx0, by0 = int((d['x'] - x0) * f), int((d['y'] - y0) * f); bx1, by1 = int((d['x'] - x0 + d['w']) * f), int((d['y'] - y0 + d['h']) * f)
        cv2.rectangle(t, (max(0, bx0 - 2), max(0, by0 - 2)), (min(P - 1, bx1 + 1), min(P - 1, by1 + 1)), (255, 220, 0), 1); label(t, name, 0.42); panels.append(t)
        panels.append(np.full((P, 6, 3), 255, np.uint8))
    body = np.hstack(panels[:-1]); head = np.full((26, body.shape[1], 3), 20, np.uint8)
    cv2.putText(head, f"#{d['k']}  ({d['x']},{d['y']})  {d['w']}x{d['h']}  changed {d['px']} px" + ('  (middle part only)' if max(d['w'], d['h']) + 48 > 360 else ''), (6, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1, cv2.LINE_AA)
    return np.vstack([head, body])
top = regs[:NREG]
for s0 in range(0, len(top), CELLS):
    cs = [cell(d) for d in top[s0:s0 + CELLS]]
    while len(cs) % 2: cs.append(np.full_like(cs[0], 255))
    rows = [np.hstack([cs[i], np.full((cs[i].shape[0], 14, 3), 255, np.uint8), cs[i + 1]]) for i in range(0, len(cs), 2)]
    sheet = np.vstack(sum(([rw, np.full((14, rw.shape[1], 3), 255, np.uint8)] for rw in rows), [])[:-1])
    f = os.path.join(OUT, '修补检查_%02d.jpg' % (len(sheets) + 1)); cv2.imwrite(f, sheet, [cv2.IMWRITE_JPEG_QUALITY, 90]); sheets.append({'file': os.path.basename(f), 'regions': [d['k'] for d in top[s0:s0 + CELLS]]})

# ---- 1:1 tiles of the result, ranked by how many neutral bright specks they hold (leftovers, or real glints: the reviewer judges)
TW, TH = 900, 600; SX, SY = 860, 560; LM, TM = 46, 22
xs = list(range(0, max(1, W - TW), SX)) + [max(0, W - TW)]; ys = list(range(0, max(1, H - TH), SY)) + [max(0, H - TH)]
xs = sorted(set(xs)); ys = sorted(set(ys)); tiles = []
ker = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15))
for ty in ys:
    for tx in xs:
        a = detect_values(r[ty:ty + TH, tx:tx + TW].astype(np.float32)/65535).min(2)
        th = a - cv2.morphologyEx(a, cv2.MORPH_OPEN, ker); med = float(np.median(th)); sig = 1.4826 * float(np.median(np.abs(th - med))) + 1e-6
        m = (th > med + 6 * sig).astype(np.uint8); k, _, st2, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
        score = int(sum(1 for i in range(1, k) if 2 <= st2[i, 4] <= 400))
        tiles.append({'x': int(tx), 'y': int(ty), 'w': int(min(TW, W - tx)), 'h': int(min(TH, H - ty)), 'score': score})
order = sorted(range(len(tiles)), key=lambda i: -tiles[i]['score']); packed = []
def ruler(img, x0, y0):
    h, w = img.shape[:2]; c = np.full((h + TM, w + LM, 3), 25, np.uint8); c[TM:, LM:] = img
    for X in range((x0 // 100 + 1) * 100 - x0 if x0 % 100 else 0, w, 100):
        cv2.line(c, (LM + X, TM - 6), (LM + X, TM - 1), (0, 255, 255), 1); cv2.putText(c, str(x0 + X), (LM + X + 2, TM - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.36, (0, 255, 255), 1, cv2.LINE_AA)
    for Y in range((y0 // 100 + 1) * 100 - y0 if y0 % 100 else 0, h, 100):
        cv2.line(c, (LM - 6, TM + Y), (LM - 1, TM + Y), (0, 255, 255), 1); cv2.putText(c, str(y0 + Y), (1, TM + Y + 12), cv2.FONT_HERSHEY_SIMPLEX, 0.36, (0, 255, 255), 1, cv2.LINE_AA)
    return c
for j, i in enumerate(order[:NTILE]):
    t = tiles[i]; R = to8(r[t['y']:t['y'] + t['h'], t['x']:t['x'] + t['w']]); med = np.median(R.reshape(-1, 3), 0)
    top_ = ruler(R[:, :, ::-1].copy(), t['x'], t['y']); bot = ruler(boost(R, med)[:, :, ::-1].copy(), t['x'], t['y'])
    label(top_, f"result 1:1  x {t['x']}-{t['x'] + t['w']}  y {t['y']}-{t['y'] + t['h']}"); label(bot, 'the same, contrast x4')
    f = os.path.join(OUT, '搜查_%02d.jpg' % (j + 1)); cv2.imwrite(f, np.vstack([top_, np.full((8, top_.shape[1], 3), 255, np.uint8), bot]), [cv2.IMWRITE_JPEG_QUALITY, 90])
    t['file'] = os.path.basename(f); packed.append(i)
json.dump({'image': NAME, 'width': W, 'height': H, 'regions_total': len(regs), 'regions_packed': len(top), 'regions': regs[:200], 'repair_sheets': sheets,
           'tiles_total': len(tiles), 'tiles_packed': len(packed), 'tiles': [tiles[i] for i in order], 'note': 'all coordinates are full-image pixels'},
          open(os.path.join(OUT, 'index.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
print(f'AUDIT_PACK {NAME}: {len(sheets)} repair sheet(s) with the {len(top)} largest of {len(regs)} repaired regions; {len(packed)} of {len(tiles)} tiles (highest speck count first) -> {OUT}')
