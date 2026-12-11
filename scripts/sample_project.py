"""执行者在选档前生成检查图、登记抽样判断与各档增量。"""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import film_formats
import scan_plan
import station_progress

import review_station as station

# 与强度页九类一致；执行者也可以把候选判成颗粒或检测噪声。
CATEGORIES = {
    'grain': (1, '纯颗粒区灰尘点或毛发'),
    'texture': (2, '纹理区灰尘点'),
    'soft': (3, '柔和白痕'),
    'fiber': (3, '贴线纤维'),
    'edge': (3, '画幅边缘划痕带'),
    'faint': (4, '主体细点或极淡点'),
    'ambiguous': ('ask', '索具或暮色天空的可疑亮点'),
    'dark': ('ask', '暗色痕迹'),
    'real': ('ok', '真实细节'),
    'nondefect': ('ok', '不是瑕疵'),
}
FIELDS = ('category', 'level', 'confidence', 'reason')


def source_stamp(image):
    stat = os.stat(image['orig'])
    return [image['orig'], stat.st_size, stat.st_mtime_ns] + (['negative',image.get('base')] if image.get('polarity')=='negative' else [])


def prepare(project, allow_scan, check_executor):
    root = Path(project.root) / '示意'
    if root.is_symlink():
        raise ValueError('示意目录需要位于项目内。')
    root.mkdir(exist_ok=True)
    images = []
    stamps = []
    used_dirs = {'sample.json'}
    py = None
    for image in project.d['images']:
        check_executor()
        stamp = source_stamp(image)
        # 旧项目中的大小写重名、以及与清单同名的照片也要各自可访问。
        directory = image['name']
        if directory.casefold() in used_dirs:
            directory = '_' + image['code'] + '_' + directory
        used_dirs.add(directory.casefold())
        dest = root / directory
        if dest.parent != root or directory in ('.', '..') or dest.is_symlink():
            raise ValueError('检查图目录需位于项目的示意目录内。')
        index = station.jload(dest / 'index.json', {}) or {}
        cached = (index.get('detector_version') == 1 and index.get('source') == stamp
                  and (dest / 'overview.jpg').is_file()
                  and all((dest / c['crop']).is_file() for c in index.get('candidates', [])))
        complete=(index.get('sample_seconds') or 0)>0 and (index.get('pixels') or 0)>0 and bool(index.get('scan'))
        if not cached or not complete:
            previous_crops={c.get('crop') for c in index.get('candidates',[])}
            # 原片或检查图已变更，旧登记不能继续用于选档。
            if not allow_scan and not cached:
                raise ValueError('检查图尚未生成或原图已变更。请先重新运行 sample，再看图提交。')
            if py is None:
                py = project.py()
            # 扫描或写盘中断时，下次只需重做未完成的图片。
            print(f'[{image["code"]}] 正在全幅检测 {image["name"]} …', flush=True)
            with tempfile.TemporaryDirectory(prefix='.生成_', dir=root) as staging:
                station_progress.phase(project.station(),'sample','sampling','正在取样 '+image['name'],active=True,image=image['name'])
                picture = station_progress.Picture(project.station(), image['name'], '取样')
                picture.tick('读图',0)
                project.stream([py,'-IB',str(Path(__file__).with_name('sample_scan.py')),
                                film_formats.source(image),staging,image['code']],dict(os.environ,**film_formats.environment(image)),picture)
                picture.finish('取样完成')
                staged = Path(staging)
                with (staged / 'index.json').open(encoding='utf-8') as f:
                    index = json.load(f)
                check_executor()
                if source_stamp(image) != stamp:
                    raise ValueError('原图在取样期间发生变更，请重新运行 sample。')
                # 依次替换 JPEG，最后发布完整索引。
                dest.mkdir(exist_ok=True)
                (dest / 'index.json').unlink(missing_ok=True)
                names = {'overview.jpg', *(c['crop'] for c in index['candidates'])}
                for name in names:
                    os.replace(staged / name, dest / name)
                for old in dest.glob('候选_*.jpg'):
                    if old.name in previous_crops and old.name not in names and re.fullmatch(r'候选_[0-9]+\.jpg', old.name):
                        old.unlink()
                index['source'] = stamp
                station.jsave(str(dest / 'index.json'), index)
        stamps.append([image['code'], image['name'], stamp, [
            [c['id'], c['bx'], c['by'], c['bw'], c['bh']] for c in index['candidates']
        ]])
        data = {k: v for k, v in index.items() if k != 'source'}
        film_formats.scan_labels(data['scan'],image)
        data.update(name=image['name'], code=image['code'], directory=directory)
        images.append(data)
        counts = '，'.join(f'{k}={v}' for k, v in data['counts'].items())
        print(f'{image["name"]}：共 {data["total"]} 处，抽样 {len(data["candidates"])} 处（{counts}）。检查图在 {dest}', flush=True)
    batch_id = hashlib.sha256(json.dumps(stamps, ensure_ascii=False).encode('utf-8')).hexdigest()
    return images, batch_id


