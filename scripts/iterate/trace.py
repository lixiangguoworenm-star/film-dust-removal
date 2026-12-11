"""Trace a thin bright line from a seed point in both directions.  python trace.py L x y dx dy [maxlen]"""
import sys, numpy as np, cv2, tifffile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from film_formats import detect_values
W=__import__('os').environ['DUST_WORK'].rstrip('/')
names={l.split(None,1)[0]:l.split(None,1)[1].strip().replace('_除尘.tiff','') for l in open(W+'/map.txt') if l.strip()}
def trace(L,x,y,dx,dy,maxlen=1500,verbose=True):
    o=tifffile.memmap(__import__('os').environ['DUST_ROOT'].rstrip('/')+f'/成片/{names[L]}_除尘.tiff'); H,Wd=o.shape[:2]
    R=maxlen+80; xa,xb,ya,yb=max(0,int(x-R)),min(Wd,int(x+R)),max(0,int(y-R)),min(H,int(y+R))
    if abs(dx)<0.3: xa,xb=max(0,int(x-300)),min(Wd,int(x+300))
    if abs(dy)<0.3: ya,yb=max(0,int(y-300)),min(H,int(y+300))
    I=detect_values(o[ya:yb,xa:xb].astype(np.float32)/65535).mean(2)
    hp=I-cv2.GaussianBlur(I,(0,0),2.0); sig=cv2.blur(np.abs(hp),(65,65))*1.2533+1e-5
    out=[]
    for sgn in(+1,-1):
        d=np.array([dx,dy],np.float32); d/=np.linalg.norm(d); d*=sgn
        p=np.array([x-xa,y-ya],np.float32); weak=0; step=6
        for i in range(int(maxlen/step)):
            if i>0 or sgn>0: pass
            n=np.array([-d[1],d[0]])
            ts=np.arange(-6,7); us=np.arange(-9,10)
            px=p[0]+ts[None,:]*d[0]+us[:,None]*n[0]; py=p[1]+ts[None,:]*d[1]+us[:,None]*n[1]
            if px.min()<1 or py.min()<1 or px.max()>I.shape[1]-2 or py.max()>I.shape[0]-2: break
            P=cv2.remap(I,px.astype(np.float32),py.astype(np.float32),cv2.INTER_LINEAR).mean(1)
            c=9+int(np.argmax(P[7:12]))-2
            ridge=P[c]-0.5*(P[c-6:c-3].mean()+P[c+4:c+7].mean())
            s=float(sig[int(p[1]),int(p[0])]); z=ridge/(s*np.sqrt(1/13+1/78))
            if z>=2.5: p=p+(c-9)*n*0.7; weak=0
            else: weak+=1
            out.append((sgn*i*step,float(p[0]+xa),float(p[1]+ya),float(z)))
            if weak>=10: break
            p=p+d*step
    out.sort(); 
    segs=[]; cur=None
    for s,px_,py_,z in out:
        if z>=2.5:
            if cur is None: cur=[(px_,py_,z)]
            else: cur.append((px_,py_,z))
            gap=0
        elif cur is not None:
            gap+=1
            if gap>4: segs.append(cur); cur=None
    if cur: segs.append(cur)
    if verbose:
        for sg in segs:
            if len(sg)>=3: print(f"  seg n={len(sg)} ({sg[0][0]:.0f},{sg[0][1]:.0f}) -> ({sg[-1][0]:.0f},{sg[-1][1]:.0f}) zmed={np.median([q[2] for q in sg]):.1f}")
    return segs
if __name__=="__main__":
    L=sys.argv[1]; a=[float(v) for v in sys.argv[2:6]]; ml=int(sys.argv[6]) if len(sys.argv)>6 else 1500
    print(L,a); trace(L,*a,maxlen=ml)
