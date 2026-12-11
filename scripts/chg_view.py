"""Change overlay: python chg_view.py OUTDIR STAGE.npy zoom name:x:y:w:h ...  -> [before | after | after with changed pixels tinted]"""
import sys, numpy as np, cv2
import os
HERE = os.path.dirname(os.path.abspath(__file__))
if len(sys.argv) > 1 and os.path.isdir(sys.argv[1]) and os.path.exists(os.path.join(sys.argv[1], 'nf.py')): sys.argv.pop(1)   # old form with the scripts dir as first argument still works
sys.argv.insert(1, HERE); sys.path.insert(0, HERE); import nf
os.makedirs(sys.argv[2], exist_ok=True)
out = sys.argv[2]; st = np.load(sys.argv[3], mmap_mode='r'); f = int(sys.argv[4]); o = nf.orig()
for a in sys.argv[5:]:
    name,x,y,w,h = a.split(":"); x,y,w,h = map(int,(x,y,w,h))
    A = np.asarray(o[y:y+h, x:x+w]).astype(np.uint16); B = np.asarray(st[y:y+h, x:x+w]).astype(np.uint16)
    ch = (A != B).any(2)
    a8 = (A>>8).astype(np.uint8); b8 = (B>>8).astype(np.uint8)
    up = lambda im: cv2.resize(im, (w*f, h*f), interpolation=cv2.INTER_NEAREST)
    ov = up(a8).copy(); m = up(ch.astype(np.uint8))>0
    ov[m] = (0.35*ov[m] + 0.65*np.array([255,0,0])).astype(np.uint8)
    sep = np.full((h*f, 6, 3), 255, np.uint8); sep[:,:,1:] = 0
    nf.save(f"{out}/chg_{name}.jpg", np.hstack([up(a8), sep, up(b8), sep, ov]), 92)
    print(name, "changed px", int(ch.sum()))
