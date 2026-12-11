"""compare_web.py  -> $DUST_ROOT/对比图/ : web-size before/after sheets (very first scan in 原图/ vs delivered 成片_精修/).
Per image: finds the windows with the most repaired pixels; writes 100% crops side by side, plus whole-frame pairs."""
import numpy as np, cv2, tifffile, glob, os, json, gc
from PIL import Image, ImageDraw, ImageFont
D=(__import__('os').environ['DUST_ROOT'].rstrip('/')+'/'); OUT=D+'对比图/'; W=(os.environ['DUST_WORK'].rstrip('/')+'/')
mp=dict(l.split(' ',1) for l in open(W+'map.txt').read().strip().split('\n'))
def font(s):
    for p in ('/System/Library/Fonts/PingFang.ttc','/System/Library/Fonts/Hiragino Sans GB.ttc','/System/Library/Fonts/STHeiti Medium.ttc'):
        if os.path.exists(p): return ImageFont.truetype(p,s)
    return ImageFont.load_default()
def load(p):
    try: return tifffile.memmap(p,mode='r')
    except Exception: return tifffile.imread(p)
def to8(z): return (z[...,:3].astype(np.float32)/257.+0.5).clip(0,255).astype(np.uint8) if z.dtype==np.uint16 else z[...,:3]
def label(img,txt,fs=30):
    im=Image.fromarray(img); dr=ImageDraw.Draw(im); f=font(fs); w=dr.textlength(txt,font=f)
    dr.rectangle([0,0,w+24,fs+18],fill=(0,0,0)); dr.text((12,7),txt,font=f,fill=(255,255,255)); return np.asarray(im)
CW,CH=900,675; cands=[]
for L in sorted(mp):
    name=mp[L].strip().replace('_除尘.tiff','')
    o=load(D+'原图/'+name+'.tif'); f=load(D+'成片_精修/'+name+'_除尘精修.tiff')
    if o.shape[:2]!=f.shape[:2]: print(L,'size differs',o.shape,f.shape); continue
    H,Wd=f.shape[:2]; B=75; gh,gw=H//B,Wd//B; cnt=np.zeros((gh,gw),np.float32)
    for y in range(0,gh*B,B*8):
        y1=min(gh*B,y+B*8); a=np.asarray(o[y:y1,:gw*B,:3]).astype(np.int32); b=np.asarray(f[y:y1,:gw*B,:3]).astype(np.int32)
        ch=(np.abs(a-b).max(2)>2000).reshape((y1-y)//B,B,gw,B).sum((1,3)); cnt[y//B:y1//B]=ch
    # window score = changed px inside a CWxCH window; take top 3 non-overlapping
    k=cv2.boxFilter(cnt,-1,(CW//B,CH//B),normalize=False,anchor=(0,0)); k[gh-CH//B+1:,:]=0; k[:,gw-CW//B+1:]=0
    for r in range(3):
        j=int(k.argmax()); gy,gx=divmod(j,gw); s=float(k[gy,gx])
        if s<=0: break
        cands.append((s,L,name,gx*B,gy*B)); k[max(0,gy-CH//B):gy+CH//B, max(0,gx-CW//B):gx+CW//B]=0
    # whole-frame pair, 2400 px wide each half stacked vertically if panoramic
    sc=1600/Wd; a8=cv2.resize(to8(np.asarray(o)),None,fx=sc,fy=sc,interpolation=cv2.INTER_AREA); b8=cv2.resize(to8(np.asarray(f)),None,fx=sc,fy=sc,interpolation=cv2.INTER_AREA)
    sheet=np.vstack([label(a8,'原始扫描'),label(b8,'除尘后')]); Image.fromarray(sheet).save(OUT+f'全幅_{name}.jpg',quality=88)
    print(L,name,'changed px total',int(cnt.sum()),flush=True); del o,f,a8,b8; gc.collect()
json.dump(cands,open(OUT+'candidates.json','w'),ensure_ascii=False)
cands.sort(reverse=True); used={}; n=0
for s,L,name,x,y in cands:
    if used.get(L,0)>=1 and n<12 and len(used)<12: continue
    if n>=16: break
    o=load(D+'原图/'+name+'.tif'); f=load(D+'成片_精修/'+name+'_除尘精修.tiff')
    a=to8(np.asarray(o[y:y+CH,x:x+CW])); b=to8(np.asarray(f[y:y+CH,x:x+CW])); gap=np.full((CH,12,3),255,np.uint8)
    n+=1; used[L]=used.get(L,0)+1
    Image.fromarray(np.hstack([label(a,'原始扫描 100%'),gap,label(b,'除尘后 100%')])).save(OUT+f'局部{n:02d}_{name}_x{x}_y{y}.jpg',quality=90)
    print('crop',n,L,name,x,y,int(s),flush=True)
print('COMPARE_DONE')
