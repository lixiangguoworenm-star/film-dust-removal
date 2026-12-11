"""rework.py - turn the user's review marks for ONE image into mask edits, automatically.

  rework.py plan  WK FEEDBACK.json IMAGE OUTDIR [LEVEL]   (NF_ORIG = original; WK/final.npy = current result)
  rework.py views WK OUTDIR                               after the rebuild: original | before rework | after rework (2nd row: contrast x4)
  rework.py check OUTDIR PREVIOUS.tiff NEW.tiff           after the rebuild: count pixels that changed OUTSIDE the user's boxes (must be 0)

What each mark category does. Every edit is per pixel and stays inside the user's box, so an overlapping box never
changes anything outside itself:
  leftover_dust / leftover_line / leftover_soft  -> find the bright mark inside the box on the original and add it to the repair mask
  other               -> nothing automatic: the agent reads the note and handles it by hand (reported as "needs_agent")
  bad_repair          -> first time: redo the box with the other repair method (texture-aware). Second time, or when the box
                         was already repaired that way: undo it
  broken_structure    -> undo every repair in the box (original pixels come back)
  false_removal       -> undo every repair in the box
  revert_prev         -> put the box back to how it was before the previous rework round (a snapshot is kept each round)
Writes WK/user_restore.npy, WK/user_togen.npy, WK/user_gen.npy, WK/user_ghost.npy (extra repairs that were taken back: kept out of
the grain sources) (read by finalize.py) and OUTDIR/report.json.
Nothing is repaired here; finalize.py rebuilds."""
import sys, os, json, numpy as np, cv2
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import nf
PAD = 48
def hyst(hi, lo):
    n, lab = cv2.connectedComponents(lo.astype(np.uint8), connectivity=8); keep = np.unique(lab[hi]); keep = keep[keep > 0]
    return np.isin(lab, keep)
