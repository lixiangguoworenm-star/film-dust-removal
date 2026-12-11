"""Preview repair on crops using the same code path as apply2 (GPT image + masks).  python preview.py OUT Z cols L:x0:y0:w:h[:gain] ...  -> before | after(new) sheet with rulers"""
import sys, os, numpy as np, cv2, tifffile
sys.path.insert(0,os.path.join(os.path.dirname(os.path.abspath(__file__)),'..')); os.environ.setdefault('NF_ORIG','x')
import rep
W=__import__('os').environ['DUST_WORK'].rstrip('/')
names={l.split(None,1)[0]:l.split(None,1)[1].strip().replace('_除尘.tiff','') for l in open(W+'/map.txt') if l.strip()}
SKY=['mask_smooth.npy','mask_sky3.npy','mask_extra_sky.npy']; GEN=['mask_t2.npy','mask_extra.npy','mask_rev3.npy']
def repaired(L,x0,y0,w,h,HALO=192):
    o=tifffile.memmap(__import__('os').environ['DUST_ROOT'].rstrip('/')+f'/成片/{names[L]}_除尘.tiff'); H,Wd=o.shape[:2]
    xa,ya,xb,yb=max(0,x0-HALO),max(0,y0-HALO),min(Wd,x0+w+HALO),min(H,y0+h+HALO)
    ms=np.zeros((yb-ya,xb-xa),bool); mg=np.zeros_like(ms)
    for f in SKY:
        p=f'{W}/wk_{L}/{f}'
        if os.path.exists(p): ms|=np.load(p,mmap_mode='r')[ya:yb,xa:xb]>0
    for f in GEN:
        p=f'{W}/wk_{L}/{f}'
        if os.path.exists(p): mg|=np.load(p,mmap_mode='r')[ya:yb,xa:xb]>0
    mg&=~ms
    I=o[ya:yb,xa:xb].astype(np.float32)/65535.0; J=I
    if ms.any():
        sv=np.load(f'{W}/wk_{L}/gate_full.npy',mmap_mode='r')[ya:yb,xa:xb]>0
        J=rep.repair(J,ms,src_valid=sv&~mg)
    if mg.any(): J=rep.repair_generic(J,mg,block=ms)
    out=I.copy(); mc=ms|mg; out[mc]=J[mc]
    sl=(slice(y0-ya,y0-ya+h),slice(x0-xa,x0-xa+w))
    return I[sl],out[sl],mc[sl]
def ruler(img,x0,y0,Z):
    h,w=img.shape[:2]; LM,TM=34,16
    c=np.full((h+TM,w+LM,3),30,np.uint8); c[TM:,LM:]=img
    for X in range((x0//10+1)*10,x0+w//Z,10):
        px=LM+(X-x0)*Z; big=X%50==0
        cv2.line(c,(px,TM-(7 if big else 3)),(px,TM-1),(0,255,255),1)
        if big: cv2.putText(c,str(X),(px+2,10),cv2.FONT_HERSHEY_SIMPLEX,0.33,(0,255,255),1)
    for Y in range((y0//10+1)*10,y0+h//Z,10):
        py=TM+(Y-y0)*Z; big=Y%50==0
        cv2.line(c,(LM-(7 if big else 3),py),(LM-1,py),(0,255,255),1)
        if big: cv2.putText(c,str(Y),(0,py+11),cv2.FONT_HERSHEY_SIMPLEX,0.33,(0,255,255),1)
    return c
if __name__=="__main__":
    out=sys.argv[1]; Z=float(sys.argv[2]); cols=int(sys.argv[3]); cells=[]
    for it in sys.argv[4:]:
        p=it.split(':'); L=p[0]; x0,y0,w,h=map(int,p[1:5]); g=float(p[5]) if len(p)>5 else 1.0
        b,a,mc=repaired(L,x0,y0,w,h)
        def u8(x): return np.clip(x*255*g,0,255).astype(np.uint8)[:,:,::-1]
        interp=cv2.INTER_NEAREST if Z>=1 else cv2.INTER_AREA
        B=cv2.resize(u8(b),None,fx=Z,fy=Z,interpolation=interp); A=cv2.resize(u8(a),None,fx=Z,fy=Z,interpolation=interp)
        if Z>=1: B=ruler(B,x0,y0,int(Z)); A=ruler(A,x0,y0,int(Z))
        c=np.concatenate([B,np.full((B.shape[0],4,3),255,np.uint8),A],1).copy()
        cv2.putText(c,f'{L} {x0},{y0} mask {int(mc.sum())}px',(40,30),cv2.FONT_HERSHEY_SIMPLEX,0.45,(0,255,0),1); cells.append(c)
    hh=max(c.shape[0] for c in cells); ww=max(c.shape[1] for c in cells)
    cells=[np.pad(c,((0,hh-c.shape[0]+4),(0,ww-c.shape[1]+4),(0,0)),constant_values=255) for c in cells]
    while len(cells)%cols: cells.append(np.zeros_like(cells[0]))
    img=np.concatenate([np.concatenate(cells[i:i+cols],1) for i in range(0,len(cells),cols)],0)
    cv2.imwrite(out,img,[cv2.IMWRITE_JPEG_QUALITY,93]); print(out,img.shape)
