"""登记实际生成的中间文件。老项目没有清单的文件由用户保留。"""
import hashlib
import os
from pathlib import Path
import shutil
import stat
import json
import re
import subprocess
import uuid

import review_station as station

CACHE_NAMES = frozenset((
    'orig_cache.npy', 'orig_cache.rgb16.npy', 'stage0.npy', 'stage1.npy', 'scan.done',
    'Y4.npy', 'gate_full.npy', 'gate_smooth4.npy', 'gate_top4.npy', 'mask_smooth.npy',
    'smooth_comps.pkl', 'review.pkl', 'review_index.json', 'cands.pkl', 'verdicts.json',
    'mask_t2.npy', 'mask_t2_cand.npy', 'mask_sky_eff.npy', 'mask_phantom.npy', 'final.npy', 'user_restore.npy',
    'user_togen.npy', 'user_gen.npy', 'user_ghost.npy', 'user_masks.prev.npz',
    'scan_gate.log', 'sheets.log', 'finalize.log',
))

def identity(path):
    try:
        s = path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISREG(s.st_mode):
        return [s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns]
    return None

def original_paths(project):
    return [Path(im['orig']).resolve() for im in project.d['images']]

def protect(path, originals):
    path = Path(path)
    if path.is_symlink() or path.resolve() != path.absolute():
        raise ValueError('项目输出路径经过符号链接：' + str(path))
    for orig in originals:
        if orig == path or (path.exists() and orig.exists() and path.samefile(orig)):
            raise ValueError('目标是已登记原图，请保留原图并恢复项目工作文件：' + str(path))

def validate_layout(root, images):
    root = Path(root).resolve()
    originals = [Path(im['orig']).resolve() for im in images]
    managed = [root/name for name in ('复查站','示意','返工','复核','上一版','成片')]
    for im in images:
        if not str(im['code']).isalnum(): raise ValueError('图片代号无效')
        for branch in ('work','sheets'):
            managed.append(root/branch/im['code'])
        alternate=im.get('work_directory')
        if alternate:
            if Path(alternate).name!=alternate or alternate in ('.','..') or '\\\\' in alternate:
                raise ValueError('项目工作目录名无效')
            managed.append(root/'work'/alternate)
    managed.append(root/'work'/'示意')
    for path in ('project.json','交付说明.md'):
        protect(root/path,originals)
    for folder in managed:
        if folder.resolve() != folder:
            raise ValueError('项目工作目录不能经过符号链接：' + str(folder))
        for orig in originals:
            if folder == orig or folder in orig.parents:
                raise ValueError('登记原图位于程序需要重建的子目录，请另选项目目录：' + str(orig))

def protect_work(project, im):
    originals=original_paths(project)
    for folder in (Path(project.wk(im)),Path(project.sheets(im))):
        if folder.is_dir():
            for item in folder.iterdir():
                if item.is_symlink() or item.is_file(): protect(item,originals)

def snapshot(project, im):
    wk = Path(project.wk(im))
    return {name: identity(wk/name) for name in CACHE_NAMES}

CLAIMED='claimed'

def claim(project, im, names=CACHE_NAMES):
    """开工前按固定名单先登记本程序将要生成的缓存（此刻还不存在的那些）。
    运行中断、换执行者后续跑或直接清理时，再按当时的文件身份补登记，所以中断留下的缓存也能回收。
    开工前就已存在却没有记录的文件来历不明，照旧保留。"""
    wk=Path(project.wk(im))
    book=project.d.setdefault('generated_files',{})
    changed=False
    for name in names:
        path=wk/name
        key=str(path.relative_to(project.root))
        if key in book: continue
        if identity(path) is None and not path.is_symlink():
            book[key]=CLAIMED; changed=True
    if changed: project.save()

def settle(project):
    """把已预先登记、现已生成的缓存补上文件身份。"""
    book=project.d.get('generated_files',{})
    root=Path(project.root)
    for key, stamp in list(book.items()):
        if stamp==CLAIMED:
            current=identity(root/key)
            if current is not None: book[key]=current

def refresh(project, im, names):
    """本程序刚改写过的、已在册的缓存：更新登记的文件身份。"""
    wk=Path(project.wk(im))
    book=project.d.setdefault('generated_files',{})
    for name in names:
        key=str((wk/name).relative_to(project.root))
        current=identity(wk/name)
        if key in book and current is not None: book[key]=current
    project.save()

def register_cache(project, im, before):
    wk=Path(project.wk(im))
    book=project.d.setdefault('generated_files',{})
    for name, old in before.items():
        path=wk/name
        key=str(path.relative_to(project.root))
        current=identity(path)
        if current is not None and (old is None or book.get(key)==CLAIMED or (key in book and old==book[key])):
            book[key]=current

