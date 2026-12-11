"""zoom.py OUT.jpg L,cx,cy[,half[,gain]] ...   rows: GPT | previous delivered TIFF | current v4.npy, nearest-neighbour zoom, contrast-boosted"""
import sys, numpy as np, cv2, tifffile
W=(__import__('os').environ['DUST_WORK'].rstrip('/')+'/'); D=(__import__('os').environ['DUST_ROOT'].rstrip('/')+'/')
mp=dict(l.split(' ',1) for l in open(W+'map.txt').read().strip().split('\n')); rows=[]
for a in sys.argv[2:]:
    p=a.split(','); L=p[0]; cx,cy=int(p[1]),int(p[2]); hf=int(p[3]) if len(p)>3 else 40; gain=float(p[4]) if len(p)>4 else 3.0
    n=mp[L].strip(); o=tifffile.memmap(D+'成片/'+n,mode='r'); d=tifffile.memmap(D+'成片_精修/'+n.replace('_除尘.tiff','_除尘精修.tiff'),mode='r'); v=np.load(W+f'wk_{L}/v4.npy',mmap_mode='r')
    H,Wd=v.shape[:2]; P=60; x0=max(0,cx-hf-P); y0=max(0,cy-hf-P); x1=min(Wd,cx+hf+P); y1=min(H,cy+hf+P); cells=[]
    ref=np.asarray(v[y0:y1,x0:x1]).astype(np.float32)/65535.; bg=cv2.GaussianBlur(ref,(0,0),40)
    for src in (o,d,v):
        z=np.asarray(src[y0:y1,x0:x1,:3]).astype(np.float32)/65535.; z=np.clip(bg+(z-bg)*gain,0,1)
        z=z[cy-hf-y0:cy+hf-y0,cx-hf-x0:cx+hf-x0]; cells.append(cv2.resize((z*255).astype(np.uint8)[...,::-1],(480,480),interpolation=cv2.INTER_NEAREST))
    r=np.hstack(cells); cv2.putText(r,a,(6,16),cv2.FONT_HERSHEY_SIMPLEX,0.5,(0,255,0),1); rows.append(r)
cv2.imwrite(sys.argv[1],np.vstack(rows),[cv2.IMWRITE_JPEG_QUALITY,90])