def detect(crop, bx, cat, k):
    """bool mask (crop coordinates) of the bright mark inside box bx=(x0,y0,x1,y1), or (None, reason)."""
    from film_formats import detect_values
    L = detect_values(crop.astype(np.float32)/65535).min(2)          # dust is neutral white: high in every channel
    soft = cat == 'leftover_soft'
    Ls = cv2.GaussianBlur(L, (0, 0), 2.0 if soft else 0.7); r = 41 if soft else (21 if cat == 'leftover_line' else 15)
    th = Ls - cv2.morphologyEx(Ls, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (r, r)))
    med = float(np.median(th)); sig = 1.4826 * float(np.median(np.abs(th - med))) + 1e-6
    x0, y0, x1, y1 = bx; inb = np.zeros(L.shape, bool); inb[y0:y1, x0:x1] = True
    for kk in (k, k * 0.7):
        m = hyst(th > med + kk * sig, th > med + 0.5 * kk * sig) & inb
        if cat == 'leftover_dust' and m.any():     # a thing that runs out of the box is a rope, wire or edge, not a speck
            n, lab = cv2.connectedComponents(m.astype(np.uint8), connectivity=8)
            edge = np.unique(np.concatenate([lab[y0, x0:x1], lab[y1 - 1, x0:x1], lab[y0:y1, x0], lab[y0:y1, x1 - 1]]))
            big = (x1 - x0) * (y1 - y0) > 60 * 60
            if big: m &= ~np.isin(lab, edge[edge > 0])
        if m.any(): break
    if not m.any(): return None, 'no stable mask: nothing clearly brighter than the grain in this box'
    d = 9 if soft else 5; m = cv2.dilate(m.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (d, d))) > 0; m &= inb
    if m.sum() > 0.45 * (x1 - x0) * (y1 - y0): return None, 'mask would cover %d%% of the box: too much to be a mark, left alone' % (100 * m.sum() // ((x1 - x0) * (y1 - y0)))
    return m, ''

def masks(WK, H, W):
    """the three per-pixel user masks (memmaps). Older projects kept box lists in user_edits.json: rasterised once here."""
    M = {}
    for k in ('restore', 'togen', 'gen'):
        p = f'{WK}/user_{k}.npy'
        M[k] = np.load(p, mmap_mode='r+') if os.path.exists(p) else np.lib.format.open_memmap(p, mode='w+', dtype=np.uint8, shape=(H, W))
    ep = WK + '/user_edits.json'
    if os.path.exists(ep):
        for e in json.load(open(ep)):
            sl = (slice(max(0, e['y']), min(H, e['y'] + e['h'])), slice(max(0, e['x']), min(W, e['x'] + e['w'])))
            if e['op'] == 'restore': M['restore'][sl] = 1; M['gen'][sl] = 0
            elif e['op'] == 'togen': M['togen'][sl] = 1
        os.replace(ep, WK + '/user_edits.legacy.json')
    return M

def plan():
    WK, FB, IMG, OUT = sys.argv[2:6]; lvl = int(sys.argv[6]) if len(sys.argv) > 6 else 2; os.makedirs(OUT, exist_ok=True)
    k = {1: 7.0, 2: 6.0, 3: 5.0, 4: 4.5}.get(lvl, 6.0)
    F = [f for f in json.load(open(FB, encoding='utf-8')).get('findings', []) if f['image'] == IMG]
    o = nf.orig(); H, W = o.shape[:2]; cur = np.load(WK + '/final.npy', mmap_mode='r'); smooth = np.load(WK + '/mask_smooth.npy', mmap_mode='r')
    M = masks(WK, H, W); R, T, G = M['restore'], M['togen'], M['gen']
    pp = WK + '/user_masks.prev.npz'                                              # state before the previous rework round
    prev = dict(np.load(pp)) if os.path.exists(pp) else None
    now = {'r': np.asarray(R).copy(), 't': np.asarray(T).copy(), 'g': np.asarray(G).copy()}   # state before this round: the next snapshot
    rep = []; crops = {}
    for i, f in enumerate(F):
        x, y, w, h = max(0, f['x']), max(0, f['y']), f['w'], f['h']; w = min(w, W - x); h = min(h, H - y); cat = f.get('category') or ('false_removal' if f.get('type') == 'damage' else 'leftover_dust')
        xa, ya, xb, yb = max(0, x - PAD), max(0, y - PAD), min(W, x + w + PAD), min(H, y + h + PAD); sl = (slice(y, y + h), slice(x, x + w))
        crops['o%d' % i] = np.asarray(o[ya:yb, xa:xb]); crops['p%d' % i] = np.asarray(cur[ya:yb, xa:xb])
        r = dict(i=i + 1, x=x, y=y, w=w, h=h, category=cat, note=f.get('note', ''), view=[xa, ya, xb, yb]); retry = int(f.get('retry') or 0)
        if retry: r['retry'] = retry      # a reviewer said "still not right" this many times about this box
        if cat == 'other':
            r.update(action='needs_agent', detail='category "other": read the note and handle this box by hand (nothing was changed automatically)')
        elif retry >= 2 or (retry and cat in ('false_removal', 'broken_structure', 'revert_prev')):
            r.update(action='needs_agent', detail=f'the reviewer says this is still not right after {retry} automatic attempt(s); another automatic try would do the same: '
                     'look at it and fix it by hand (dust.py mark with the box you see), or tell the user plainly why it stays')
        elif cat == 'revert_prev':
            if prev is None:   # nothing to go back to (first rework, or a project from an older version without snapshots)
                r.update(action='needs_agent', detail='there is no saved state of the previous round for this image (first rework, or a project made with an older version): '
                         'nothing was changed. Tell the user, or redo the box by hand (dust.py mark) the way it should look')
            else:
                R[sl] = prev['r'][sl]; T[sl] = prev['t'][sl]; G[sl] = prev['g'][sl]
                r.update(action='reverted', detail='this box is back to how it was before the previous rework round')
        else:
            sm = np.asarray(smooth[sl]) > 0; again = cat == 'bad_repair' and (np.asarray(T[sl]).mean() > 0.5 if w * h else False)
            nothing_to_switch = cat == 'bad_repair' and not (sm & ~(np.asarray(T[sl]) > 0)).any()
            if cat in ('false_removal', 'broken_structure') or again or nothing_to_switch:
                R[sl] = 1; G[sl] = 0
                r.update(action='undone', detail='every repair in this box is cancelled; the original pixels come back' + (' (second complaint about this repair)' if again else ' (this box was already repaired with the texture-aware method, so there is no other method to switch to)' if nothing_to_switch and cat == 'bad_repair' else ''))
            elif cat == 'bad_repair':
                T[sl] = 1; r.update(action='redo_other_method', detail='this box will be repaired again with the texture-aware method instead of the grain method')
            else:
                m, why = detect(crops['o%d' % i], (x - xa, y - ya, x - xa + w, y - ya + h), cat, k * (0.65 if retry else 1.0))   # second try: more sensitive
                if m is None: r.update(action='skipped', detail=why)
                else:   # only the detected pixels are repaired; an earlier "undo" elsewhere in an overlapping box stays in force
                    G[ya:yb, xa:xb] |= m.astype(np.uint8); r.update(action='added_to_mask', px=int(m.sum()), detail='%d px inside the box will be repaired' % int(m.sum()))
        rep.append(r); print(f"  #{i+1} {cat} at ({x},{y}) {w}x{h}: {r['action']} - {r['detail']}")
    gp = WK + '/user_ghost.npy'; gone = (now['g'] > 0) & ~(np.asarray(G) > 0)
    if gone.any() or os.path.exists(gp):
        Gh = np.load(gp, mmap_mode='r+') if os.path.exists(gp) else np.lib.format.open_memmap(gp, mode='w+', dtype=np.uint8, shape=(H, W))
        Gh[gone] = 1; Gh.flush()
    for a in M.values(): a.flush()
    np.savez_compressed(pp, **now); np.savez_compressed(OUT + '/crops.npz', **crops)
    json.dump(dict(image=IMG, findings=rep), open(OUT + '/report.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('REWORK_PLAN', IMG, '| marks', len(F), '| ' + ', '.join('%s %d' % (a, sum(r['action'] == a for r in rep)) for a in ('added_to_mask', 'redo_other_method', 'undone', 'reverted', 'skipped', 'needs_agent')))

def views():
    import cms
    WK, OUT = sys.argv[2:4]; R = json.load(open(OUT + '/report.json', encoding='utf-8')); C = np.load(OUT + '/crops.npz'); new = np.load(WK + '/final.npy', mmap_mode='r')
    cv = cms.for_orig(); to8 = lambda a: cv((a.astype(np.float32) / 257.0 + 0.5).clip(0, 255).astype(np.uint8))
    if os.environ.get('NF_POLARITY')=='negative':
        from film_formats import detect_values
        to8=lambda a: np.rint(detect_values(a.astype(np.float32)/65535)*255).astype(np.uint8)
    for r in R['findings']:
        i = r['i'] - 1; xa, ya, xb, yb = r['view']; n = np.asarray(new[ya:yb, xa:xb]); f = max(1, min(4, 900 // max(xb - xa, 1))) if (xb - xa) < 450 else 1
        rows = []; med = np.median(to8(C['o%d' % i]).reshape(-1, 3), 0)     # bottom row: contrast x4 around the crop's median, same for all three
        for boost in (False, True):
            tiles = []
            for a, lab in ((C['o%d' % i], 'original'), (C['p%d' % i], 'before rework'), (n, 'after rework')):
                a8 = to8(a)
                if boost: a8 = np.clip((a8.astype(np.float32) - med) * 4 + 128, 0, 255).astype(np.uint8); lab += ' (contrast x4)'
                t = cv2.resize(a8, None, fx=f, fy=f, interpolation=cv2.INTER_NEAREST)[:, :, ::-1].copy()
                cv2.rectangle(t, ((r['x'] - xa) * f - 2, (r['y'] - ya) * f - 2), ((r['x'] - xa + r['w']) * f + 1, (r['y'] - ya + r['h']) * f + 1), (0, 220, 255), 1)
                (tw, thh), _ = cv2.getTextSize(lab, cv2.FONT_HERSHEY_SIMPLEX, 0.5, 1); cv2.rectangle(t, (0, 0), (tw + 12, thh + 12), (0, 0, 0), -1); cv2.putText(t, lab, (6, thh + 6), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1, cv2.LINE_AA); tiles.append(t)
                tiles.append(np.full((t.shape[0], 6, 3), 255, np.uint8))
            rows.append(np.hstack(tiles[:-1])); rows.append(np.full((6, rows[-1].shape[1], 3), 255, np.uint8))
        bx = (slice(r['y'] - ya, r['y'] - ya + r['h']), slice(r['x'] - xa, r['x'] - xa + r['w']))      # count inside the user's box only
        r['changed_px'] = int((n[bx] != C['p%d' % i][bx]).any(2).sum()); p = f"{OUT}/mark{r['i']:02d}.jpg"; cv2.imwrite(p, np.vstack(rows[:-1]), [cv2.IMWRITE_JPEG_QUALITY, 92]); r['view_file'] = p
    json.dump(R, open(OUT + '/report.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1); print('REWORK_VIEWS', len(R['findings']), 'images in', OUT)

def check():
    """outside every box of this round, compared with the previous result and the original:
    changed  = a pixel that was original before and is repaired now, or the other way round (the promise: 0)
    redrawn  = a pixel repaired in both, with a different value (its spot was computed again: same method, new grain)"""
    import tifffile
    OUT, A, B = sys.argv[2:5]; R = json.load(open(OUT + '/report.json', encoding='utf-8'))
    a = tifffile.memmap(A, mode='r'); b = tifffile.memmap(B, mode='r'); o = nf.orig(); H, W = b.shape[:2]
    if a.shape != b.shape: print('REWORK_CHECK size differs', a.shape, b.shape); sys.exit(1)
    inbox = np.zeros((H, W), bool)
    for r in R['findings']: inbox[r['y']:r['y'] + r['h'], r['x']:r['x'] + r['w']] = True
    out = red = 0
    for y in range(0, H, 1024):
        A_, B_, O_ = np.asarray(a[y:y + 1024]), np.asarray(b[y:y + 1024]), np.asarray(o[y:y + 1024]); ob = ~inbox[y:y + 1024]
        ra = (A_ != O_).any(2); rb = (B_ != O_).any(2)
        out += int(((ra != rb) & ob).sum()); red += int((ra & rb & (A_ != B_).any(2) & ob).sum())
    R['outside_boxes_changed'] = out; R['outside_boxes_redrawn'] = red; json.dump(R, open(OUT + '/report.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('REWORK_CHECK outside the boxes: newly repaired or newly restored px', out, '| already-repaired px redrawn', red)

if __name__ == '__main__':
    if len(sys.argv) > 5 and sys.argv[1] == 'plan': plan()
    elif len(sys.argv) > 3 and sys.argv[1] == 'views': views()
    elif len(sys.argv) > 4 and sys.argv[1] == 'check': check()
    else: sys.exit(__doc__)
