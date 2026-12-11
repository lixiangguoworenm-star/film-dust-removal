"""make_sheets5.py LETTERS...  review sheets for class V -> rv5/<L><nnn>.jpg (12 cells: LEFT 248x248 at 1:1 with red ticks, RIGHT central 62x62 at 4x), wk_L/v4_review.pkl {id: comp index}, rv5/counts.json"""
import sys, os, json, pickle, numpy as np, cv2
sys.path.insert(0,__import__('os').path.dirname(__import__('os').path.abspath(__file__))); import build4
W=build4.W; os.makedirs(W+'rv5',exist_ok=True)
cj=W+'rv5/counts.json'; counts=json.load(open(cj)) if os.path.exists(cj) else {}
for L in sys.argv[1:]:
    comps=build4.classify(L); ids=[i for i,c in enumerate(comps) if c['cls']=='V']
    ids.sort(key=lambda i:(comps[i]['y']//1200,comps[i]['x']))
    a=np.load(W+f'wk_{L}/final.npy',mmap_mode='r'); H,Wd=a.shape[:2]; idx={}; ns=0
    for s0 in range(0,len(ids),12):
        ns+=1; cells=[]
        for k,i in enumerate(ids[s0:s0+12]):
            c=comps[i]; x,y=c['x'],c['y']; cid=f"{L}{ns:03d}-{k+1:02d}"; idx[cid]=i
            def crop(r):
                x0=int(np.clip(x-r,0,Wd-2*r)); y0=int(np.clip(y-r,0,H-2*r)); return (np.asarray(a[y0:y0+2*r,x0:x0+2*r])>>8).astype(np.uint8)[...,::-1].copy(), x-x0, y-y0
            A,ax,ay=crop(124); B,_,_=crop(31); B=cv2.resize(B,(248,248),interpolation=cv2.INTER_NEAREST)
            for dx,dy in ((-1,0),(1,0),(0,-1),(0,1)): cv2.line(A,(ax+dx*24,ay+dy*24),(ax+dx*15,ay+dy*15),(0,0,255),1)
            cell=np.hstack([A,np.zeros((248,2,3),np.uint8),B])
            cv2.putText(cell,cid,(3,15),cv2.FONT_HERSHEY_SIMPLEX,0.5,(0,0,0),3); cv2.putText(cell,cid,(3,15),cv2.FONT_HERSHEY_SIMPLEX,0.5,(0,255,255),1); cells.append(cell)
        while len(cells)%3: cells.append(np.zeros_like(cells[0]))
        rows=[np.hstack([np.hstack([c,np.zeros((248,3,3),np.uint8)]) for c in cells[r:r+3]]) for r in range(0,len(cells),3)]
        cv2.imwrite(W+f'rv5/{L}{ns:03d}.jpg',np.vstack([np.vstack([r,np.zeros((3,r.shape[1],3),np.uint8)]) for r in rows]),[cv2.IMWRITE_JPEG_QUALITY,92])
    pickle.dump(idx,open(W+f'wk_{L}/v4_review.pkl','wb')); counts[L]=ns; print(L,'candidates',len(ids),'sheets',ns)
json.dump(counts,open(cj,'w'))
