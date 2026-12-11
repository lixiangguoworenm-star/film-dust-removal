"""feat5.py LETTERS...  -> wk_L/feat5.pkl : per auto comp (S/H/N) extra safety features measured on v3 final.npy:
maxdim, dk = number of pixels within 6 px of the comp that are darker than the local background by > max(4 sigma, 0.012) (blurred 1.2), bn = same for brighter pixels OUTSIDE the comp's own 3px dilation (continuation of a bright line)."""
import sys, pickle, numpy as np, cv2
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from film_formats import detection_mean16
sys.path.insert(0,__import__('os').path.dirname(__import__('os').path.abspath(__file__))); import build4
W=build4.W
def ell(r): return cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(2*r+1,2*r+1))
def feats(a, c):
    H,Wd=a.shape[:2]; px,py=c['px'],c['py']; m=30
    x0=max(0,px.min()-m); x1=min(Wd,px.max()+m+1); y0=max(0,py.min()-m); y1=min(H,py.max()+m+1)
    g=detection_mean16(a[y0:y1,x0:x1]); g=cv2.GaussianBlur(g,(0,0),1.2)
    k=np.zeros(g.shape,np.uint8); k[py-y0,px-x0]=1
    d3=cv2.dilate(k,ell(3)); d6=cv2.dilate(k,ell(6)); d10=cv2.dilate(k,ell(10)); d24=cv2.dilate(k,ell(24))
    ring=(d24>0)&(d10==0); rv=g[ring]
    if rv.size<50: return dict(dk=999,bn=999,maxdim=0)
    bg=np.median(rv); sg=1.4826*np.median(np.abs(rv-bg)); t=max(4*sg,0.012)
    near=(d6>0)
    dk=int(((g<bg-t)&near).sum()); bn=int(((g>bg+t)&(d10>0)&(d3==0)).sum())
    dkr=float((rv<bg-t).mean())
    return dict(dk=dk,bn=bn,dkr=dkr,maxdim=int(max(np.ptp(px),np.ptp(py))+1),sg=float(sg))
if __name__=="__main__":
    for L in sys.argv[1:]:
        comps=build4.classify(L); a=np.load(W+f'wk_{L}/final.npy',mmap_mode='r'); out={}
        for i,c in enumerate(comps):
            if c['cls'] in 'SHN' and 'px' in c: out[i]=feats(a,c)
        pickle.dump(out,open(W+f'wk_{L}/feat5.pkl','wb'))
        n=len(out); md=sum(1 for f in out.values() if f['maxdim']>40); dk=sum(1 for f in out.values() if f['dk']>=6)
        hr=sum(1 for i in out if comps[i]['cls']=='H' and comps[i]['ring']<0.95)
        dem=sum(1 for i,f in out.items() if f['maxdim']>40 or f['dk']>=6 or (comps[i]['cls']=='H' and comps[i]['ring']<0.95))
        print(L,'auto',n,'maxdim>40',md,'dk>=6',dk,'H ring<.95',hr,'demoted',dem,flush=True)
