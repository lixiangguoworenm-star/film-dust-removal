"""helpers: load scan4, grain table, ratios"""
import pickle, numpy as np
W=(__import__('os').environ['DUST_WORK'].rstrip('/')+'/')
def load(L):
    d=pickle.load(open(W+f'wk_{L}/scan4.pkl','rb')); comps=d['comps']; s=d['samp']
    edges=np.linspace(0,1,41); idx=np.clip(np.digitize(s[:,0],edges)-1,0,39)
    tab=np.full((40,4),np.nan,np.float32); cnt=np.zeros(40,int)
    for b in range(40):
        k=idx==b; cnt[b]=k.sum()
        if cnt[b]>=40: tab[b]=np.median(s[k,1:],0)
    good=np.nonzero(cnt>=40)[0]
    cen=(edges[:-1]+edges[1:])/2
    def gs(Lb,j):
        if len(good)==0: return np.nan
        return np.interp(Lb,cen[good],tab[good,j])
    lo,hi=(cen[good].min()-0.04,cen[good].max()+0.04) if len(good) else (1,0)
    for c in comps:
        c['rF']=c['s65']/gs(c['Lb'],0); c['rF25']=min(c['s25n'])/gs(c['Lb'],0); c['rM']=c['sM']/gs(c['Lb'],1); c['rL']=c['sL']/gs(c['Lb'],2); c['rX']=c['sX']/gs(c['Lb'],3)
        c['inrange0']=bool(lo<=c['Lb']<=hi); c['inrange']=bool(lo-0.08<=c['Lb']<=hi+0.08)
        c['score']=max(c['zF'],c['zM'],c['zC'],c['lF'],c['lM']); c['soft']=max(c['zL'],c['zX'])
    return comps,(cen[good],tab[good],cnt[good])
