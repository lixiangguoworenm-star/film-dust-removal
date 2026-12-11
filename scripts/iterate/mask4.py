"""mask4.py L  -> wk_L/mask4_sky.npy (S,H: gate-valid sky repair), mask4_smo.npy (N: smooth repair, any clean source), from scan4 classes.
verdicts/v4_exclude.json {L:[[x,y,r],...]} drops comps whose centre is within r of a point; v4_force.json {L:{"sky":[idx..],"smo":[idx..],"gen":[idx..]}} adds comps by index."""
import sys, os, json, numpy as np, cv2
sys.path.insert(0,__import__('os').path.dirname(__import__('os').path.abspath(__file__))); import build4
W=build4.W
def ell(r): return cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(2*r+1,2*r+1))
def run(L):
    comps=build4.classify(L); wk=W+f'wk_{L}/'
    H,Wd=np.load(wk+'gate_full.npy',mmap_mode='r').shape
    exc=json.load(open(W+'verdicts/v4_exclude.json')).get(L,[]) if os.path.exists(W+'verdicts/v4_exclude.json') else []
    frc=json.load(open(W+'verdicts/v4_force.json')).get(L,{}) if os.path.exists(W+'verdicts/v4_force.json') else {}
    tgt={}
    for i,c in enumerate(comps):
        if c['cls'] in 'SH': tgt[i]='sky'
        elif c['cls']=='N': tgt[i]='smo'
    # round-5 safety (after Astra's review): long marks, marks next to dark structure and gate holes not fully surrounded by sky are never automatic
    import pickle
    ft=pickle.load(open(wk+'feat5.pkl','rb')) if os.path.exists(wk+'feat5.pkl') else {}
    dem=[i for i in list(tgt) if i in ft and (ft[i]['maxdim']>40 or ft[i]['dk']>=6 or (comps[i]['cls']=='H' and comps[i]['ring']<0.95))]
    for i in dem: tgt.pop(i)
    json.dump(dem,open(wk+'demoted5.json','w'))
    for k in ('sky','smo','gen'):
        for i in frc.get(k,[]): tgt[i]=k
    for i in frc.get('drop',[]): tgt.pop(i,None)
    # round 3: sky-type repair takes its background only from pure-sky pixels; when the mark is not fully surrounded by them (clouds, water bands, horizon) that background comes from far away and the patch shows -> use the local grain-copy repair there
    for i in list(tgt):
        if tgt[i]=='sky' and comps[i].get('ring',1.0)<0.95: tgt[i]='smo'
    M={k:[np.zeros((H,Wd),np.uint8) for _ in range(3)] for k in ('sky','smo','gen')}   # three dilation tiers
    n={k:0 for k in M}; skipped=[]
    for i,k in tgt.items():
        c=comps[i]
        if any((c['x']-x)**2+(c['y']-y)**2<=r*r for x,y,r in exc): continue
        if 'px' not in c: skipped.append(i); continue
        softk=not any(ch in c['kinds'] for ch in 'FMfm') or c['soft']>=6
        tier=2 if (softk or c['area']>=200) else (1 if c['area']>=20 else 0)
        M[k][tier][c['py'],c['px']]=1; n[k]+=1
    out={}
    for k in M:
        m=cv2.dilate(M[k][0],ell(2))|cv2.dilate(M[k][1],ell(3))|cv2.dilate(M[k][2],ell(5))
        out[k]=m
    out['smo']&=~out['sky'] & 1; out['gen']&=(~(out['sky']|out['smo'])) & 1
    if os.path.exists(wk+'mask5_man_sky.npy'): out['sky']|=np.load(wk+'mask5_man_sky.npy'); out['smo']&=~out['sky'] & 1; out['gen']&=~out['sky'] & 1
    if os.path.exists(wk+'mask5_man_gen.npy'): out['gen']|=np.load(wk+'mask5_man_gen.npy') & ~(out['sky']|out['smo']) & 1
    import glob
    for lp in sorted(glob.glob(wk+'loc_*.npy')):
        lm=np.load(lp); out['sky']|=(lm==1).astype(np.uint8); out['smo']|=((lm==2)&(out['sky']==0)).astype(np.uint8); out['gen'][lm>0]=0; out['smo'][out['sky']>0]=0
    # generic repair (inpaint + copied texture) only works for thin masks; wide ones come out as grainless blobs -> use the grain-copy repair instead
    ng,labg,stg,_=cv2.connectedComponentsWithStats(out['gen'],connectivity=8); nwide=0
    for gi in range(1,ng):
        gx,gy,gw,gh,ga=stg[gi]
        if min(gw,gh)<=14: continue
        sub=(labg[gy:gy+gh,gx:gx+gw]==gi).astype(np.uint8)
        if cv2.distanceTransform(np.pad(sub,1),cv2.DIST_L2,3).max()>7:
            out['gen'][gy:gy+gh,gx:gx+gw][sub>0]=0; out['smo'][gy:gy+gh,gx:gx+gw][sub>0]=1; nwide+=1
    print(L,'wide generic regions moved to grain-copy repair',nwide)
    if os.path.exists(wk+'mask5_togen.npy'):
        t=np.load(wk+'mask5_togen.npy'); mv=(out['sky']|out['smo'])&t; out['gen']|=mv; out['sky']&=~t & 1; out['smo']&=~t & 1
    if os.path.exists(wk+'mask5_drop.npy'):
        t=np.load(wk+'mask5_drop.npy')
        for k in out: out[k]&=~t & 1
    # round 4: restore.npy marks places a reviewer (or the user) wants back as original: every repair region touching it is removed whole
    if os.path.exists(wk+'restore.npy'):
        rs=np.load(wk+'restore.npy'); U=(out['sky']|out['smo']|out['gen']).astype(np.uint8); nr,labr=cv2.connectedComponents(U,connectivity=8)
        hit=np.unique(labr[rs>0]); hit=hit[hit>0]
        if len(hit):
            kill=np.isin(labr,hit)
            for k in out: out[k][kill]=0
        print(L,'restored regions',len(hit))
    for k in out: np.save(wk+f'mask4_{k}.npy',out[k])
    print(L,'demoted',len(dem),'comps',n,'px',{k:int(out[k].sum()) for k in out},'skipped(no px)',skipped)
if __name__=="__main__":
    for L in sys.argv[1:]: run(L)
