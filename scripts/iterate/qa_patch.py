"""qa_patch.py L [minarea]  -> wk_L/qa_patch.pkl list of (z, dev, area, cx, cy, kind) for each repaired region of v4.npy: z = (mean inside - plane fitted to the surrounding ring) in units of its expected noise. Prints the worst."""
import sys, pickle, numpy as np, cv2
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from film_formats import detection_mean16
W=(__import__('os').environ['DUST_WORK'].rstrip('/')+'/')
def ell(r): return cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(2*r+1,2*r+1))
def run(L, minarea=40, flag=None):
    wk=W+f'wk_{L}/'; a=np.load(wk+'v4.npy',mmap_mode='r'); ms={k:np.load(wk+f'mask4_{k}.npy',mmap_mode='r') for k in ('sky','smo','gen')}
    U=(np.asarray(ms['sky'])|np.asarray(ms['smo'])|np.asarray(ms['gen'])).astype(np.uint8); H,Wd=U.shape
    n,lab,st,cen=cv2.connectedComponentsWithStats(U,connectivity=8); out=[]; bad=[]
    import glob
    EX=None
    for lp in glob.glob(wk+'loc_*.npy'):
        e=np.load(lp)>0; EX=e if EX is None else (EX|e)   # reviewer-confirmed masks: never dropped automatically, checked by eye instead
    for i in range(1,n):
        x,y,w,h,ar=st[i]
        if ar<minarea: continue
        m=24; x0=max(0,x-m); y0=max(0,y-m); x1=min(Wd,x+w+m); y1=min(H,y+h+m)
        g=detection_mean16(a[y0:y1,x0:x1]); gl=cv2.GaussianBlur(g,(0,0),2.0)
        ins=(lab[y0:y1,x0:x1]==i); allm=U[y0:y1,x0:x1]>0
        ring=(cv2.dilate(ins.astype(np.uint8),ell(12))>0)&~(cv2.dilate(allm.astype(np.uint8),ell(3))>0)
        if ring.sum()<80: continue
        yy,xx=np.nonzero(ring); A=np.c_[xx,yy,np.ones(len(xx))]; co,_,_,_=np.linalg.lstsq(A,gl[ring],rcond=None); res=gl[ring]-A@co; s=res.std()
        yi,xi=np.nonzero(ins); dev=float((gl[ins]-(np.c_[xi,yi,np.ones(len(xi))]@co)).mean())
        z=dev/(s/np.sqrt(max(1.0,ar/50.0))+1e-9)
        kind='sky' if ms['sky'][int(cen[i][1]),int(cen[i][0])] else ('smo' if ms['smo'][int(cen[i][1]),int(cen[i][0])] else 'gen')
        out.append((float(z),dev,int(ar),int(cen[i][0]),int(cen[i][1]),kind,float(s)))
        if abs(z)>=3 and abs(dev)>=0.008 and not (flag=='drop' and EX is not None and EX[y0:y1,x0:x1][ins].any()) and not (flag=='togen' and ar>300): bad.append(i)
    pickle.dump(out,open(wk+'qa_patch.pkl','wb'))
    if flag and bad:
        import os
        p=wk+f'mask5_{flag}.npy'; F=np.load(p) if os.path.exists(p) else np.zeros((H,Wd),np.uint8); F[np.isin(lab,bad)]=1; np.save(p,F)
    return out,len(bad)
if __name__=="__main__":
    flag=None; args=[]
    for v in sys.argv[1:]:
        if v.startswith('flag='): flag=v[5:]
        else: args.append(v)
    for L in args:
        o,nb=run(L,flag=flag); print(L,'regions',len(o),'patchy',nb,'flag',flag,flush=True)
