"""Build wk_L/mask_extra.npy (generic repair) and wk_L/mask_extra_sky.npy (sky repair) from a JSON spec.  python extra_mask.py SPEC.json [letters]"""
import sys, os, json, numpy as np, cv2, tifffile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from film_formats import detect_values
sys.path.insert(0,__import__('os').path.dirname(__import__('os').path.abspath(__file__))); sys.path.insert(0,os.path.join(os.path.dirname(os.path.abspath(__file__)),'..'))
os.environ.setdefault('NF_ORIG','x')
import det, trace as TR
W=__import__('os').environ['DUST_WORK'].rstrip('/')
names={l.split(None,1)[0]:l.split(None,1)[1].strip().replace('_除尘.tiff','') for l in open(W+'/map.txt') if l.strip()}
spec=json.load(open(sys.argv[1])); only=sys.argv[2] if len(sys.argv)>2 else None
k5=cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(5,5))
def ell(d): return cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(d,d))
def lum_win(o,xa,ya,xb,yb): return detect_values(o[ya:yb,xa:xb].astype(np.float32)/65535)
def track(I,sig,axis,p0,p1,slope,half=7,along=6,zlo=2.0,zhi=4.0):
    """track a thin bright ridge.  axis='v': runs along y from p0=(x,y0) to y1=p1, x drifts by slope; axis='h': along x. returns list of (x,y) centre points that are 'on'."""
    pts=[]; zs=[]
    if axis=='v':
        x0,y0=p0; y1=p1
        for y in range(y0,y1):
            xc=int(round(x0+slope*(y-y0)))
            ya,yb=max(0,y-along),min(I.shape[0],y+along+1)
            if xc-half-4<0 or xc+half+5>I.shape[1] or y<0 or y>=I.shape[0]: continue
            P=I[ya:yb,xc-half-4:xc+half+5].mean(0)
            r=P[4:-4]-0.5*(P[:-8]+P[8:]); j=int(np.argmax(r)); z=r[j]/(sig[y,xc]*np.sqrt(1.5/(yb-ya)))
            pts.append((xc-half+j,y)); zs.append(z)
    else:
        x0,y0=p0; x1=p1
        for x in range(x0,x1):
            yc=int(round(y0+slope*(x-x0)))
            xa,xb=max(0,x-along),min(I.shape[1],x+along+1)
            if yc-half-4<0 or yc+half+5>I.shape[0] or x<0 or x>=I.shape[1]: continue
            P=I[yc-half-4:yc+half+5,xa:xb].mean(1)
            r=P[4:-4]-0.5*(P[:-8]+P[8:]); j=int(np.argmax(r)); z=r[j]/(sig[yc,x]*np.sqrt(1.5/(xb-xa)))
            pts.append((x,yc-half+j)); zs.append(z)
    zs=np.array(zs); on=zs>=zlo
    # hysteresis along the run: keep 'on' runs (gaps<=6 bridged) that contain a z>=zhi sample
    keep=np.zeros(len(zs),bool); i=0
    while i<len(zs):
        if not on[i]: i+=1; continue
        j=i; last=i
        while j<len(zs) and (on[j] or j-last<=6):
            if on[j]: last=j
            j+=1
        if zs[i:last+1].max()>=zhi and last-i>=6: keep[i:last+1]=True
        i=last+1
    return [p for p,k in zip(pts,keep) if k]
