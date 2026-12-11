# crop.py OUT L x0 y0 w h [zoom] [enh gain]  -> crop from wk_L/final.npy (1:1), optional contrast boost around local mean
import sys, numpy as np, cv2
out,L,x0,y0,w,h=sys.argv[1],sys.argv[2],*map(int,sys.argv[3:7])
z=float(sys.argv[7]) if len(sys.argv)>7 else 1.0
g=float(sys.argv[8]) if len(sys.argv)>8 else 0
W=__import__('os').environ['DUST_WORK'].rstrip('/')
src=sys.argv[9] if len(sys.argv)>9 else f'{W}/wk_{L}/final.npy'
a=np.load(src,mmap_mode='r')
c=np.array(a[y0:y0+h,x0:x0+w]).astype(np.float32)/65535.
if g>0:
    bg=cv2.GaussianBlur(c,(0,0),40)
    c=np.clip(0.5+(c-bg)*g,0,1) if False else np.clip(bg+(c-bg)*g,0,1)
c=np.clip(c,0,1)**(1/1.0)
im=(c*255).astype(np.uint8)[...,::-1]
if z!=1: im=cv2.resize(im,None,fx=z,fy=z,interpolation=cv2.INTER_CUBIC if z>1 else cv2.INTER_AREA)
cv2.imwrite(out,im,[cv2.IMWRITE_JPEG_QUALITY,93])
print(im.shape)
