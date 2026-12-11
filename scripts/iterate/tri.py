"""tri.py FINDINGS.json OUTPREFIX rows idx...  -> sheets of triptychs (GPT | v4 | v4 with changes: red = changed in v3 stage, yellow = changed in v4 stage). Prints change counts per box."""
import sys, json, numpy as np, cv2, tifffile
W=(__import__('os').environ['DUST_WORK'].rstrip('/')+'/'); D=(__import__('os').environ['DUST_ROOT'].rstrip('/')+'/')
mp=dict(l.split(' ',1) for l in open(W+'map.txt').read().strip().split('\n'))
F=json.load(open(sys.argv[1])); F=F['findings'] if isinstance(F,dict) else F
out=sys.argv[2]; rows=int(sys.argv[3]); idx=[int(a) for a in sys.argv[4:]]
gain=float(__import__('os').environ.get('GAIN','0'))
cells=[]
for i in idx:
    f=F[i]; L=f['image']; x,y,w,h=f['x'],f['y'],f['w'],f['h']
    o=tifffile.memmap(D+'成片/'+mp[L].strip(),mode='r'); v3=np.load(W+f'wk_{L}/final.npy',mmap_mode='r'); v4=np.load(W+f'wk_{L}/v4.npy',mmap_mode='r')
    H,Wd=o.shape[:2]; side=max(w,h,120)+80; cx,cy=x+w//2,y+h//2
    x0=max(0,min(Wd-side,cx-side//2)); y0=max(0,min(H-side,cy-side//2))
    a=np.asarray(o[y0:y0+side,x0:x0+side,:3]); b=np.asarray(v3[y0:y0+side,x0:x0+side]); c=np.asarray(v4[y0:y0+side,x0:x0+side])
    c3=(b!=a).any(2); c4=(c!=b).any(2)
    def im(z):
        z=z.astype(np.float32)/65535.
        if gain>0:
            bg=cv2.GaussianBlur(z,(0,0),40); z=np.clip(bg+(z-bg)*gain,0,1)
        return (z*255).astype(np.uint8)[...,::-1].copy()
    A=im(a); C=im(c); Dm=C.copy(); Dm[c3]=(0,0,255); Dm[c4]=(0,255,255)
    zf=420/side
    ps=[cv2.resize(p,(420,420),interpolation=cv2.INTER_CUBIC if zf>1 else cv2.INTER_AREA) for p in (A,C,Dm)]
    for p in ps[:2]:
        bx=[int((x-x0)*zf),int((y-y0)*zf),int((x+w-x0)*zf),int((y+h-y0)*zf)]
        for (px,py) in ((bx[0],bx[1]),(bx[2],bx[1]),(bx[0],bx[3]),(bx[2],bx[3])): cv2.circle(p,(px,py),3,(0,255,0),-1)
    row=np.hstack(ps); cv2.putText(row,f'{i} {L} ({x},{y}) {f["kind"][:4]} z{zf:.1f}',(6,16),cv2.FONT_HERSHEY_SIMPLEX,0.5,(0,255,0),1)
    cells.append(row)
    bx3=int(c3[y-y0:y-y0+h,x-x0:x-x0+w].sum()); bx4=int(c4[y-y0:y-y0+h,x-x0:x-x0+w].sum())
    print(i,L,f['kind'][:4],'box changed v3-stage',bx3,'v4-stage',bx4,'| crop',int(c3.sum()),int(c4.sum()))
for k in range(0,len(cells),rows):
    cv2.imwrite(f'{out}{k//rows}.jpg',np.vstack(cells[k:k+rows]),[cv2.IMWRITE_JPEG_QUALITY,90])
