"""Before/after views: python qa_view.py OUTDIR STAGE.npy mode name:x:y:w:h ...   mode = img | enh | both"""
import sys, numpy as np, cv2
import os
HERE = os.path.dirname(os.path.abspath(__file__))
if len(sys.argv) > 1 and os.path.isdir(sys.argv[1]) and os.path.exists(os.path.join(sys.argv[1], 'nf.py')): sys.argv.pop(1)   # old form with the scripts dir as first argument still works
sys.argv.insert(1, HERE); sys.path.insert(0, HERE); import nf, rep
os.makedirs(sys.argv[2], exist_ok=True)
out = sys.argv[2]; st = np.load(sys.argv[3], mmap_mode='r'); mode = sys.argv[4]; o = nf.orig()
if mode not in ("img", "enh", "both"): sys.exit("mode must be img, enh or both, got: " + mode)
for a in sys.argv[5:]:
    name,x,y,w,h = a.split(":"); x,y,w,h = map(int,(x,y,w,h))
    P = 64
    xa,ya = max(0,x-P), max(0,y-P)
    I = np.asarray(o[ya:y+h+P, xa:x+w+P]).astype(np.float32)/65535.0
    J = np.asarray(st[ya:y+h+P, xa:x+w+P]).astype(np.float32)/65535.0
    sl = (slice(y-ya, y-ya+h), slice(x-xa, x-xa+w))
    sep = np.full((6,w,3),255,np.uint8); sep[:,:,1:]=0
    if mode in ("img","both"):
        nf.save(f"{out}/qa_{name}_img.jpg", np.vstack([(I[sl]*255).astype(np.uint8), sep, (J[sl]*255).astype(np.uint8)]), 93)
    if mode in ("enh","both"):
        ea = (rep.enhance(I)[sl]*255).astype(np.uint8); eb = (rep.enhance(J)[sl]*255).astype(np.uint8)
        cv2.imwrite(f"{out}/qa_{name}_enh.jpg", np.vstack([ea, np.full((6,w),255,np.uint8), eb]), [cv2.IMWRITE_JPEG_QUALITY, 90])
    ch = (np.abs(I[sl]-J[sl]).max(2)>0).mean()
    print(name, "changed frac", round(float(ch),4))
