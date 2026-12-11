import sys, os, numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import nf
o = nf.orig(); H, W, _ = o.shape
from tempfile import TemporaryDirectory
from pathlib import Path
from station_progress import emit
dest=Path(sys.argv[1])
with TemporaryDirectory(dir=dest.parent) as temp:
    stage=Path(temp)/'stage.npy'
    r=np.lib.format.open_memmap(stage,mode='w+',dtype=np.uint16,shape=(H,W,3))
    for y in range(0,H,512):
        r[y:y+512]=o[y:y+512]
        end=min(y+512,H)
        emit('读图',5*end/H,end,H)
    r.flush(); del r
    os.replace(stage,dest)
print("npy",(H,W,3))
