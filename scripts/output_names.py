"""预览与交付共用一套命名规则。在同一目录内排他重命名，不复制或重算像素。"""
import ctypes
import errno
import os
from pathlib import Path
import re
import sys
import unicodedata
import uuid

import review_station as station

FIELDS = ('format', 'level', 'bits', 'size', 'reviewer')
REVIEWERS = dict(claude='Claude', codex='Codex', gemini='Gemini', deepseek='DeepSeek',
                 qwen='Qoder', grok='Grok', minimax='MiniMax', kimi='Kimi', zhipu='ZCode', other='其他')


def safe(text):
    return re.sub(r'[^\w.-]+', '_', unicodedata.normalize('NFC',str(text))).strip('._') or '图片'


def filename(image, row, level, reviewer, fields, number=1):
    meta = row.get('scan') or {}
    import scan_plan
    guess=row.get('format_override') or scan_plan.current_format(meta)
    fmt=guess.get('name') or ('约'+'或'.join(guess['candidates']) if guess.get('candidates') and '裁切' not in guess.get('label','') else '')
    tags = dict(format=fmt.replace('×','x'), level=f'{level}档' if level else None,
                bits=str(image.get('output_bits',16))+'bit', size=f"{meta['width']}x{meta['height']}" if meta.get('width') else None,
                reviewer='复核'+REVIEWERS[reviewer] if reviewer in REVIEWERS else None)
    tokens = [safe(tags[k]) for k in FIELDS if k in fields and tags[k]]
    suffix = '_' + '_'.join(tokens+['除尘精修']) + (f'_{number}' if number>1 else '') + image.get('output_ext','.tiff')
    available = 200-len(suffix.encode('utf-8'))
    stem = safe(image['name']).encode('utf-8')[:available].decode('utf-8','ignore').rstrip(' .')
    return (stem or '图') + suffix


def current(image):
    name=image.get('output_file') or image['name']+'_除尘精修.tiff'
    if name in ('.','..') or Path(name).name!=name or '/' in name or '\\' in name:
        raise ValueError('项目里记录的成片名无效')
    return name


def same_name(directory, a, b):
    if a == b:
        return True
    try:
        return os.path.samefile(directory/a, directory/b)
    except OSError:
        return False


def choose(directory, image, row, level, reviewer, fields, reserved, own=True):
    for i in range(1, 1000000):
        name = filename(image, row, level, reviewer, fields, i)
        if name.casefold() in reserved:
            continue
        own_name = unicodedata.normalize('NFC',current(image)).casefold() == name.casefold()
        if not os.path.lexists(directory/name) or (own and own_name and not (directory/name).is_symlink() and same_name(directory,name,current(image))):
            return name
    raise OSError('成片目录内的同名文件过多')


def previews(root, images, rows, state):
    directory = Path(root)/'成片'
    result, used = {}, set()
    level = state.get('level') or {}
    level = level.get('n') if isinstance(level,dict) else level
    for im in images:
        n = im['name']
        item_level = (state.get('images',{}).get(n) or {}).get('level') or im.get('level') or level
        name = choose(directory, im, rows.get(n,{}), item_level, state.get('reviewer'),
                      state.get('filename_fields',[]), used, own=bool(im.get('built_with')))
        result[n] = name
        used.add(name.casefold())
    return result


def reservation(token):
    return ('DUST-NAME-RESERVATION '+token).encode('ascii')


def our_reservation(path, token):
    if not token or path.is_symlink(): return False
    try:
        with path.open('rb') as f:
            return f.read(96)==reservation(token)
    except OSError:
        return False


def move_exclusive(src, dst, token):
    if os.name == 'nt':
        os.rename(src, dst)
        return
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == 'darwin':
        rc = libc.renamex_np(os.fsencode(src),os.fsencode(dst),4)  # RENAME_EXCL
    elif hasattr(libc,'renameat2'):
        rc = libc.renameat2(-100,os.fsencode(src),-100,os.fsencode(dst),1)  # RENAME_NOREPLACE
    else:
        rc = -1
        ctypes.set_errno(errno.ENOSYS)
    if rc == 0:
        return
    err = ctypes.get_errno()
    if err not in (errno.ENOSYS,errno.ENOTSUP,errno.EINVAL):
        raise OSError(err,os.strerror(err),str(dst))
    try:
        os.link(src,dst)
    except OSError as exc:
        if exc.errno not in (errno.ENOTSUP,errno.EPERM,errno.ENOSYS):
            raise
        # exFAT 无排他改名和硬链接。先以 O_EXCL 取得目标名字；重名交回调用方递增。
        # 项目锁覆盖整个事务。只替换仍属于本事务的占位文件，期间不读写成片像素。
        with dst.open('xb') as handle:
            handle.write(reservation(token))
            handle.flush()
            os.fsync(handle.fileno())
            if not os.path.samestat(os.fstat(handle.fileno()),dst.lstat()) or not our_reservation(dst,token):
                raise FileExistsError(errno.EEXIST,'目标已改变',str(dst))
            os.replace(src,dst)
    else:
        src.unlink()


def signature(path):
    stat = path.stat()
    return [stat.st_size, stat.st_mtime_ns]


def recover(directory, im):
    move = im.get('output_move')
    if not move:
        return
    src, dst = directory/current(im), directory/move['to']
    if src.exists() and our_reservation(dst,move.get('token')):
        dst.unlink()
    if dst.is_file() and not src.exists() and signature(dst)==move['signature']:
        im['output_file'] = dst.name
    elif src.exists() and dst.exists() and same_name(directory,src.name,dst.name):
        src.unlink()
        im['output_file'] = dst.name
    elif not src.is_file():
        raise OSError('成片改名中断，请核对 '+str(src)+' 与 '+str(dst))
    im.pop('output_move')


def commit(project, accepted):
    directory = Path(project.root)/'成片'
    with station.locked(project.station()):
        project.d = station.jload(project.f,project.d)
        if hasattr(project,'rebase'): project.rebase()
        batch, state = station.load(project.station())
        rows = station.jload(Path(project.station())/'feedback'/'planning.json',{})
        import project_files
        originals=project_files.original_paths(project)
        for im in project.d['images']:
            project_files.protect(directory/current(im),originals)
            move=im.get('output_move')
            if move:
                if Path(move['to']).name!=move['to']: raise ValueError('改名记录中的目标无效')
                project_files.protect(directory/move['to'],originals)
            recover(directory,im)
        project.save()
        for im in project.d['images']:
            if im['name'] not in accepted:
                continue
            src = directory/current(im)
            if src.is_symlink() or any(os.path.realpath(i['orig'])==os.path.realpath(src) for i in project.d['images']):
                raise ValueError('成片路径指向原图或链接，请核对项目目录')
            while True:
                name = choose(directory, im, rows.get(im['name'],{}), project.level(im), state.get('reviewer'),
                              state.get('filename_fields',[]), set())
                if same_name(directory,name,src.name):
                    break
                im['output_move'] = dict(to=name,signature=signature(src),token=uuid.uuid4().hex)
                project.save()
                try:
                    move_exclusive(src,directory/name,im['output_move']['token'])
                except FileExistsError:
                    im.pop('output_move')
                    continue
                im['output_file'] = name
                im.pop('output_move')
                project.save()
                break
            for entry in batch['images']:
                if entry['name']==im['name']:
                    entry['after'] = str(directory/current(im))
        station.jsave(station.paths(project.station())[0],batch)

