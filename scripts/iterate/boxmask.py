"""boxmask.py TAG OUT.jpg  L,x,y,w,h[,k[,clear]] ...   top-hat masks inside a box (robust next to strong edges): bright thin marks narrower than ~14 px.
Appends to wk_L/loc_<TAG>.npy (1 sky / 2 grain-copy). clear=1 first zeroes the tag mask within the box expanded by 110 px."""
import sys, os, numpy as np, cv2
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from film_formats import detect_values
W=(__import__('os').environ['DUST_WORK'].rstrip('/')+'/')
def ell(r): return cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(2*r+1,2*r+1))
tag=sys.argv[1]; out=sys.argv[2]; cells=[]
for a in sys.argv[3:]:
    p=a.split(','); L=p[0]; x,y,w,h=[int(v) for v in p[1:5]]; k=float(p[5]) if len(p)>5 else 3.5; clear=len(p)>6 and p[6]=='1'
    v=np.load(W+f'wk_{L}/'+os.environ.get('BM_SRC','v4')+'.npy',mmap_mode='r'); gate=np.load(W+f'wk_{L}/gate_full.npy',mmap_mode='r'); H,Wd=v.shape[:2]
    lp=W+f'wk_{L}/loc_{tag}.npy'; M=np.load(lp) if os.path.exists(lp) else np.zeros((H,Wd),np.uint8)
    if clear: M[max(0,y-110):y+h+110,max(0,x-110):x+w+110]=0
    P=70; X0=max(0,x-P); Y0=max(0,y-P); X1=min(Wd,x+w+P); Y1=min(H,y+h+P)
    c=detect_values(np.asarray(v[Y0:Y1,X0:X1]).astype(np.float32)/65535.); g=cv2.GaussianBlur(c.mean(2),(0,0),1.0)
    d=g-cv2.morphologyEx(g,cv2.MORPH_OPEN,ell(int(os.environ.get('BM_R','7')))); med=np.median(d); mad=1.4826*np.median(np.abs(d-med))
    m=(d>med+k*mad).astype(np.uint8); box=np.zeros_like(m); box[y-Y0:y-Y0+h,x-X0:x-X0+w]=1; m&=box
    n,lab,st,_=cv2.connectedComponentsWithStats(m,connectivity=8)
    for i in range(1,n):
        if st[i][4]<4: m[lab==i]=0
    m=cv2.dilate(m,ell(3)); gf=float((np.asarray(gate[Y0:Y1,X0:X1])>0)[cv2.dilate(m,ell(20))>0].mean()) if m.any() else 0
    kind=1 if gf>=0.75 else 2; M[Y0:Y1,X0:X1][m>0]=kind; np.save(lp,M)
    print(L,x,y,'px',int(m.sum()),'gate %.2f'%gf,'kind',kind)
    bg=cv2.GaussianBlur(c,(0,0),40); z=np.clip(bg+(c-bg)*2.5,0,1); im=(z*255).astype(np.uint8)[...,::-1].copy(); im2=im.copy(); im2[np.asarray(M[Y0:Y1,X0:X1])>0]=(255,0,255)
    cells.append(np.hstack([cv2.resize(q,(400,400),interpolation=cv2.INTER_CUBIC) for q in (im,im2)]))
cv2.imwrite(out,np.vstack(cells),[cv2.IMWRITE_JPEG_QUALITY,88])
