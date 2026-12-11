"""fview.py FINDINGS.json OUTPREFIX idx...  cells: 100x100 crop at 3x around each finding box centre from the current v4.npy (plain, no enhancement) + same crop enhanced; 4 findings per row (pairs), 4 rows."""
import sys, json, numpy as np, cv2
W=(__import__('os').environ['DUST_WORK'].rstrip('/')+'/')
F=json.load(open(sys.argv[1])); F=F['findings'] if isinstance(F,dict) else F; out=sys.argv[2]; idx=[int(a) for a in sys.argv[3:]]; cells=[]
for i in idx:
    f=F[i]; L=f['image']; a=np.load(W+f'wk_{L}/v4.npy',mmap_mode='r'); H,Wd=a.shape[:2]
    side=max(100,max(f['w'],f['h'])+40); cx,cy=f['x']+f['w']//2,f['y']+f['h']//2; x0=max(0,min(Wd-side,cx-side//2)); y0=max(0,min(H-side,cy-side//2))
    z=np.asarray(a[y0:y0+side,x0:x0+side]).astype(np.float32)/65535.
    im=cv2.resize((z*255).astype(np.uint8)[...,::-1],(300,300),interpolation=cv2.INTER_NEAREST if side<=100 else cv2.INTER_AREA)
    s=300/side; bx=(int((f['x']-x0)*s)-6,int((f['y']-y0)*s)-6,int((f['x']+f['w']-x0)*s)+6,int((f['y']+f['h']-y0)*s)+6)
    for p in ((bx[0],bx[1]),(bx[2],bx[1]),(bx[0],bx[3]),(bx[2],bx[3])): cv2.circle(im,p,2,(0,255,0),-1)
    cv2.putText(im,f'{i} {L}',(4,14),cv2.FONT_HERSHEY_SIMPLEX,0.45,(0,0,0),3); cv2.putText(im,f'{i} {L}',(4,14),cv2.FONT_HERSHEY_SIMPLEX,0.45,(0,255,255),1); cells.append(im)
n=20
for k in range(0,len(cells),n):
    cs=cells[k:k+n]+[np.zeros((300,300,3),np.uint8)]*(n-len(cells[k:k+n]))
    cv2.imwrite(f'{out}{k//n}.jpg',np.vstack([np.hstack(cs[r*5:(r+1)*5]) for r in range(4)]),[cv2.IMWRITE_JPEG_QUALITY,88])
print(len(cells))
