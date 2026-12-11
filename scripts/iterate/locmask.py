"""locmask.py FINDINGS.json OUTPREFIX TAG idx...  local masks for reviewer leftover boxes on the current v4.npy: bright neutral residual comps that intersect the box and do not touch the border of the box expanded by 20 px.
Writes wk_L/loc_<TAG>.npy (uint8: 1 = sky-type repair, 2 = generic) and overlay sheets. Nothing is applied here."""
import sys, json, os, numpy as np, cv2
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from film_formats import detect_values
W=(__import__('os').environ['DUST_WORK'].rstrip('/')+'/')
F=json.load(open(sys.argv[1])); F=F['findings'] if isinstance(F,dict) else F; out=sys.argv[2]; tag=sys.argv[3]; idx=[int(a) for a in sys.argv[4:]]
def ell(r): return cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(2*r+1,2*r+1))
masks={}; cells=[]
for i in idx:
    f=F[i]; L=f['image']; a=np.load(W+f'wk_{L}/v4.npy',mmap_mode='r'); gate=np.load(W+f'wk_{L}/gate_full.npy',mmap_mode='r'); H,Wd=a.shape[:2]
    if L not in masks: lp=W+f'wk_{L}/loc_{tag}.npy'; masks[L]=np.load(lp) if os.path.exists(lp) else np.zeros((H,Wd),np.uint8)
    e=20; x0=max(0,f['x']-e); y0=max(0,f['y']-e); x1=min(Wd,f['x']+f['w']+e); y1=min(H,f['y']+f['h']+e)
    P=60; X0=max(0,x0-P); Y0=max(0,y0-P); X1=min(Wd,x1+P); Y1=min(H,y1+P)
    c=detect_values(np.asarray(a[Y0:Y1,X0:X1]).astype(np.float32)/65535.); cs=cv2.GaussianBlur(c,(0,0),1.2); g=cs.mean(2)
    bg=cv2.GaussianBlur(g,(0,0),10); d=g-bg; s=1.4826*np.median(np.abs(d-np.median(d)))
    for _ in range(2):
        g2=np.where(d>1.5*s,bg,g); bg=cv2.GaussianBlur(g2,(0,0),10); d=g-bg
    m=(d>float(os.environ.get("LM_T","2.0"))*s).astype(np.uint8); n,lab,st,cen=cv2.connectedComponentsWithStats(m,connectivity=8); keep=np.zeros_like(m); nk=0
    bgc=cv2.GaussianBlur(np.where((d>1.5*s)[...,None],cv2.GaussianBlur(cs,(0,0),10),cs),(0,0),10)
    for k in range(1,n):
        bx,by,bw,bh,ar=st[k]; gx,gy=bx+X0,by+Y0
        if ar<5: continue
        if not (gx<f['x']+f['w'] and gx+bw>f['x'] and gy<f['y']+f['h'] and gy+bh>f['y']): continue
        touch=(gx<=x0 and x0>0) or (gy<=y0 and y0>0) or (gx+bw>=x1 and x1<Wd) or (gy+bh>=y1 and y1<H)
        if touch and not os.environ.get('LM_NB'): continue
        exc=(cs-bgc)[lab==k].mean(0); wr=float(exc.min()/max(exc.max(),1e-6))
        if wr<float(os.environ.get('LM_WR','0.45')): continue
        keep[lab==k]=1; nk+=1
    keep=cv2.dilate(keep,ell(4)); ys,xs=np.nonzero(keep)
    gfrac=float((np.asarray(gate[Y0:Y1,X0:X1])>0)[cv2.dilate(keep,ell(20))>0].mean()) if len(ys) else 0
    kind=1 if gfrac>=0.75 else 2
    sub=masks[L][Y0:Y1,X0:X1]; sub[keep>0]=kind
    print(i,L,'comps',nk,'px',int(keep.sum()),'gate frac %.2f'%gfrac,'->','sky' if kind==1 else 'gen')
    bgv=cv2.GaussianBlur(c,(0,0),40); z=np.clip(bgv+(c-bgv)*2.5,0,1); im=(z*255).astype(np.uint8)[...,::-1].copy(); im2=im.copy(); im2[keep>0]=(0,0,255) if kind==1 else (255,0,255)
    row=np.hstack([cv2.resize(p,(380,380),interpolation=cv2.INTER_CUBIC) for p in (im,im2)]); cv2.putText(row,f'{i} {L}',(6,16),cv2.FONT_HERSHEY_SIMPLEX,0.5,(0,255,0),1); cells.append(row)
for L,M in masks.items(): np.save(W+f'wk_{L}/loc_{tag}.npy',M)
for k in range(0,len(cells),10):
    cs_=cells[k:k+10]+[np.zeros_like(cells[0])]*(10-len(cells[k:k+10])); cv2.imwrite(f'{out}{k//10}.jpg',np.vstack([np.hstack(cs_[r*2:r*2+2]) for r in range(5)]),[cv2.IMWRITE_JPEG_QUALITY,88])
