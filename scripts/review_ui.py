"""review_ui.py BEFORE.tif AFTER.tiff OUTDIR [NAME]

Builds a self-contained zoomable before/after review page for ONE image (open OUTDIR/index.html in a browser, no server needed):
  - both images cut into JPEG tiles at several zoom levels (works for 100+ megapixel scans, streamed, low memory)
  - regions.js: boxes of every place where AFTER differs from BEFORE (the repairs), so the reviewer can step through them
  - index.html: synced left/right panes, zoom up to 800 %, blink, contrast boost, box marking with a category and a note,
    export of the marks as findings JSON (same schema as references/review-protocol.md) for the rework round.
The images must have the same pixel size. Nothing is written outside OUTDIR."""
import sys, os, json, shutil, time, numpy as np, cv2
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import cms
from overview import pixels, to16
TILE=512; Q=90
def to8(z):
    z=z[...,:3] if z.ndim==3 else np.repeat(z[...,None],3,2)
    return (z.astype(np.float32)/257.+0.5).clip(0,255).astype(np.uint8) if z.dtype==np.uint16 else z.astype(np.uint8)
def tiles(img, d):
    os.makedirs(d, exist_ok=True); H,W=img.shape[:2]
    for y in range(0,H,TILE):
        for x in range(0,W,TILE): cv2.imwrite(f'{d}/{x//TILE}_{y//TILE}.jpg', img[y:y+TILE,x:x+TILE,::-1], [cv2.IMWRITE_JPEG_QUALITY,Q])
def main():
    bp,ap,out=sys.argv[1:4]; build(bp,ap,out,sys.argv[4] if len(sys.argv)>4 else None)
def build(bp,ap,out,name=None):
    name=name or os.path.splitext(os.path.basename(ap))[0]
    os.makedirs(out,exist_ok=True)
    from native_output import preview_pixels
    region=os.environ.get('NF_REGION_SOURCE')
    with pixels(bp,out) as (B,bi), preview_pixels(ap,out) as (A,ai), (preview_pixels(region,out) if region else _none()) as R:
        return build_tiles(bp,ap,out,name,B,bi,A,ai,R)

import contextlib
@contextlib.contextmanager
def _none(): yield None

def build_tiles(bp,ap,out,name,B,bi,A,ai,R=None):
    if B.shape[:2]!=A.shape[:2]: sys.exit(f'size differs: {B.shape} vs {A.shape}')
    H,W=A.shape[:2]; os.makedirs(out, exist_ok=True); cv=cms.to_srgb(cms.icc_of(bp))   # tiles show the scan's real colours (its ICC -> sRGB)
    half={'b':np.zeros(((H+1)//2,(W+1)//2,3),np.uint8),'a':np.zeros(((H+1)//2,(W+1)//2,3),np.uint8)}
    negative=os.environ.get('NF_POLARITY')=='negative'
    if negative:
        from film_formats import detect_values
        step=max(1,max(H,W)//256)
        sample=detect_values(to16(B[::step,::step],bi).astype(np.float32)/65535)
        black,white=np.percentile(sample.mean(2),[1,99])
        for k in ('pos_b','pos_a'): half[k]=np.empty_like(half['b'])
    ds=4; chg=np.zeros(((H+ds-1)//ds,(W+ds-1)//ds),np.uint8); thr=1500
    for k in half: os.makedirs(f'{out}/t/{k}/0', exist_ok=True)
    for y in range(0,H,TILE):
        sb=to16(B[y:y+TILE],bi); sa=to16(A[y:y+TILE],ai)
        sr=sa if R is None else to16(R[0][y:y+TILE],R[1])   # 有损成片：修补区域按编码前母版计算
        d=np.abs(sb.astype(np.int32)-sr.astype(np.int32)).max(2)>thr
        hh,ww=d.shape; ph=(-hh)%ds; pw=(-ww)%ds; d=np.pad(d,((0,ph),(0,pw))); chg[y//ds:y//ds+d.shape[0]//ds]=d.reshape(d.shape[0]//ds,ds,d.shape[1]//ds,ds).any((1,3))
        for k in half:
            s=sb if k.endswith('b') else sa
            if k.startswith('pos_'):
                positive=detect_values(s.astype(np.float32)/65535)
                s8=np.rint(np.clip((positive-black)/max(white-black,.005),0,1)*255).astype(np.uint8)
            else: s8=cv(to8(s))
            for x in range(0,W,TILE): cv2.imwrite(f'{out}/t/{k}/0/{x//TILE}_{y//TILE}.jpg', s8[:,x:x+TILE,::-1], [cv2.IMWRITE_JPEG_QUALITY,Q])
            e=cv2.resize(s8,((W+1)//2,(s8.shape[0]+1)//2),interpolation=cv2.INTER_AREA); half[k][y//2:y//2+e.shape[0]]=e
        print(f'tiles {min(H,y+TILE)}/{H}', flush=True)
    levels=1
    while True:
        for k in half: tiles(half[k], f'{out}/t/{k}/{levels}')
        levels+=1
        if max(half['a'].shape[:2])<=TILE: break
        for k in half: half[k]=cv2.resize(half[k],((half[k].shape[1]+1)//2,(half[k].shape[0]+1)//2),interpolation=cv2.INTER_AREA)
    # repaired regions: changed pixels grouped (marks closer than ~24 px belong together)
    g=cv2.dilate(chg,cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(7,7))); n,lab,st,_=cv2.connectedComponentsWithStats(g,connectivity=8)
    regs=[]
    for i in range(1,n):
        ys,xs=np.nonzero((lab[st[i,1]:st[i,1]+st[i,3],st[i,0]:st[i,0]+st[i,2]]==i)&(chg[st[i,1]:st[i,1]+st[i,3],st[i,0]:st[i,0]+st[i,2]]>0))
        if not len(xs): continue
        x0=(st[i,0]+xs.min())*ds; y0=(st[i,1]+ys.min())*ds; x1=(st[i,0]+xs.max()+1)*ds; y1=(st[i,1]+ys.max()+1)*ds
        regs.append([int(x0),int(y0),int(min(W,x1)-x0),int(min(H,y1)-y0),int(len(xs))*ds*ds])
    regs.sort(key=lambda r:(r[1]//600,r[0]))
    meta=dict(name=name,negative=negative,built=time.strftime('%Y%m%d%H%M%S'),width=int(W),height=int(H),tile=TILE,levels=levels,before=os.path.basename(bp),after=os.path.basename(ap),regions=regs,
              orientation=int(os.environ.get('NF_ORIENTATION') or 1))
    if R is not None:
        meta['lossy_note']='成片按原格式再压缩交付：修补框按编码前母版标出；交付文件整幅都有细微的压缩误差，逐像素证明只到再压缩之前。'
    open(f'{out}/meta.js','w',encoding='utf-8').write('window.META='+json.dumps(meta,ensure_ascii=False)+';')
    shutil.copy(os.path.join(os.path.dirname(os.path.abspath(__file__)),'..','assets','review-viewer.html'), f'{out}/index.html')
    shutil.copy(os.path.join(os.path.dirname(os.path.abspath(__file__)),'..','assets','review-station.html'), f'{out}/strength.html')   # opened as strength.html?embed=level
    print(f'REVIEW_UI_DONE {name}: {W}x{H}, {levels} levels, {len(regs)} repaired regions -> {out}/index.html')
    return meta
if __name__=='__main__': main()
