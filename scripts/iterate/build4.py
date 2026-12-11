"""classify scan4 comps.  import build4; comps = build4.classify(L)  -> each comp gets c['cls'] in S (gate), H (gate hole), N (non-gate, grain-only surroundings), R (rest)"""
import sys, numpy as np, cv2
sys.path.insert(0,__import__('os').path.dirname(__import__('os').path.abspath(__file__))); import cls4
W=cls4.W
def classify(L):
    comps,tab=cls4.load(L)
    g4=np.load(W+f'wk_{L}/gate_smooth4.npy')
    gi=cv2.integral(g4.astype(np.uint8))
    def box(x0,y0,x1,y1):
        x0=int(np.clip(x0//4,0,g4.shape[1])); x1=int(np.clip(x1//4+1,0,g4.shape[1])); y0=int(np.clip(y0//4,0,g4.shape[0])); y1=int(np.clip(y1//4+1,0,g4.shape[0]))
        return float(gi[y1,x1]-gi[y0,x1]-gi[y1,x0]+gi[y0,x0]), (y1-y0)*(x1-x0)
    def ring(c):
        t1,a1=box(c['bx']-128,c['by']-128,c['bx']+c['bw']+128,c['by']+c['bh']+128); t0,a0=box(c['bx']-64,c['by']-64,c['bx']+c['bw']+64,c['by']+c['bh']+64)
        return (t1-t0)/max(a1-a0,1)
    import json,os
    prot=json.load(open(W+'verdicts/v4_protect.json')).get(L,[]) if os.path.exists(W+'verdicts/v4_protect.json') else []
    for c in comps:
        c['ring']=ring(c); c['prot']=any(x0<=c['x']<=x1 and y0<=c['y']<=y1 for x0,y0,x1,y1 in prot)
        e=c['exc']; c['white']=min(e)/max(max(e),1e-6)
        c['sharpF']=max(c['zF'],c['lF']); c['sharpM']=max(c['zF'],c['lF'],c['zM'],c['lM'])
        sharp=c['sharpM']>=5.5; soft=False
        c['darkadj']=bool(min(c['zL'],c['zX'])<-4)
        big=max(c['bw'],c['bh'])
        tight=1.12 if c['inrange0'] else 1.07
        if c['darkadj']: c['cls']='R'
        elif c['gate']>=0.5:
            if c['sharpM']>=5.0: c['cls']='S'
            elif c['soft']>=5.5 and c['rL']<1.6 and c['rX']<1.6 and c['area']<=4000: c['cls']='S'
            elif c['soft']>=9: c['cls']='Q'
            else: c['cls']='X'
        elif c['ring']>=0.6 and big<=400:
            if sharp: c['cls']='H'
            elif c['soft']>=8: c['cls']='Q'
            else: c['cls']='X'
        elif c['inrange'] and c['rF']<tight and c['rF25']<tight and c['rM']<tight+0.08 and sharp: c['cls']='P' if c['prot'] else 'N'
        else: c['cls']='R'
    for c in comps:
        big=max(c['bw'],c['bh']); thin=c['area']/max(big,1)<=6 and big<=200
        smallok=(big<=16 and c['area']<=80) or thin
        cl=c['cls']; c['cls0']=cl
        if L=='B' and cl in 'SHN' and not (c['sharpF']>=5.5 and c['area']<60 and c['white']>=0.35): c['cls']='X'      # twilight image: round soft points may be stars, soft blotches are cloud
        elif cl in 'HN' and not (smallok and c['white']>=0.35): c['cls']='V'
        elif cl in 'PQ': c['cls']='V'
        elif cl=='R' and not c['darkadj'] and c['white']>=0.5:
            if c['rF']<1.6 and c['sharpF']>=(7.0 if c['prot'] else 8.0): c['cls']='V'
            elif c['rF']>=1.6 and c['sharpF']>=10 and c['area']>=4: c['cls']='V'
    return comps
if __name__=="__main__":
    tot=np.zeros(5,int)
    for L in sys.argv[1:]:
        comps=classify(L); cl=np.array([c['cls'] for c in comps])
        v=[int((cl==k).sum()) for k in 'SHNVR']; tot+=v; print(L,'S,H,N auto | V review | R rest:',v, 'V from', {k:int(sum(1 for c in comps if c['cls']=='V' and c['cls0']==k)) for k in 'HNPQR'})
    print('TOTAL',tot.tolist())