for L,items in spec.items():
    if only and L not in only: continue
    o=tifffile.memmap(__import__('os').environ['DUST_ROOT'].rstrip('/')+f'/成片/{names[L]}_除尘.tiff'); H,Wd=o.shape[:2]
    m=np.zeros((H,Wd),np.uint8); ms=np.zeros((H,Wd),np.uint8); info=[]
    for it in items:
        t=it['type']; tgt=ms if it.get('sky') else m
        if t=='edge':
            rows=it['rows']; x0,x1=max(0,it['x0']),min(Wd,it['x1']); P=60
            xa,xb=max(0,x0-P),min(Wd,x1+P)
            J=detect_values(o[H-rows-80:H,xa:xb].astype(np.float32)/65535)
            ref=cv2.blur(np.median(J[20:60],axis=0)[None,:,:],(31,1))[0]
            d=(J-ref[None]).min(2)
            f=np.zeros(J.shape[:2],bool); f[80:]=d[80:]>it.get('thr',0.10)
            lo=np.zeros_like(f); lo[78:]=d[78:]>it.get('thr_lo',0.05)
            n,lab=cv2.connectedComponents(lo.astype(np.uint8),connectivity=8); keep=np.unique(lab[f]); f=np.isin(lab,keep[keep>0])
            f=cv2.dilate(f.astype(np.uint8),k5)>0
            f[:, :x0-xa]=False; f[:, x1-xa:]=False
            tgt[H-rows-80:H,xa:xb]|=f.astype(np.uint8); info.append(('edge',int(f.sum())))
        elif t=='blob':
            x,y,r=it['x'],it['y'],it['r']; P=r+48
            xa,xb,ya,yb=max(0,x-P),min(Wd,x+P),max(0,y-P),min(H,y+P)
            J=lum_win(o,xa,ya,xb,yb)
            yy,xx=np.mgrid[ya:yb,xa:xb]; disk=(xx-x)**2+(yy-y)**2<=r*r; ring=~disk
            bg=np.median(J[ring],axis=0); sg=1.4826*np.median(np.abs(J[ring]-bg),axis=0)+1e-4
            z=np.abs(J-bg[None,None])/sg[None,None]
            f=(z.max(2)>it.get('k',4.0))&disk
            f=cv2.morphologyEx(f.astype(np.uint8),cv2.MORPH_CLOSE,k5)
            f=cv2.dilate(f,ell(it.get('dil',7)))>0
            tgt[ya:yb,xa:xb]|=f.astype(np.uint8); info.append(('blob',x,y,int(f.sum())))
        elif t=='line':
            pts=np.array(it['pts'],np.int32).reshape(-1,1,2); cv2.polylines(tgt,[pts],False,1,thickness=it.get('w',5),lineType=cv2.LINE_8); info.append(('line',len(it['pts'])))
        elif t=='disk':
            cv2.circle(tgt,(it['x'],it['y']),it['r'],1,-1); info.append(('disk',it['x'],it['y']))
        elif t=='dilate':
            x,y,r,d=it['x'],it['y'],it['r'],it['d']; P=r+2*d+4
            xa,xb,ya,yb=max(0,x-P),min(Wd,x+P),max(0,y-P),min(H,y+P)
            e=np.zeros((yb-ya,xb-xa),bool)
            for fn in ('mask_t2.npy','mask_smooth.npy'):
                e|=np.load(f'{W}/wk_{L}/{fn}',mmap_mode='r')[ya:yb,xa:xb]>0
            yy,xx=np.mgrid[ya:yb,xa:xb]; disk=(xx-x)**2+(yy-y)**2<=r*r
            n,lab=cv2.connectedComponents(e.astype(np.uint8),connectivity=8); ids=np.unique(lab[disk&e]); sel=np.isin(lab,ids[ids>0])
            f=cv2.dilate(sel.astype(np.uint8),ell(2*d+1))>0
            tgt[ya:yb,xa:xb]|=f.astype(np.uint8); info.append(('dilate',x,y,int(sel.sum()),int(f.sum())))
        elif t=='win':
            x0,x1,y0,y1=it['x0'],it['x1'],it['y0'],it['y1']; P=80
            xa,xb,ya,yb=max(0,x0-P),min(Wd,x1+P),max(0,y0-P),min(H,y1+P)
            J=lum_win(o,xa,ya,xb,yb)
            hp=det.highpass(J,2.0); sig=det.robust_sigma_map(hp,65); zmin=(hp/sig).min(2)
            bd=(cv2.GaussianBlur(J,(0,0),1.0)-cv2.GaussianBlur(J,(0,0),6.0)); zb=(bd/det.robust_sigma_map(bd,65)).min(2)
            hi,lo=it.get('hi',4.5),it.get('lo',2.0)
            f=det.hysteresis((zmin>hi)|(zb>hi),(zmin>lo)|(zb>lo))
            box=np.zeros_like(f); box[y0-ya:y1-ya,x0-xa:x1-xa]=True
            n,lab,st,_=cv2.connectedComponentsWithStats((f&box).astype(np.uint8),connectivity=8)
            ok=[i for i in range(1,n) if st[i,4]>=it.get('amin',6)]; f=np.isin(lab,ok)
            f=cv2.dilate(f.astype(np.uint8),ell(it.get('dil',7)))>0
            tgt[ya:yb,xa:xb]|=f.astype(np.uint8); info.append(('win',x0,y0,int(f.sum())))
        elif t=='trace':
            segs=TR.trace(L,it['x'],it['y'],it['dx'],it['dy'],maxlen=it.get('maxlen',1500),verbose=False); npx=0
            for sg in segs:
                if len(sg)<it.get('minseg',3): continue
                pts=np.array([[q[0],q[1]] for q in sg],np.int32).reshape(-1,1,2)
                # extend a little past both ends
                cv2.polylines(tgt,[pts],False,1,thickness=it.get('w',7),lineType=cv2.LINE_8); npx+=len(sg)*6
            info.append(('trace',it['x'],it['y'],len(segs),npx))
        elif t=='hookmark':
            xv,yt=it['xv'],it['yt']; xa,xb,ya,yb=max(0,xv-260),min(Wd,xv+60),max(0,yt-90),min(H,yt+240)
            J=lum_win(o,xa,ya,xb,yb); I=J.mean(2)
            hp=I-cv2.GaussianBlur(I,(0,0),2.0); sig=cv2.blur(np.abs(hp),(65,65))*1.2533+1e-5
            f=np.zeros(I.shape,np.uint8); X,Y=xv-xa,yt-ya; cnt={}
            P=track(I,sig,'h',(X-200,Y-9),X+5,0.0); cnt['h']=len(P)
            for (x,y) in P: f[max(0,y-2):y+3,x]=1
            P=track(I,sig,'v',(X,Y-8),Y+132,0.03); cnt['v']=len(P)
            for (x,y) in P: f[y,max(0,x-2):x+3]=1
            P=track(I,sig,'v',(X-3,Y-48),Y-16,0.0,half=6,zhi=3.0); cnt['tick']=len(P)
            for (x,y) in P: f[y,max(0,x-2):x+3]=1
            hp3=det.highpass(J,2.0); z3=(hp3/det.robust_sigma_map(hp3,65)).min(2)
            hk=det.hysteresis(z3>3.5,z3>1.5); box=np.zeros_like(hk); box[Y+138:Y+192,X-34:X+12]=True
            n,lab,st,_=cv2.connectedComponentsWithStats((hk&box).astype(np.uint8),connectivity=8)
            ok=[i for i in range(1,n) if st[i,4]>=8]; hk=np.isin(lab,ok); cnt['hook']=int(hk.sum())
            f|=hk.astype(np.uint8)
            f=cv2.dilate(f,ell(it.get('dil',5)))
            tgt[ya:yb,xa:xb]|=f; info.append(('hookmark',xv,yt,cnt,int(f.sum())))
    np.save(f'{W}/wk_{L}/mask_extra.npy',m); np.save(f'{W}/wk_{L}/mask_extra_sky.npy',ms); print(L,'gen px',int(m.sum()),'sky px',int(ms.sum())); [print('   ',i) for i in info]
