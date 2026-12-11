"""导入后、选档位前，在原扫描件上运行四档全幅检测，制作分层抽样检查图。

sample_scan.py ORIGINAL OUTPUT_DIR IMAGE_CODE
所有坐标均为原图像素。计数覆盖全图的检测候选；抽出的图仅供选择强度。
"""
import json
import time
import os
from collections import Counter, defaultdict
from pathlib import Path
import sys

import cv2
import numpy as np
from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / 'iterate'))
import cms
import det
from film_formats import detect_values
import scan4
from station_progress import emit
from scan_plan import inspect_tiff
from overview import jpeg, overview, pixels, to8
from sample_project import CATEGORIES


LEVEL = {k: level for k, (level, _) in CATEGORIES.items() if k != 'nondefect'}
PER_CLASS, PER_IMAGE = 6, 40
TILE, HALO = 1024, scan4.HALO


def normalized(a, invert):
    tile = a.astype(np.float32)
    tile *= 1.0 / np.iinfo(a.dtype).max
    if invert:
        np.subtract(1.0, tile, out=tile)
    return detect_values(tile)


def grain_reference(a, invert, ymin):
    """沿全幅均匀取小块，按 scan_gate 的第 15 百分位标定颗粒能量比。"""
    override = float(os.environ.get('NF_RHO0', 0))
    if override > 0:
        return override
    h, w = a.shape[:2]
    ratios = []
    for y in np.unique(np.linspace(0, max(0, h - 144), min(8, 1 + h//144), dtype=int)):
        for x in np.unique(np.linspace(0, max(0, w - 144), min(12, 1 + w//144), dtype=int)):
            m = normalized(a[y:y+144, x:x+144], invert).mean(2)
            # 单块四边留空，统计未受块边缘反射影响的区域；微小试片用全幅。
            core = np.s_[32:-32:4, 32:-32:4] if min(m.shape) > 72 else np.s_[::4, ::4]
            ratio = det.grain_ratio(m)[core]
            ratios.extend(ratio[m[core] > ymin])
    if not ratios:
        return 0.0
    return float(np.percentile(ratios, 15))


def classify(d):
    w, h, area = d['bw'], d['bh'], d['area']
    length = max(w, h)
    line = length >= 8 and length * length >= 3 * area
    if d['negative']:
        if not line or d['overlap']:
            return None
        if length >= 64 and length**2 >= 6 * area:
            return 'real', '长而连续的暗线可能是桅杆、缆绳或其他画面结构，建议保留。'
        return 'dark', '局部有一段暗色细痕，可能来自景物或片基，需由用户确认。'
    smooth, near, edge = d['smooth'], d['near'], d['edge']
    fine, sharp, soft = d['fine'], d['sharp'], d['soft']
    if not d['neutral']:
        return 'real', '亮痕颜色随局部画面变化，可能是景物反光，建议保留。'
    if d['repeated']:
        return 'real', '亮点两侧在近等距处重复出现相同形状，更像有规律的结构或反光。'
    if length <= 20 and (d['lum'] < 0.30 or near):
        if d['lum'] < 0.30:
            return 'ambiguous', '暗背景中的小亮点可能是星点或灯，建议先确认。'
        return 'ambiguous', '亮点贴近暗色线状结构，需区分灰尘与真实零件反光。'
    if line and edge and length >= 12:
        return 'edge', '画幅边缘有细长的中性亮痕，需核对是否为划痕带。'
    if line and w > 2.5*h and not smooth and not near:
        return 'real', '亮线在纹理区近水平延伸，可能是水面高光或景物轮廓。'
    if near and line:
        return 'fiber', '细长亮痕贴着暗色结构，需在原尺寸核对是否为附着纤维。'
    if soft >= 5.5 and soft > sharp * 1.15 and fine < 7.5 and d['contrast'] < 0.075 and length >= 7:
        return 'soft', '中性浅斑以大尺度响应为主，边界较柔和。'
    if area > 250 and not line and not smooth:
        return 'real', '亮部在有纹理的区域内连成一片，可能是景物，需结合原图复看。'
    if d['strong_texture'] and length <= 8:
        return 'faint', '细点落在较强纹理中，可能涉及主体细节，需在原尺寸核实。'
    if sharp < 5 or (not smooth and fine < 5.5 and length <= 7):
        return 'faint', '局部亮点细小、响应接近候选阈值，需增强视图确认。'
    if smooth:
        return 'grain', '颗粒均匀的区域内有局部中性亮痕，边缘比周围颗粒突出。'
    return 'texture', '中性亮痕在有纹理的背景上突出，需区分灰尘和原有纹理。'


def fragments(mask, origin, core, full_shape):
    """只在核心区贴标签；相邻核心区的真实边界像素用于拼合，不重复计入重叠带。"""
    x0, y0 = origin
    tx, ty, xe, ye = core
    ch, cw = ye-ty, xe-tx
    height, width = full_shape
    sx, sy = tx-x0, ty-y0
    submask = mask[sy:sy+ch, sx:sx+cw]
    n, labels, stats, centers = cv2.connectedComponentsWithStats(submask.astype(np.uint8), connectivity=8)
    for i in range(1, n):
        x, y, w, h, area = (int(v) for v in stats[i])
        inside = labels[y:y+h, x:x+w] == i
        cx, cy = np.rint(centers[i]).astype(int)
        if not inside[cy-y, cx-x]:
            yy, xx = np.nonzero(inside)
            k = np.argmin((yy+y-cy)**2 + (xx+x-cx)**2)
            cx, cy = int(x+xx[k]), int(y+yy[k])
        # 保存右/下沿有响应的像素；左/上沿只查找已经扫描过的八邻居。
        # 对角线穿过四块交点时，同样能相认。
        lookup, store = [], []
        if x == 0 and tx > 0:
            for off in np.flatnonzero(inside[:,0]):
                lookup.extend((tx-1, ty+y+int(off)+v) for v in (-1,0,1))
        if y == 0 and ty > 0:
            for off in np.flatnonzero(inside[0]):
                lookup.extend((tx+x+int(off)+v, ty-1) for v in (-1,0,1))
        if x+w == cw and xe < width:
            store.extend((xe-1, ty+y+int(off)) for off in np.flatnonzero(inside[:,-1]))
        if y+h == ch and ye < height:
            store.extend((tx+x+int(off), ye-1) for off in np.flatnonzero(inside[-1]))
        d = dict(x=int(cx+tx), y=int(cy+ty), bx=x+tx, by=y+ty, bw=w, bh=h, area=area, largest=area)
        sl = np.s_[sy+y:sy+y+h, sx+x:sx+x+w]
        yield d, (int(cy+sy), int(cx+sx)), sl, inside, lookup, store


def combine(a, b):
    """坐标选较长/大的片段内一点，框与面积覆盖完整连通域。"""
    c = dict(a if a['largest'] >= b['largest'] else b)
    x, y = min(a['bx'],b['bx']), min(a['by'],b['by'])
    r = max(a['bx']+a['bw'], b['bx']+b['bw'])
    bottom = max(a['by']+a['bh'], b['by']+b['bh'])
    c.update(bx=x, by=y, bw=r-x, bh=bottom-y, area=a['area']+b['area'])
    for key in ('fine','sharp','soft','dark_score'):
        if key in c:
            c[key] = max(a[key], b[key])
    c['overlap'] = a['overlap'] or b['overlap']
    return c


class Seams:
    """仅跨核心区的片段留在内存中，按真实相邻像素合并；独立片段当场统计。"""
    def __init__(self):
        self.pixels = {}
        self.parent = []
        self.groups = {}
        self.joins = 0

    def root(self, i):
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def put(self, d, lookup, store):
        if not lookup and not store:
            return d
        roots = sorted({self.root(self.pixels[q]) for q in lookup if q in self.pixels})
        if roots:
            owner = roots[0]
            self.joins += len(roots)
            for i in roots:
                self.parent[i] = owner
                d = combine(self.groups.pop(i), d)
        else:
            owner = len(self.parent)
            self.parent.append(owner)
        self.groups[owner] = d
        for q in store:
            self.pixels[q] = owner
        return None


def repeats_along_structure(context, anchor, w, h):
    """已有亮点两侧有无等距、同形的亮纹，用于保护索具零件和成列灯光。"""
    cy, cx = anchor
    half = max(4, max(w,h)//2 + 2)
    radius = min(64, cy-half, cx-half, context.shape[0]-cy-half-1, context.shape[1]-cx-half-1)
    if radius < 2*half:
        return False
    stamp = context[cy-half:cy+half+1, cx-half:cx+half+1]
    if stamp.max() - stamp.min() < 0.01:
        return False
    r = half+radius
    surrounding = context[cy-r:cy+r+1, cx-r:cx+r+1]
    corr = cv2.matchTemplate(surrounding, stamp, cv2.TM_CCOEFF_NORMED)
    # 两侧允许最多两像素的间距或曲率偏差。
    other_side = cv2.dilate(corr[::-1,::-1], np.ones((5,5), np.uint8))
    match = (corr > 0.82) & (other_side > 0.82)
    yy, xx = np.ogrid[-radius:radius+1, -radius:radius+1]
    return bool(np.any(match & (xx*xx+yy*yy >= (2*half)**2)))


def scan_tile(j, origin, core, full_shape, rho0, ymin, seams):
    """取七尺度四档候选；暗线使用既有暗结构检测。核心区以外仅供计算响应。"""
    maps, mean, _, _ = scan4.seven_scales(j)
    mask, kinds = scan4.component_mask(maps)
    del kinds
    fine = np.maximum(maps['zF'], maps['lF'])
    sharp = np.maximum(fine, np.maximum(maps['zM'], maps['lM']))
    coarse = np.maximum(maps['zL'], maps['zX'])
    del maps
    rho = cv2.blur(det.grain_ratio(mean), (5,5))
    light = cv2.GaussianBlur(mean, (0,0), 8.0)
    context = cv2.GaussianBlur(mean-light, (0,0), 1.0)
    grain = (rho < 1.35*rho0) & (light > ymin)
    # 与四档复扫的环带判法相同：排除痕迹及其近邻，避免一条白纤维把自己的纯颗粒分区打穿。
    grain_map = grain.astype(np.float32)
    outer, inner = 257, 129
    neighbourhood = ((cv2.blur(grain_map, (outer,outer)) * outer**2
                      - cv2.blur(grain_map, (inner,inner)) * inner**2) / (outer**2-inner**2))
    delta = j - cv2.GaussianBlur(j, (0,0), 6.0)
    dark, dark_score = det.dark_structures(j)
    _, lab, st, _ = cv2.connectedComponentsWithStats(dark.astype(np.uint8), connectivity=8)
    line_len = np.maximum(st[:,2], st[:,3]).astype(float)
    is_line = (line_len >= 12) & (line_len**2 >= 3 * st[:,4])
    is_line[0] = False
    near = cv2.dilate(is_line[lab].astype(np.uint8), np.ones((13,13),np.uint8))
    del lab, j
    for negative, candidate_mask in ((False, mask), (True, dark)):
        for d, anchor, sl, inside, lookup, store in fragments(candidate_mask, origin, core, full_shape):
            d.update(negative=negative, overlap=False)
            if negative:
                d.update(dark_score=float(dark_score[sl][inside].max()), overlap=bool(mask[sl][inside].any()))
            else:
                colors = delta[sl][inside].mean(0)
                d.update(neutral=float(colors.min()) >= 0.35 * max(float(colors.max()), 1e-6),
                         contrast=float(colors.mean()), lum=float(light[anchor]),
                         smooth=bool(grain[anchor] or neighbourhood[anchor] >= 0.6),
                         near=bool(near[sl][inside].any()), strong_texture=bool(rho0 > 0 and rho[anchor] > 1.8*rho0),
                         fine=float(fine[sl][inside].max()), sharp=float(sharp[sl][inside].max()),
                         soft=float(coarse[sl][inside].max()))
                d['repeated'] = (max(d['bw'], d['bh']) <= 20 and (d['near'] or d['lum'] < 0.30)
                                 and repeats_along_structure(context, anchor, d['bw'], d['bh']))
            complete = seams[negative].put(d, lookup, store)
            if complete is not None:
                yield complete


class Representatives:
    """按类别完整计数，各类保留跨区域示例与全幅最显著示例。"""
    def __init__(self, width, height):
        self.width, self.height = width, height
        self.count = Counter()
        self.by_cell = defaultdict(dict)
        self.top = defaultdict(list)

    def add(self, d):
        w, h = d['bw'], d['bh']
        length = max(w,h)
        x, y = d['bx'], d['by']
        d['edge'] = min(x, y, self.width-x-w, self.height-y-h) < 24
        decision = classify(d)
        if decision is None:
            return
        cat, reason = decision
        if d['negative']:
            region, score = '暗色线状结构', d['dark_score']
        else:
            region = ('画幅边缘' if d['edge'] else '贴结构' if d['near'] else '纯颗粒区' if d['smooth']
                      else '疑似主体纹理' if d['strong_texture'] and length <= 8 else '纹理区')
            score = d['soft'] if cat == 'soft' else d['sharp']
        d = dict(x=d['x'], y=d['y'], bx=x, by=y, bw=w, bh=h, area=d['area'],
                 shape='线状' if length >= 8 and length**2 >= 3*d['area'] else '斑点',
                 region=region, category=cat, level=LEVEL[cat], reason=reason, score=round(score,2),
                 confidence='low' if cat in ('soft','fiber','edge','ambiguous','dark','faint') else 'medium')
        self.count[cat] += 1
        key = (d['x'] * 6 // self.width, d['y'] * 4 // self.height)
        if key not in self.by_cell[cat] or self.by_cell[cat][key]['score'] < d['score']:
            self.by_cell[cat][key] = d
        best = self.top[cat]
        if len(best) < PER_CLASS or best[-1]['score'] < d['score']:
            best.append(d)
            best.sort(key=lambda p: -p['score'])
            del best[PER_CLASS:]

    def select(self):
        groups = {}
        for cat, cells in self.by_cell.items():
            unique = {}
            for d in sorted(cells.values(), key=lambda p: -p['score']) + self.top[cat]:
                unique.setdefault((d['x'], d['y']), d)
            groups[cat] = list(unique.values())[:PER_CLASS]
        return [groups[cat][i] for i in range(PER_CLASS) for cat in LEVEL if i < len(groups.get(cat, []))][:PER_IMAGE]


def inspection(a, invert, convert, d):
    """左右两块均保留原像素尺寸。标记画在目标之外，刻度对应全图坐标。"""
    height, width = a.shape[:2]
    side = min(300, max(192, max(d['bw'], d['bh']) + 48))
    w, h = min(side, width), min(side, height)
    x = max(0, min(width-w, d['x']-w//2))
    y = max(0, min(height-h, d['y']-h//2))
    orig = convert(to8(a[y:y+h, x:x+w], invert))
    fl = (normalized(a[y:y+h,x:x+w],invert)*255 if os.environ.get('NF_POLARITY')=='negative' else orig.astype(np.float32))
    boost = np.clip((fl - cv2.GaussianBlur(fl, (0,0), 16.0)) * 4 + 128, 0, 255).astype(np.uint8)
    left, top, gap = 49, 50, 12
    panel = left+w
    canvas = Image.new('RGB', (2*panel+gap, top+h+6), (28,30,33))
    draw = ImageDraw.Draw(canvas)
    color = (240,210,102)
    for i, image in enumerate((orig, boost)):
        off = i*(panel+gap) + left
        canvas.paste(Image.fromarray(image), (off,top))
        draw.text((off-left+4,3), f"{d['id']}    X {d['x']}   Y {d['y']}   |   1:1" + ('   x4' if i else ''), fill='white')
        for xx in range((-x)%50, w, 50):
            draw.line((off+xx,top-5,off+xx,top-1), fill=color)
            draw.text((off+xx-5,top-20), str(x+xx), fill=color)
        for yy in range((-y)%50, h, 50):
            draw.line((off-5, top+yy, off-1,top+yy), fill=color)
            draw.text((off-left+3,top+yy-5), str(y+yy), fill=color)
        l, t = max(0, d['bx']-x-3), max(0, d['by']-y-3)
        r, b = min(w-1, d['bx']-x+d['bw']+2), min(h-1, d['by']-y+d['bh']+2)
        if l <= r and t <= b:
            draw.rectangle((off+l,top+t,off+r,top+b), outline=(36,219,205))
    return canvas


def generate(src, out, code):
    out.mkdir(parents=True, exist_ok=True)
    cv2.setNumThreads(1)
    start = time.monotonic()
    emit('读图',0)
    convert = cms.to_srgb(cms.icc_of(src))
    with pixels(src, out) as (a, invert):
        h, w = a.shape[:2]
        scale = min(1.0, 1600 / max(w,h))
        jpeg(out / 'overview.jpg', overview(a, invert, (max(1,round(w*scale)), max(1,round(h*scale))), convert))
        ymin = float(os.environ.get('NF_YMIN', 0.40))
        emit('找纯颗粒区',5)
        rho0 = grain_reference(a, invert, ymin)
        reps = Representatives(w,h)
        seams = [Seams(), Seams()]
        total_tiles = ((h+TILE-1)//TILE)*((w+TILE-1)//TILE)
        done = 0
        emit('取样检测',10,0,total_tiles)
        for y in range(0,h,TILE):
            for x in range(0,w,TILE):
                xe, ye = min(w,x+TILE), min(h,y+TILE)
                x0, y0 = max(0,x-HALO), max(0,y-HALO)
                tile = normalized(a[y0:min(h,ye+HALO), x0:min(w,xe+HALO)], invert)
                for d in scan_tile(tile, (x0,y0), (x,y,xe,ye), (h,w), rho0, ymin, seams):
                    reps.add(d)
                done += 1
                emit('取样检测',10+80*done/total_tiles,done,total_tiles)
        for seam in seams:
            for d in seam.groups.values():
                reps.add(d)
        selected = reps.select()
        emit('生成取样裁切',92)
        for n, d in enumerate(selected,1):
            d.update(id=f'{code}-{n:02}', crop=f'候选_{n:02}.jpg')
            inspection(a, invert, convert, d).save(out/d['crop'], quality=96, subsampling=0)
    counts = {str(k): 0 for k in (1,2,3,4,'ask','ok')}
    for cat, amount in reps.count.items():
        counts[str(LEVEL[cat])] += amount
    total = sum(counts.values())
    ix = dict(sample_seconds=time.monotonic()-start, pixels=w*h, scan=inspect_tiff(src), detector_version=1, width=w, height=h, total=total, counts=counts, seam_joins=sum(seam.joins for seam in seams),
              category_counts={cat:reps.count[cat] for cat in LEVEL}, candidates=selected)
    (out/'index.json').write_text(json.dumps(ix, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f'{code} 全幅 {w}×{h}；检测候选 {total}，抽样 {len(selected)}。新增候选（1、2、3、4 档、先问、保留）',
          ' / '.join(str(n) for n in counts.values()), flush=True)


if __name__ == '__main__':
    try:
        generate(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
    except (OSError, ValueError, cv2.error) as e:
        sys.exit('示意检测失败：' + str(e))
