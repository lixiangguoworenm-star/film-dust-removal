"""根据 TIFF 标签、实测扫描和本项目的执行记录生成选档信息。"""
import math
import os
from pathlib import Path
import statistics

# (名字，名义比例，常见曝光区域毫米)。等比例画幅只能由可信的扫描尺寸或片边再区分。
FORMATS = (
    ('135', 3/2, (36, 24)), ('半格', 4/3, (24, 18)), ('6×4.5', 4/3, (56, 42)),
    ('6×6', 1, (56, 56)), ('6×7', 7/6, (69, 56)), ('6×8', 8/6, (76, 56)),
    ('6×9', 1.5, (84, 56)), ('6×12', 2, (112, 56)), ('6×17', 17/6, (168, 56)),
    ('XPan', 65/24, (65, 24)), ('4×5', 1.25, (120, 96)))
FORMAT_NAMES = {n for n, _, _ in FORMATS}
# 预算假设（秒/处），不是模型实测速度。依据 references/candidate-review.md 的双读，
# strength-levels.md 的白痕增强与 2 倍专查，audit_pack 的两类复核检查图。
READ_SECONDS = {'qa': (1,5), 'texture': (1, 4), 'soft': (2, 7), 'subject': (3, 10), 'audit': (1, 5)}
# 本机两张约 10 MP 测试片，历史 sample 各约 13 s，一级 run 11–27 s（六工作进程）。
BASE_RATIO = (0.8, 2.1)
AUDIT_BUDGET = {1: (24, 12), 2: (24, 16), 3: (36, 32), 4: (48, 48)}


def guess(width, height, mm=None):
    wide, short = sorted((width, height), reverse=True)
    ratio = wide / short
    candidates = sorted((min(abs(ratio/r-1), abs(ratio/(dims[0]/dims[1])-1)), name, dims)
                        for name, r, dims in FORMATS)
    if candidates[0][0] > .08:
        return dict(name='',candidates=[],label='无法判断（比例与常见画幅不符，可能已裁切）')
    near = [c for c in candidates if c[0] <= .03] or [candidates[0]]
    if mm and candidates[0][0] <= .03:
        dimensions = sorted(mm, reverse=True)
        fit = [c for c in near if all(abs(x/y-1) < .12 for x, y in zip(dimensions, c[2]))]
        if fit:
            near = sorted(fit, key=lambda c: sum(abs(x/y-1) for x, y in zip(dimensions,c[2])))
            if len(near) == 1:
                return dict(name=near[0][1], label='约 '+near[0][1]+'（比例及毫米数相符）')
    names = [c[1] for c in near]
    # 135 与 6×9 共用比例；即使有裁切偏差也保留这一歧义。
    best = near[0]
    if len(names) == 1 and best[0] > .03:
        names = [c[1] for c in candidates if abs(c[0]-best[0]) < .005]
    ambiguous = len(names) > 1
    label = '约 ' + ' / '.join(names) + ('（也可能是裁切过）' if candidates[0][0] > .03 else
                                          '（比例接近，需看片边）' if ambiguous else '（按比例推断）')
    return dict(name='', candidates=names, label=label)


CAMERA_LABEL='翻拍，画幅无法从像素尺寸判断（像素比例来自相机，不是底片）'
def current_format(meta):
    from film_formats import CAMERA
    if meta.get('capture')=='camera' or str(meta.get('input_format') or '').lower() in CAMERA:
        return dict(name='',candidates=[],label=CAMERA_LABEL)
    mm=meta.get('mm')
    if meta.get('width') and meta.get('height'):
        return guess(*(mm if mm and min(mm)>0 else (meta['width'],meta['height'])),mm=mm)
    return meta.get('format') or {}


