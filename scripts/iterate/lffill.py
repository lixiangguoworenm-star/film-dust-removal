"""lffill.py L   after apply4/dirfill: for wk_L/lf_mask.npy (repairs in soft, out-of-focus areas or along the frame edge where the grain-copy repair left seams),
rebuild the low frequencies by inpainting the smoothed surroundings (Telea, uint16) and add grain mirrored from the nearest clean pixels.
Only pixels of lf_mask are written (they are also inside the normal masks via a loc_*.npy file)."""
import sys, os, numpy as np, cv2, tifffile
from scipy import ndimage as ndi
W=(__import__('os').environ['DUST_WORK'].rstrip('/')+'/'); D=(__import__('os').environ['DUST_ROOT'].rstrip('/')+'/')
def ell(r): return cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(2*r+1,2*r+1))
def run(L):
    wk=W+f'wk_{L}/'; mp=wk+'lf_mask.npy'
    if not os.path.exists(mp): return
    DM=np.load(mp); v=np.load(wk+'v4.npy',mmap_mode='r+'); H,Wd=DM.shape
    n,lab,st,_=cv2.connectedComponentsWithStats(cv2.dilate(DM,ell(8)),connectivity=8)
    ALL=np.zeros_like(DM)
    for k in ('sky','smo','gen'): ALL|=(np.load(wk+f'mask4_{k}.npy')>0).astype(np.uint8)
    SC=None
    if os.path.exists(wk+'lf_scratch.npy'):
        # scratch mode: inside lf_mask only the pixels of lf_scratch are refilled; the rest of lf_mask gets GPT's real pixels back
        SC=np.load(wk+'lf_scratch.npy'); mp=dict(l.split(' ',1) for l in open(W+'map.txt').read().strip().split('\n')); REF=tifffile.memmap(D+'成片/'+mp[L].strip(),mode='r')
    for i in range(1,n):
        x,y,w,h,_a=st[i]; P=70; X0=max(0,x-P); Y0=max(0,y-P); X1=min(Wd,x+w+P); Y1=min(H,y+h+P)
        M=(DM[Y0:Y1,X0:X1]>0)&(lab[Y0:Y1,X0:X1]==i)
        # also take the rim that the normal repair wrote just outside lf_mask (the build grows masks a little), so no line of the old repair is left
        rim=(ALL[Y0:Y1,X0:X1]>0)&(cv2.dilate(M.astype(np.uint8),ell(5))>0)&~M; deepmode=False
        if SC is not None:
            sc=(SC[Y0:Y1,X0:X1]>0)&M; keep=M&~sc
            if keep.any():
                sub=v[Y0:Y1,X0:X1]; ky,kx=np.nonzero(keep); sub[ky,kx]=np.asarray(REF[Y0:Y1,X0:X1,:3])[ky,kx]; deepmode=True
                print('  real pixels restored:',int(keep.sum()),'| refilled:',int(sc.sum()),'+ rim',int(rim.sum()))
            M=sc
        M=M|rim; J=np.asarray(v[Y0:Y1,X0:X1]).astype(np.float32)/65535.
        blk=cv2.dilate(M.astype(np.uint8),ell(2))>0
        # the scan's own dark frame edge is never a source for colour or grain (it is also never written: keep masks off it)
        if X0==0: blk[:, :16]=True
        if X1==Wd: blk[:, -16:]=True
        if Y0==0: blk[:3, :]=True
        if Y1==H: blk[-3:, :]|=~M[-3:, :]
        val=(~blk).astype(np.float32); sg=3.0
        wv=cv2.GaussianBlur(val,(0,0),sg); S=cv2.GaussianBlur(J*val[...,None],(0,0),sg)/np.maximum(wv,1e-6)[...,None]
        LF=np.zeros_like(J); m8=blk.astype(np.uint8)*255
        for c in range(3):
            u=np.clip(np.rint(S[...,c]*65535.),0,65535).astype(np.uint16); LF[...,c]=cv2.inpaint(u,m8,8,cv2.INPAINT_TELEA).astype(np.float32)/65535.
        full=np.where(blk[...,None],LF,S)
        if deepmode:
            # where the hole is deep (the frame's last rows: nothing real below), continue the surroundings along their own direction instead of straight down
            gray=cv2.GaussianBlur(full.mean(2),(0,0),2.0); gx=cv2.Sobel(gray,cv2.CV_32F,1,0,ksize=3); gy=cv2.Sobel(gray,cv2.CV_32F,0,1,ksize=3)
            kv=(cv2.erode(val,np.ones((5,5),np.uint8))>0).astype(np.float32); ws=np.maximum(cv2.GaussianBlur(kv,(0,0),14.0),1e-6)
            Jxx=cv2.GaussianBlur(gx*gx*kv,(0,0),14.0)/ws; Jxy=cv2.GaussianBlur(gx*gy*kv,(0,0),14.0)/ws; Jyy=cv2.GaussianBlur(gy*gy*kv,(0,0),14.0)/ws
            phi=0.5*np.arctan2(2*Jxy,Jxx-Jyy); coh=np.sqrt((Jxx-Jyy)**2+4*Jxy**2)/(Jxx+Jyy+1e-12)
            t=-np.sin(phi)/np.where(np.abs(np.cos(phi))<1e-3,1e-3,np.cos(phi))          # dx per row along the lines of equal brightness
            slope=np.clip(t,-2.5,2.5)*np.clip((coh-0.15)/0.3,0,1)*np.clip(3.5-np.abs(t),0,1)
            # the directional extension is used only in holes that are open towards the frame's end and wide (a single scratch sticking up has real pixels
            # left and right: it stays with the plain fill, and must not feed the extension either)
            dd=cv2.distanceTransform(blk.astype(np.uint8),cv2.DIST_L2,3)
            nb=np.flip(np.logical_and.accumulate(np.flip(blk,0),axis=0),0) if Y1==H else np.zeros_like(blk)
            nb=nb&(cv2.erode(blk.astype(np.uint8),np.ones((1,25),np.uint8))>0); mz=blk&(cv2.dilate(nb.astype(np.uint8),ell(4))>0)
            G=full.copy(); xs_=np.arange(G.shape[1],dtype=np.float32)
            for yy_ in range(1,G.shape[0]):
                bx=np.nonzero(mz[yy_])[0]
                if not len(bx): continue
                src=bx-slope[yy_,bx]
                for c in range(3): G[yy_,bx,c]=np.interp(src,xs_,G[yy_-1,:,c])
            a2=(np.clip((dd-2.0)/4.0,0,1)*cv2.GaussianBlur(nb.astype(np.float32),(0,0),2.0))[...,None]; full=full*(1-a2)+G*a2
            print('  directional extension: deep px',int((dd>4).sum()),'median |slope| there %.2f'%(float(np.median(np.abs(slope[dd>4]))) if (dd>4).any() else 0))
        LF=cv2.GaussianBlur(full,(0,0),4.0)
        # feather: keep exact S at the boundary so there is no step
        dist=cv2.distanceTransform(blk.astype(np.uint8),cv2.DIST_L2,3); a=np.clip(dist/6.0,0,1)[...,None]; LF=full*(1-a)+LF*a
        # seam feathering: make the fill meet the real pixels of the unwritten rim (blk minus M) and fade that correction out inside the mask
        ring=(cv2.dilate(M.astype(np.uint8),ell(2))>0)&~M
        if X0==0: ring[:, :16]=False
        if ring.any():
            nm=(~M).astype(np.float32); wn=cv2.GaussianBlur(nm,(0,0),2.0); Jsm=cv2.GaussianBlur(J*nm[...,None],(0,0),2.0)/np.maximum(wn,1e-6)[...,None]
            rf=ring.astype(np.float32); Dv=(Jsm-LF)*rf[...,None]; wr=cv2.GaussianBlur(rf,(0,0),6.0); Dext=cv2.GaussianBlur(Dv,(0,0),6.0)/np.maximum(wr,1e-6)[...,None]
            dr=cv2.distanceTransform((~ring).astype(np.uint8),cv2.DIST_L2,3); LF=LF+Dext*np.exp(-dr/8.0)[...,None]*(wr>1e-4)[...,None]
        # grain mirrored about the nearest clean pixel
        _,(iy,ix)=ndi.distance_transform_edt(blk,return_indices=True); yy,xx=np.nonzero(M); qy=iy[yy,xx]; qx=ix[yy,xx]
        ry=2*qy-yy; rx=2*qx-xx; oob=(ry<0)|(ry>=M.shape[0])|(rx<0)|(rx>=M.shape[1])
        sy=np.clip(ry,0,M.shape[0]-1); sx=np.clip(rx,0,M.shape[1]-1); bad=blk[sy,sx]|oob
        # where the mirror point is not clean, take grain from a random clean pixel near the nearest clean one (never one pixel's value for a whole patch)
        rng=np.random.default_rng(1000+i); todo=np.nonzero(bad)[0]
        # first choice for those: a plain translation into clean ground (keeps the grain's own structure; random picks look finer than film grain)
        bh=int(yy.max()-yy.min())+8; bw=int(xx.max()-xx.min())+8
        for dy,dx in ((-bh,0),(bh,0),(0,-bw),(0,bw),(-2*bh,0)):
            if not len(todo): break
            ty=yy[todo]+dy; tx=xx[todo]+dx; inb=(ty>=0)&(ty<M.shape[0])&(tx>=0)&(tx<M.shape[1]); good=inb.copy(); good[inb]=~blk[ty[inb],tx[inb]]
            sy[todo[good]]=ty[good]; sx[todo[good]]=tx[good]; todo=todo[~good]
        print('  translated grain for',int(bad.sum())-len(todo),'px; random for',len(todo))
        for _try in range(40):
            if not len(todo): break
            ty=np.clip(qy[todo]+rng.integers(-14,15,len(todo)),0,M.shape[0]-1); tx=np.clip(qx[todo]+rng.integers(-14,15,len(todo)),0,M.shape[1]-1)
            good=~blk[ty,tx]; sy[todo[good]]=ty[good]; sx[todo[good]]=tx[good]; todo=todo[~good]
        sy[todo]=qy[todo]; sx[todo]=qx[todo]; HFc=J-S
        out=np.clip(LF[yy,xx]+HFc[sy,sx],0,1); sub=v[Y0:Y1,X0:X1]; sub[yy,xx]=np.clip(np.rint(out*65535.),0,65535).astype(np.uint16)
        print(L,'lf region at',(int(x+w/2),int(y+h/2)),'px',int(M.sum()),'mirror fallback',int(bad.sum()),'unresolved',int(len(todo)))
    v.flush()
if __name__=="__main__":
    for L in sys.argv[1:]: run(L)
