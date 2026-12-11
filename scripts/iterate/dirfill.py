"""dirfill.py L   after apply4: for wk_L/dir_mask.npy (white marks lying on a rope/wire), rebuild the low frequencies by interpolating ALONG the line direction
(found from the structure tensor of the surroundings), so the line stays continuous; the grain comes from the grain-copy repair already in v4.npy.
Only pixels of dir_mask are written (they are also inside the normal masks via a loc_*.npy file)."""
import sys, os, numpy as np, cv2
W=(__import__('os').environ['DUST_WORK'].rstrip('/')+'/')
def ell(r): return cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(2*r+1,2*r+1))
def bil(S,x,y):
    x0=int(np.floor(x)); y0=int(np.floor(y)); fx=x-x0; fy=y-y0
    return (S[y0,x0]*(1-fx)*(1-fy)+S[y0,x0+1]*fx*(1-fy)+S[y0+1,x0]*(1-fx)*fy+S[y0+1,x0+1]*fx*fy)
def run(L):
    wk=W+f'wk_{L}/'; mp=wk+'dir_mask.npy'
    if not os.path.exists(mp): return
    DM=np.load(mp); v=np.load(wk+'v4.npy',mmap_mode='r+'); H,Wd=DM.shape
    import json
    OV=json.load(open(wk+'dir_angle.json')) if os.path.exists(wk+'dir_angle.json') else []
    n,lab,st,_=cv2.connectedComponentsWithStats(cv2.dilate(DM,ell(8)),connectivity=8)
    DMall=np.zeros_like(DM)
    for k in ('sky','smo','gen'): DMall|=np.load(wk+f'mask4_{k}.npy')
    for i in range(1,n):
        x,y,w,h,_a=st[i]; P=90; X0=max(0,x-P); Y0=max(0,y-P); X1=min(Wd,x+w+P); Y1=min(H,y+h+P)
        M=(DM[Y0:Y1,X0:X1]>0)&(lab[Y0:Y1,X0:X1]==i); J=np.asarray(v[Y0:Y1,X0:X1]).astype(np.float32)/65535.
        blk=cv2.dilate(M.astype(np.uint8),ell(2))>0; val=(~blk).astype(np.float32)
        wv=cv2.GaussianBlur(val,(0,0),1.2); S=cv2.GaussianBlur(J*val[...,None],(0,0),1.2)/np.maximum(wv,1e-6)[...,None]
        g=S.mean(2); gx=cv2.Sobel(g,cv2.CV_32F,1,0,ksize=3); gy=cv2.Sobel(g,cv2.CV_32F,0,1,ksize=3)
        ring=(cv2.dilate(M.astype(np.uint8),ell(16))>0)&~(cv2.dilate(M.astype(np.uint8),ell(4))>0)
        jxx=float((gx*gx)[ring].sum()); jyy=float((gy*gy)[ring].sum()); jxy=float((gx*gy)[ring].sum())
        coh=np.hypot(jxx-jyy,2*jxy)/max(jxx+jyy,1e-12); phi=0.5*np.arctan2(2*jxy,jxx-jyy); th=phi+np.pi/2; d=(np.cos(th),np.sin(th))
        smooth=0.0; far=0
        for o in OV:   # [x, y, angle_deg or null, perpendicular smoothing sigma (0=off), far endpoint sampling (0/1)]
            ox,oy,oa=o[:3]
            if x<=ox<=x+w and y<=oy<=y+h:
                if oa is not None: th=np.radians(oa); d=(np.cos(th),np.sin(th)); coh=1.0
                if len(o)>3: smooth=float(o[3])
                if len(o)>4: far=int(o[4])
        print(L,'region at',(int(x+w/2),int(y+h/2)),'px',int(M.sum()),'line angle %.1f deg'%np.degrees(th),'coherence %.2f'%coh)
        if coh<0.25: print('  no clear line direction -> left as grain-copy repair'); continue
        hh,ww=M.shape; LF=np.zeros_like(J); ok=np.zeros(M.shape,bool)
        for py,px in zip(*np.nonzero(M)):
            ends=[]
            for sgn in (1,-1):
                for t in range(1,90):
                    qx=px+sgn*d[0]*t; qy=py+sgn*d[1]*t
                    if not (1<=qx<ww-2 and 1<=qy<hh-2): break
                    if not blk[int(round(qy)),int(round(qx))]:
                        if far:   # average 8 samples further out along the line: less endpoint noise (no streaks), skips the mark's halo
                            acc=[]
                            for k in range(2,10):
                                rx=qx+sgn*d[0]*k; ry=qy+sgn*d[1]*k
                                if 1<=rx<ww-2 and 1<=ry<hh-2 and not blk[int(round(ry)),int(round(rx))]: acc.append(bil(S,rx,ry))
                            if acc: ends.append((t+5.5,np.mean(acc,axis=0)))
                            break
                        qx+=sgn*d[0]; qy+=sgn*d[1]
                        if 1<=qx<ww-2 and 1<=qy<hh-2: ends.append((t+1,bil(S,qx,qy)))
                        break
            if len(ends)==2: a,b=ends[0][0],ends[1][0]; LF[py,px]=(b*ends[0][1]+a*ends[1][1])/(a+b); ok[py,px]=True
            elif len(ends)==1: LF[py,px]=ends[0][1]; ok[py,px]=True
        if smooth>0:   # remove streaks between neighbouring lines: blend the fill with the surroundings and blur lightly
            full=np.where(ok[...,None],LF,S); okv=(ok|~blk).astype(np.float32); wq=cv2.GaussianBlur(okv,(0,0),smooth)
            LF=cv2.GaussianBlur(full*okv[...,None],(0,0),smooth)/np.maximum(wq,1e-6)[...,None]
        mf=M.astype(np.float32); wj=cv2.GaussianBlur(mf,(0,0),1.2); HF=J-cv2.GaussianBlur(J*mf[...,None],(0,0),1.2)/np.maximum(wj,1e-6)[...,None]
        # grain: copy the high frequencies of a clean patch shifted along the line (falls back to the grain-copy repair's own grain)
        ys,xs=np.nonzero(M); pr=xs*d[0]+ys*d[1]; sh=float(pr.max()-pr.min())+10.0; HFc=J-S; anyb=cv2.dilate((DMall[Y0:Y1,X0:X1]>0).astype(np.uint8),ell(2))>0; nsh=0
        for py,px in zip(ys,xs):
            for sgn in (1,-1):
                qx=int(round(px+sgn*d[0]*sh)); qy=int(round(py+sgn*d[1]*sh))
                if 0<=qx<ww and 0<=qy<hh and not anyb[qy,qx]: HF[py,px]=HFc[qy,qx]; nsh+=1; break
        print('  grain from shifted clean patch for',nsh,'of',len(ys),'px')
        out=np.clip(LF+HF,0,1); sub=v[Y0:Y1,X0:X1]; sub[ok]=np.clip(np.rint(out[ok]*65535.),0,65535).astype(np.uint16)
    v.flush()
if __name__=="__main__":
    for L in sys.argv[1:]: run(L)
