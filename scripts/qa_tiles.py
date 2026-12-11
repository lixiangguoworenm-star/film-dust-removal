"""QA tiles with coordinate rulers.  python qa_tiles.py WK STAGE.npy OUTDIR
Writes <id>_after.jpg for every tile and <id>_enh.jpg for tiles that contain sky, plus tiles.json."""
import sys, os, json, numpy as np, cv2
CODE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, CODE)
import nf, rep
WK, STAGE, OUT = sys.argv[1], sys.argv[2], sys.argv[3]
os.makedirs(OUT, exist_ok=True)
st = np.load(STAGE, mmap_mode='r'); H, W = st.shape[:2]
sv = np.load(WK + "/skyvalid.npy", mmap_mode='r')
TW, TH, SX, SY = 1400, 900, 1350, 860
LM, TM = 44, 22
def ruler(img, x0, y0):
    h, w = img.shape[:2]
    canvas = np.full((h + TM, w + LM, 3), 25, np.uint8); canvas[TM:, LM:] = img
    for X in range(0, w, 100):
        cv2.line(canvas, (LM + X, TM - 6), (LM + X, TM - 1), (255, 255, 0), 1)
        cv2.putText(canvas, str(X), (LM + X + 2, TM - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (255, 255, 0), 1, cv2.LINE_AA)
    for Y in range(0, h, 100):
        cv2.line(canvas, (LM - 6, TM + Y), (LM - 1, TM + Y), (255, 255, 0), 1)
        cv2.putText(canvas, str(Y), (2, TM + Y + 12), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (255, 255, 0), 1, cv2.LINE_AA)
    return canvas
tiles = []
xs = list(range(0, W - TW, SX)) + [W - TW]; ys = list(range(0, H - TH, SY)) + [H - TH]
P = 64
for r, y in enumerate(ys):
    for c, x in enumerate(xs):
        tid = f"T{r:02d}_{c:02d}"
        ya, xa = max(0, y - P), max(0, x - P)
        J = np.asarray(st[ya:min(H, y + TH + P), xa:min(W, x + TW + P)]).astype(np.float32) / 65535.0
        sl = (slice(y - ya, y - ya + TH), slice(x - xa, x - xa + TW))
        img = (np.clip(J[sl], 0, 1) * 255).astype(np.uint8)
        nf.save(f"{OUT}/{tid}_after.jpg", ruler(img, x, y), 92)
        skyfrac = float((np.asarray(sv[y:y + TH, x:x + TW]) > 0).mean())
        if skyfrac > 0.03:
            e = (rep.enhance(J)[sl] * 255).astype(np.uint8)
            cv2.imwrite(f"{OUT}/{tid}_enh.jpg", cv2.cvtColor(ruler(np.dstack([e, e, e]), x, y), cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 88])
        tiles.append(dict(id=tid, x=x, y=y, w=TW, h=TH, sky=round(skyfrac, 3)))
json.dump(dict(lm=LM, tm=TM, tiles=tiles), open(OUT + "/tiles.json", "w"))
print("tiles", len(tiles), "with sky", sum(t['sky'] > 0.03 for t in tiles), "pure sky(>0.97)", sum(t['sky'] > 0.97 for t in tiles), "no sky", sum(t['sky'] <= 0.03 for t in tiles))