def health(root, images):
    """已发布的示意还能不能用（只读，不改文件）。
    stale：示意生成后原图被换过（只查没有登记原图指纹的旧项目；新项目由 check_source 直接拦住）。
    untimed：旧版本取样缓存缺计时，整批耗时估不出来，要重跑 sample 补测。"""
    root = Path(root)
    doc = station.jload(root / '示意' / 'sample.json', {}) or {}
    if not isinstance(doc, dict) or not doc.get('images'):
        return dict(stale=[], untimed=[])
    rows = station.jload(root / '复查站' / 'feedback' / 'planning.json', {}) or {}
    entries = [i for i in doc['images'] if isinstance(i, dict)]
    by_code = {i.get('code'): i for i in entries if i.get('code')}
    by_name = {i.get('name'): i for i in entries if i.get('name')}
    stale, untimed = [], []
    for image in images:
        entry = by_code.get(image.get('code')) or by_name.get(image.get('name'))
        if entry is None:
            stale.append(image['name']); continue
        if not image.get('source_stamp'):
            index = station.jload(root / '示意' / str(entry.get('directory') or image['name']) / 'index.json', {}) or {}
            try: current = source_stamp(image)
            except OSError: current = None
            if current is not None and index.get('source') is not None and index['source'] != current:
                stale.append(image['name']); continue
        row = rows.get(image['name'], {}) or {}
        if not ((row.get('sample_seconds') or 0) > 0 and (row.get('pixels') or 0) > 0):
            untimed.append(image['name'])
    return dict(stale=stale, untimed=untimed)


def read_judgments(path, sample_id, candidates):
    try:
        with open(path, encoding='utf-8') as f:
            doc = json.load(f)
    except (OSError, ValueError) as e:
        raise ValueError(f'无法读取分级 JSON：{e}') from e
    if not isinstance(doc, dict) or not isinstance(doc.get('judgments'), list):
        raise ValueError('JSON 需包含 judgments 数组。')
    if doc.get('sample_id') != sample_id:
        raise ValueError('这份分级来自另一批检查图，请重新查看当前批次。')
    judgments = {}
    for row in doc['judgments']:
        if not isinstance(row, dict):
            raise ValueError('每条判断都应是带 id 的对象。')
        key = row.get('id')
        if not isinstance(key, str) or key not in candidates:
            raise ValueError(f'未知候选编号：{key}')
        if key in judgments:
            raise ValueError(f'候选编号重复：{key}')
        cat, level, conf, reason = (row.get(k) for k in FIELDS)
        if not isinstance(cat, str) or cat not in CATEGORIES:
            raise ValueError(f'{key} 的类别无效：{cat}')
        if type(level) not in (str, int) or level != CATEGORIES[cat][0]:
            raise ValueError(f'{key} 的档位应与类别对应：{CATEGORIES[cat][0]}')
        if conf not in ('high', 'medium', 'low'):
            raise ValueError(f'{key} 的把握度应为 high、medium 或 low。')
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError(f'{key} 缺少一句目视依据。')
        judgments[key] = dict(category=cat, level=level, confidence=conf, reason=reason.strip())
    missing = candidates - judgments.keys()
    if missing:
        raise ValueError(f'还有 {len(missing)} 个抽样编号缺判断：{", ".join(sorted(missing)[:12])}')
    return judgments


def corrections(path, images):
    with open(path, encoding='utf8') as f:
        changes = json.load(f).get('formats', {})
    if not isinstance(changes,dict):
        raise ValueError('formats 应按图片代号填写。')
    codes = {im['code'] for im in images}
    for code, item in changes.items():
        if (code not in codes or not isinstance(item,dict) or item.get('name') not in scan_plan.FORMAT_NAMES
                or not isinstance(item.get('reason'),str) or not 0 < len(item['reason'].strip()) <= 300):
            raise ValueError('画幅修正须包含本批代号、支持的画幅名和 1 至 300 字的可见依据。')
    return {key:dict(name=item['name'],reason=item['reason'].strip()) for key,item in changes.items()}


def backfill(project):
    """旧复查站首次升级时仅读 TIFF 表头，留下已有取样的分级。"""
    path = Path(project.station())/'feedback'/'planning.json'
    rows = station.jload(path,{})
    missing = [im for im in project.d['images'] if not rows.get(im['name'],{}).get('scan') and Path(im['orig']).is_file()]
    if not missing: return
    measurements = subprocess.check_output([project.py(),'-IB',str(Path(__file__).with_name('tinfo.py')),
                                            '--json',*(film_formats.source(im) for im in missing)],text=True)
    info = json.loads(measurements)
    old = station.jload(Path(project.root)/'示意'/'sample.json',{}) or {}
    samples = {im['name']:im for im in old.get('images',[])}
    with station.locked(project.station()):
        rows = station.jload(path,{})
        for im,scan in zip(missing,info):
            row = rows.setdefault(im['name'],{})
            sample = samples.get(im['name'],{})
            for k in ('counts','sample_seconds','pixels','format_override'):
                if k in sample: row.setdefault(k,sample[k])
            row['scan'] = film_formats.scan_labels(scan,im)
        station.jsave(path,rows)


def planning(project, images):
    path = Path(project.station())/'feedback'/'planning.json'
    rows = station.jload(path,{})
    for im in images:
        previous = rows.get(im['name'],{})
        row = {k:im[k] for k in ('scan','counts','sample_seconds','pixels','format_override') if k in im}
        if 'scan' not in row and 'scan' in previous:
            row['scan'] = previous['scan']
        rows[im['name']] = row
    station.jsave(path,rows)


def publish(images, judgments, sample_id, output):
    for im in images:
        for c in im['candidates']:
            auto = {k: c[k] for k in FIELDS}
            decision = auto if judgments is None else judgments[c['id']]
            c['auto'] = auto
            c['changed'] = any(auto[k] != decision[k] for k in ('category', 'level'))
            if c['changed']:
                for field, counts in [('category', im['category_counts']), ('level', im['counts'])]:
                    old, new = str(auto[field]), str(decision[field])
                    counts[old] -= 1
                    counts[new] = counts.get(new, 0) + 1
            c.update(decision)
    station.jsave(str(output), dict(version=1, sample_id=sample_id,
                                   mode='auto' if judgments is None else 'reviewed', images=images))