def register(project, path):
    path=Path(path)
    project.d.setdefault('generated_files',{})[str(path.relative_to(project.root))]=identity(path)

def cleanable(parts):
    return ((len(parts)==3 and parts[0]=='work' and (parts[2] in CACHE_NAMES or re.fullmatch(r'[0-9a-f]{32}_(?:检测工作图|解码)\.tiff|编码前_[0-9a-f]{16}\.tiff',parts[2])))
            or (len(parts)==3 and parts[0]=='上一版' and parts[2].endswith('.tiff')))

def clean(project):
    """只删登记过、身份一致、在缓存名单内、不是链接也不是原图的文件。返回 (删除份数, 释放字节, 保留清单[(相对路径, 字节, 原因)])。"""
    settle(project)
    book=project.d.get('generated_files',{})
    originals=original_paths(project)
    count=freed=0
    why={}
    root=Path(project.root).resolve()
    for key, stamp in list(book.items()):
        path=root/key
        if path.resolve()!=path or root not in path.parents:
            why[key]='路径经过链接，不删'; continue
        if not stamp or stamp==CLAIMED:
            continue
        if identity(path)!=stamp:
            if identity(path) is not None: why[key]='登记后文件已改变（或项目被复制、移动过），为安全起见保留'
            continue
        if not cleanable(path.relative_to(root).parts):
            why[key]='不在可回收的缓存名单'; continue
        try:
            protect(path,originals)
        except ValueError as error:
            why[key]='原图保护检查未通过：'+str(error); continue
        size=path.stat().st_size
        path.unlink()
        del book[key]
        count+=1; freed+=size
    project.save()
    kept=[]
    for folder in ('work','上一版'):
        top=root/folder
        if not top.is_dir(): continue
        for item in sorted(top.rglob('*')):
            if item.is_dir() and not item.is_symlink(): continue
            if item.name.startswith('._'): continue
            key=str(item.relative_to(root))
            try: size=item.lstat().st_size
            except OSError: continue
            if item.is_symlink(): reason='是链接，不删'
            elif key in why: reason=why[key]
            elif key in book and book[key]==CLAIMED: reason='预先登记后尚未核对身份，保留'
            elif cleanable(item.relative_to(root).parts): reason='没有生成记录（旧版本项目，或在旧版本中断时生成），按规则保留'
            else: reason='不在可回收的缓存名单（示意、页面或其他文件）'
            kept.append((key,size,reason))
    return count,freed,kept

def digest(path):
    result=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(4*1024*1024),b''):
            result.update(block)
    return result.hexdigest()

def begin_rebuild(project, image, key, report, local):
    """在改动蒙版前保存这次操作专属的只读基准。记录存在时绝不以新成片替换基准。"""
    tx=image.get('rebuild')
    if tx:
        if tx['key']!=key:
            raise ValueError('已有待完成的返工，请先续跑原操作：'+str(tx['report']))
        return tx
    output=Path(project.out(image))
    protect(output,original_paths(project))
    if image.get('planned')==key or not image.get('built_with') or not output.is_file():
        raise ValueError('缺少可证明的返工前成片，请从本轮开始前的备份恢复成片及相应项目记录：'+str(output))
    folder=Path(project.root)/'上一版'/uuid.uuid4().hex
    folder.mkdir(parents=True)
    baseline=folder/output.name
    shutil.copyfile(output,baseline)
    signature=digest(baseline)
    if signature!=digest(output):
        raise ValueError('保存基准期间成片发生变化，请恢复后重试')
    if image.get('output_sha256') and signature!=image['output_sha256']:
        raise ValueError('当前成片与上次发布的摘要不一致，请恢复已核对的成片：'+str(output))
    register(project,baseline)
    if image.get('encoding_master'):
        master=Path(project.wk(image))/image['encoding_master']
        if digest(master)!=image.get('encoding_sha256'): raise ValueError('编码前的无损核对基准已改变')
        shutil.copyfile(master,folder/'编码前.tiff')
        if digest(folder/'编码前.tiff')!=image['encoding_sha256']: raise ValueError('无损基准复制失败')
        register(project,folder/'编码前.tiff')
    tx=dict(key=key, baseline=str(baseline.relative_to(project.root)), sha256=signature,
            report=str(Path(report).relative_to(project.root)), local=local, planned=False, published=False,
            prior={k:image.get(k) for k in ('built_with','planned','level','level_changed','skip_cands')})
    image['rebuild']=tx
    project.save()
    return tx

class ProofFailed(ValueError):
    """框外比较已完整算出且不为 0。与“比较中断、计数缺失”不同，重跑同一返工必然得到同样结果。"""
    def __init__(self,message,nums):
        super().__init__(message)
        self.nums=nums

