"""Contact sheets of candidate defects: for each candidate a context view and a tight zoom."""
import numpy as np, cv2

def _crop(o, cx, cy, half):
    H,W = o.shape[:2]
    x0 = int(np.clip(cx-half, 0, W-2*half)); y0 = int(np.clip(cy-half, 0, H-2*half))
    a = np.asarray(o[y0:y0+2*half, x0:x0+2*half, :3])
    from film_formats import detect_values
    return (detect_values(a.astype(np.float32)/65535)*255).round().astype(np.uint8), x0, y0

def cell(o, cx, cy, label, ctx_half=60, ctx_zoom=3, tight_half=15, tight_zoom=12, after=None):
    """Return an RGB cell image: [context | tight] (and optionally the same from `after`)."""
    def pair(src):
        c, x0, y0 = _crop(src, cx, cy, ctx_half)
        c = cv2.resize(c, None, fx=ctx_zoom, fy=ctx_zoom, interpolation=cv2.INTER_CUBIC)
        # tick marks pointing at the candidate (do not cover it)
        px, py = int((cx-x0+0.5)*ctx_zoom), int((cy-y0+0.5)*ctx_zoom)
        for dx,dy in ((-1,0),(1,0),(0,-1),(0,1)):
            cv2.line(c, (px+dx*22, py+dy*22), (px+dx*40, py+dy*40), (255,0,0), 2)
        t, _, _ = _crop(src, cx, cy, tight_half)
        t = cv2.resize(t, None, fx=tight_zoom, fy=tight_zoom, interpolation=cv2.INTER_NEAREST)
        return np.hstack([c, np.full((c.shape[0], 4, 3), 0, np.uint8), t])
    img = pair(o)
    if after is not None:
        img = np.vstack([img, np.full((4, img.shape[1], 3), 0, np.uint8), pair(after)])
    bar = np.full((26, img.shape[1], 3), 30, np.uint8)
    cv2.putText(bar, label, (6, 19), cv2.FONT_HERSHEY_SIMPLEX, 0.62, (255,255,0), 2, cv2.LINE_AA)
    return np.vstack([bar, img])

def sheet(cells, cols):
    h = max(c.shape[0] for c in cells); w = max(c.shape[1] for c in cells)
    rows = []
    for i in range(0, len(cells), cols):
        row = []
        for c in cells[i:i+cols]:
            pad = np.full((h, w, 3), 0, np.uint8); pad[:c.shape[0], :c.shape[1]] = c; row.append(pad)
            row.append(np.full((h, 8, 3), 90, np.uint8))
        while len(row) < cols*2:
            row.append(np.full((h, w, 3), 0, np.uint8)); row.append(np.full((h, 8, 3), 90, np.uint8))
        rows.append(np.hstack(row)); rows.append(np.full((8, rows[-1].shape[1], 3), 90, np.uint8))
    return np.vstack(rows)