def inspect_tiff(src):
    import tifffile
    with tifffile.TiffFile(src) as tif:
        pg = tif.pages[0]
        w, h = pg.imagewidth, pg.imagelength
        tags = pg.tags
        bits = pg.bitspersample
        if isinstance(bits, tuple):
            bits = '/'.join(map(str,bits))
        dpi = mm = None
        unit = int(tags[296].value) if 296 in tags else 2  # TIFF 默认每英寸，NONE 仅表示比例。
        if unit in (2, 3) and 282 in tags and 283 in tags:
            def resolution(tag):
                val = tags[tag].value
                value = val[0]/val[1] if isinstance(val, tuple) and val[1] else float(val) if not isinstance(val, tuple) else 0
                return value * (2.54 if unit == 3 else 1)
            dx, dy = resolution(282), resolution(283)
            if min(dx,dy) > 0 and all(map(math.isfinite,(dx,dy))):
                dpi = [dx,dy]
                mm = [round(25.4*w/dx,1),round(25.4*h/dy,1)]
        # Photoshop 的 34377 是通用资源标签，单靠它不能证明有图层。
        layers = False
        if 37724 in tags:
            import struct
            tag = tags[37724]
            # 只读图层信息区块的头与图层计数；ImageSourceData 可以有几百 MB。
            handle = tif.filehandle
            handle.seek(tag.valueoffset)
            head = handle.read(min(tag.count, 40))
            start = head.find(b'\x00') + 1 if head.startswith(b'Adobe Photoshop Document Data Block') else 0
            end = tag.valueoffset + tag.count
            pos = tag.valueoffset + start
            while pos+12 <= end:
                handle.seek(pos)
                sig = handle.read(4)
                if sig not in (b'8BIM', b'MIB8', b'8B64', b'46B8'):
                    break
                little = sig in (b'MIB8', b'46B8')
                key = handle.read(4)[::-1] if little else handle.read(4)
                endian = '<' if little else '>'
                nbytes = 8 if sig in (b'8B64', b'46B8') else 4
                length = int.from_bytes(handle.read(nbytes), 'little' if little else 'big')
                if key in (b'Layr', b'Lr16', b'Lr32') and length >= 2 and handle.tell()+2 <= end:
                    layers = bool(struct.unpack(endian+'h', handle.read(2))[0])
                    if layers: break
                pos += 8+nbytes+length+(4-length%4)%4
        orientation = int(tags[274].value) if 274 in tags else 1
        horizontal = (h >= w) if orientation in (5,6,7,8) else (w >= h)
        # 非方形像素时，物理长宽比优先。
        fmt = guess(*(mm if mm and min(mm)>0 else (w,h)), mm=mm)
        return dict(width=w, height=h, bits=bits, channels=pg.samplesperpixel,
                    photometric=int(pg.photometric),color={0:'灰度',1:'灰度',2:'RGB',6:'YCbCr'}.get(int(pg.photometric),pg.photometric.name),
                    icc=34675 in tags, dpi=dpi, mm=mm, bytes=os.stat(src).st_size, layers=layers,
                    pages=len(tif.pages), horizontal=horizontal, format=fmt)


def workers(requested=None):
    cores = os.cpu_count() or 1
    try: requested = int(os.environ.get('DUST_WORKERS','6') if requested is None else requested)
    except (TypeError,ValueError): requested=6
    return cores, min(cores, max(1, requested))


def estimates(rows, history, reviewer, project_workers=None):
    cores,count=workers(project_workers)
    def positive(value):
        return type(value) in (float,int) and math.isfinite(value) and value>0
    valid=[t for t in history if isinstance(t,dict) and positive(t.get('seconds')) and positive(t.get('pixels'))]
    observed=[t['seconds']/t['pixels']*(.5+.5*t.get('workers',count)/count)
              for t in valid if t.get('kind')=='run' and t.get('cold') and positive(t.get('workers',count))]

    output = {}
    for name, row in rows.items():
        seconds, pixels = row.get('sample_seconds'), row.get('pixels')
        counts = row.get('counts') or {}
        if not positive(seconds) or not positive(pixels) or not counts:
            continue
        # 读写与逐位校验为串行，只缩放可并行的检测部分。
        factor = .5+.5*min(cores,6)/count
        lo, hi = (pixels*statistics.median(observed)*.8, pixels*statistics.median(observed)*1.4) if observed else (
            seconds*BASE_RATIO[0]*factor, seconds*BASE_RATIO[1]*factor)
        texture, soft, subject = [counts.get(str(k),0) for k in (2,3,4)]
        levels = {}
        for lv in range(1,5):
            # SKILL.md 的执行者自查每图 2–3 处，取上限安排时间。
            parts = [('qa',3,1)]
            if lv >= 2: parts.append(('texture',texture,2))
            if lv >= 3: parts.append(('soft',soft,1))
            if lv >= 4: parts.append(('subject',subject,1))
            # 首轮修补检查与搜查图为预算上限，受可用候选和原图瓦片数限制。
            audit = 0
            if reviewer:
                regions, tiles = AUDIT_BUDGET[lv]
                meta = row.get('scan') or {}
                audit = min(regions,sum(counts.get(str(k),0) for k in range(1,lv+1))) + min(
                    tiles, (1+math.ceil(max(0,meta.get('width',0)-900)/860))*(1+math.ceil(max(0,meta.get('height',0)-600)/560)))
                parts.append(('audit',audit,1))
            run_factor = 1 if lv==1 else 1.25
            low = lo*run_factor + sum(n*reads*READ_SECONDS[k][0] for k,n,reads in parts)
            high = hi*run_factor + sum(n*reads*READ_SECONDS[k][1] for k,n,reads in parts)
            levels[str(lv)] = dict(low=math.ceil(low), high=math.ceil(high),
                                   places=sum(n for _,n,_ in parts), reads=sum(n*r for _,n,r in parts),
                                   audit=audit)
        output[name] = levels
    totals = {}
    if rows and len(output)==len(rows):
        for lv in ('1','2','3','4'):
            totals[lv] = {k:sum(levels[lv][k] for levels in output.values()) for k in ('low','high','places','reads','audit')}
    # 返工实测只校准下一次返工，不冒充全幅初扫时间。
    reworks = [t for t in valid if t.get('kind')=='rework']
    rework_seconds = (round(statistics.median(t['seconds']/t['pixels'] for t in reworks) *
                            sum(row.get('pixels',0) for row in rows.values())) if reworks else None)
    return dict(images=output, total=totals, cores=cores, workers=count, calibrated=bool(observed and output), rework_batch_seconds=rework_seconds)

