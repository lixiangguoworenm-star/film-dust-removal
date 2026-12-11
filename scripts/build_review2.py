"""python build_review2.py WK STAGE OUTDIR PREFIX"""
import sys, os, json, pickle, numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import nf, sheet
WK, STAGE, OUT, PRE = sys.argv[1:5]; os.makedirs(OUT, exist_ok=True)
st = np.load(STAGE, mmap_mode='r'); D = pickle.load(open(WK + "/cands.pkl", "rb"))
R = [c for c in D['A'] if c['zmin'] >= 5 or c['sharp'] >= 0.42] + [c for c in D['G'] if c['zmin'] >= 5]
R.sort(key=lambda c: (c['y'] // 512, c['x'])); index = {}; PER = 12
for i, c in enumerate(R): c['rid'] = i
for s in range(0, len(R), PER):
    sid = s // PER + 1; cells = []
    for i, c in enumerate(R[s:s + PER]):
        code = f"{PRE}{sid:03d}-{i+1:02d}"; c['code'] = code; index[code] = c['rid']
        cells.append(sheet.cell(st, c['x'], c['y'], code, ctx_half=40, ctx_zoom=4, tight_half=10, tight_zoom=16))
    nf.save(f"{OUT}/{PRE}{sid:03d}.jpg", sheet.sheet(cells, 3), 90)
pickle.dump(R, open(WK + "/review.pkl", "wb")); json.dump(index, open(WK + "/review_index.json", "w"))
print(PRE, "review candidates", len(R), "sheets", (len(R) + PER - 1) // PER)