def prove(project,image,candidate):
    tx=image['rebuild']
    report=Path(project.root)/tx['report']
    baseline=Path(project.root)/tx['baseline']
    if not baseline.is_file() or digest(baseline)!=tx['sha256'] or baseline.samefile(candidate):
        raise ValueError('返工基准缺失、改变或与候选是同一文件，请恢复：'+str(baseline))
    if not tx['local']:
        return
    file=report/'report.json'
    data=station.jload(file,{})
    if data.get('image')!=image['name'] or not data.get('findings'):
        raise ValueError('缺少本图的返工框或报告：'+str(file))
    for k in ('outside_boxes_changed','outside_boxes_redrawn'):
        data.pop(k,None)
    station.jsave(file,data)
    from film_formats import native_export
    if native_export(image):
        if image.get('encoding_master'):
            baseline=baseline.parent/'编码前.tiff'
            if digest(baseline)!=image.get('encoding_sha256'): raise ValueError('编码前基准不一致')
            candidate=candidate.parent/'编码前.tiff'
        print(project.sh(image,'native_output.py','check',report,baseline,candidate,json.dumps(image)).strip(),flush=True)
    else:
        print(project.sh(image,'rework.py','check',report,baseline,candidate).strip(),flush=True)
    data=station.jload(file,{})
    nums=[data.get(k) for k in ('outside_boxes_changed','outside_boxes_redrawn')]
    if all(type(n) is int and n>=0 for n in nums) and any(nums):
        # 比较完整完成、结果确定：这次返工做不到框外 0 改动。由调用方放弃本次返工并如实告知用户。
        raise ProofFailed('框外证明未通过：新增或撤销 / 重绘 = '+str(nums),nums)
    if not all(type(n) is int and n==0 for n in nums):
        raise ValueError('框外证明未通过：新增或撤销 / 重绘 = '+str(nums))
    data['baseline_sha256']=tx['sha256']
    station.jsave(file,data)

def validate_publication(project,image):
    tx=image.get('rebuild')
    if not tx: return
    base=Path(project.root)/tx['baseline']
    output=Path(project.out(image))
    if (not tx['published'] or not base.is_file() or digest(base)!=tx['sha256']
            or not output.is_file() or digest(output)!=tx.get('candidate_sha256')):
        raise ValueError('返工发布证据不完整，请恢复本轮基准和已核对的成片：'+str(base))
    if tx['local']:
        report=station.jload(Path(project.root)/tx['report']/'report.json',{})
        nums=[report.get(k) for k in ('outside_boxes_changed','outside_boxes_redrawn')]
        if not all(type(n) is int and n==0 for n in nums) or report.get('baseline_sha256')!=tx['sha256']:
            raise ValueError('本轮同档返工缺少与基准匹配的双零记录：'+str(tx['report']))

def legacy_gray(project):
    """旧 RGB 项目可直接续跑。灰度旧成片及缓存需要用原 TIFF 的极性重新核对。"""
    rows=station.jload(Path(project.station())/'feedback'/'planning.json',{})
    unknown=[]; white=[]
    for image in project.d['images']:
        if image.get('pixel_model')==2: continue
        scan=rows.get(image['name'],{}).get('scan',{})
        if scan.get('photometric')==0:
            white.append(image)
        elif 'photometric' not in scan and scan.get('color') not in ('RGB','YCbCr'):
            unknown.append(image)
    if unknown:
        env=Path(project.d['venv'])
        py=env/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
        if not py.is_file(): raise ValueError('旧项目仍需核对 TIFF 极性，请恢复项目 Python 环境。')
        cmd=[str(py),'-IB',str(Path(__file__).with_name('tinfo.py')),'--json']+[im['orig'] for im in unknown]
        scans=json.loads(subprocess.check_output(cmd,text=True))
        white.extend(im for im,scan in zip(unknown,scans) if scan['photometric']==0)
    return white

def upgrade_pixels(project):
    import output_names
    changed=False
    for image in legacy_gray(project):
        if image.get('rebuild'): raise ValueError('请先恢复本轮返工开始前的项目记录，再重建旧灰度片。')
        directory=Path(project.root)/'成片'
        prev=Path(project.out(image))
        if prev.is_file():
            image['previous_gray_output']=prev.name
            reserved={output_names.current(im).casefold() for im in project.d['images']}
            image['output_file']=output_names.choose(directory,image,{},None,None,[],reserved,own=False)
        image['work_directory']=image['code']+'_rgb16_'+uuid.uuid4().hex[:8]
        image['in_station']=False
        for key in ('built','built_with','stats','planned','output_sha256'):
            image.pop(key,None)
        print('旧灰度片将使用新缓存和新成片名重建，请重新审片：'+image['name'],flush=True)
    for image in project.d['images']:
        if image.get('pixel_model')!=2:
            image['pixel_model']=2;changed=True
    if changed: project.save()
