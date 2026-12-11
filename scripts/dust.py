#!/usr/bin/env python3
"""dust.py - one entry point for the whole film-scan dust removal job. Runs on any Python 3.8+ (no packages needed
for this file itself; it creates and uses its own environment for the image work).

  dust.py new  <folder or image files...> [--level 1-4] [--project DIR] [--venv DIR]   register scans, make a project
  dust.py sample PROJECT [--file 分级.json | --auto]   选档前，生成本批检查图或提交执行者的判断
  dust.py run  PROJECT            clean every image as far as it can go without a decision; safe to re-run
  dust.py verdicts PROJECT A.json [B.json] [--single]   (level 2+) hand in the reviewers' verdicts on the candidate sheets
  dust.py skip-candidates PROJECT [NAME]                (level 2+) finish without repairing textured-area candidates
  dust.py review PROJECT          build the user's review station for all finished images and start it
  dust.py wait PROJECT [--timeout S]   block until the user presses "submit" in the review station
  dust.py rework PROJECT          apply the user's marks automatically, rebuild those images, refresh the station
  dust.py mark PROJECT IMAGE X Y W H CATEGORY [--note TEXT]   your own box (e.g. for a mark the user filed as "other"):
                                       applied like a user mark, kept in the masks, so later rounds never wash it out
  dust.py set-level PROJECT N [NAME]   change the strength level (whole batch, or one image); between 1 and 2+ the pixels change,
                                       so the finished images count as not done until the next run. After deliver --clean, set-level,
                                       new --level and skip-candidates are refused for finished images (nothing is saved): start a
                                       new project from the originals
  dust.py deliver PROJECT [--partial] [--clean]   hand-over note, only once the user has SUBMITTED a pass for every image
                                       (--partial: hand over what is accepted, list the rest; --clean: delete the big work files)
  dust.py status PROJECT          where every image stands, and what to do next
  dust.py panel PROJECT [--off | --on]    复用右侧复查窗口，或切换本项目自动弹窗

  Reviewer (optional, chosen by the user on the page; it only finds problems, it never changes pixels):
  dust.py audit PROJECT [--timeout S] [--claim [--mode ask|auto] [--auto-low]]   wait for something to check (also for the
                                       project itself), build the check sheets, print the task (--claim: the prompt from the
                                       offline page names you as the reviewer; recorded if the project has none yet)
  dust.py handoff PROJECT [--file F] [--relaunch]   转交给页面选择的复核者
  dust.py suggest PROJECT --file F.json  hand in findings / re-check verdicts / close the round ("done": true)
  dust.py suggest PROJECT IMAGE X Y W H CATEGORY [--confidence high|medium|low] [--note TEXT]   one finding
  dust.py suggest PROJECT --recheck ID fixed|not_fixed|worse [--note TEXT]   verdict on a reworked suggestion
  dust.py suggest PROJECT --done [--summary TEXT]                            close the round

Every command ends with a NEXT: line saying what to do now. Originals are never written to.
If the user handed the job to another agent on the page, run/rework/mark/deliver refuse; add --take-over only when the
user tells YOU to carry on. The reviewer's commands refuse for any other agent than the reviewer the user chose."""
import sys, os, json, subprocess, shutil, time, glob, re, shlex, uuid
from pathlib import Path
HERE = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode=True
sys.path.insert(0,HERE)
import tempfile, contextlib, signal
import film_formats
import scan_plan, station_panel, station_progress as monitor, output_names, project_files
CURRENT_STATION = None
PKGS = ['numpy', 'scipy', 'opencv-python-headless', 'tifffile', 'pillow', 'scikit-image', 'imagecodecs']
LEVELS = {1: '保守', 2: '标准', 3: '彻底', 4: '极致'}
def say(*a): print(*a, flush=True)
NEST = [0]
NEST_OWNER = None
def nxt(s):
    if not NEST[0]: say('\nNEXT:', s)
OWNER = [None]     # (station, executor, generation) this process took the job with (set by guard)
def lost_job():
    """执行权在本命令运行期间被页面切走了：之后的失败是交接，不是处理失败。"""
    if not OWNER[0] or OWNER[0][0]!=CURRENT_STATION: return False
    st, ex, generation = OWNER[0]
    state = jload(os.path.join(st, 'feedback', 'state.json'), {}) or {}
    return (state.get('executor') or None) != (ex or None) or state.get('executor_generation') != generation
def die(s):
    if CURRENT_STATION and os.environ.get('DUST_ROLE')!='reviewer' and lost_job():
        # 不写 error：页面保留“执行者已切换”的提示；退出码 3 与其他交接路径一致。
        say('HANDED OVER：执行权已切换，旧任务已停止（本次中断时的提示：'+str(s)+'）。')
        nxt('请由当前执行者查看 status 并继续。')
        sys.exit(3)
    if CURRENT_STATION:
        monitor.failure(CURRENT_STATION,s,reviewer=os.environ.get('DUST_ROLE')=='reviewer')
    say('ERROR:', s)
    sys.exit(1)
def jload(p, d=None):
    try:
        with open(p,encoding='utf8') as stream: return json.load(stream)
    except (OSError,ValueError): return d
def jsave(p, o):
    RS().jsave(p,o)
def shell_arg(value):
    text=os.fspath(value)
    if any(c in text for c in ('"', "'", '$', chr(92), chr(96), '!', chr(10), chr(13))): return shlex.quote(text)
    return '"'+text+'"'

def opt(a, k, d=None):
    if k in a: i = a.index(k); v = a[i + 1]; del a[i:i + 2]; return v
    return d
def flag(a, k):
    if k in a: a.remove(k); return True
    return False

def merge_project(base, mine, disk):
    """三方合并：只写回本进程改过的字段；其他进程（如页面①）在此期间写入的字段保留。原地更新 mine。"""
    if not isinstance(disk, dict) or base is None: return mine
    def fold(b, m, d):
        for key in set(b) | set(d):
            if key == 'images': continue
            mine_has, base_has = key in m, key in b
            if mine_has == base_has and (not mine_has or m[key] == b[key]):
                # 本进程没改这一项：只有别人确实改过（盘上与读入时不同）才采用盘上的值，免得替换掉仍被引用的对象
                if key in d and (not base_has or d[key] != b[key]): m[key] = d[key]
                elif key not in d and mine_has: del m[key]
    fold(base, mine, disk)
    old = {im.get('code'): im for im in base.get('images', [])}
    ondisk = {im.get('code'): im for im in disk.get('images', [])}
    have = set()
    for im in mine.get('images', []):
        have.add(im.get('code'))
        if im.get('code') in old and im.get('code') in ondisk: fold(old[im['code']], im, ondisk[im['code']])
    for im in disk.get('images', []):
        if im.get('code') not in have and im.get('code') not in old: mine.setdefault('images', []).append(im)
    return mine
def save_project(path, base, d):
    """所有命令行写 project.json 都在与 /api/input 相同的 .project.lock 内重读、合并后写入。"""
    rs = RS()
    with rs.locked(os.path.join(os.path.dirname(path), '复查站'), '.project.lock'):
        merge_project(base, d, jload(path))
        jsave(path, d)
    return json.loads(json.dumps(d))     # 与盘上同样经过 JSON 的副本，作为下次合并的基准

LOCAL_CONFIG = Path(HERE).parent / 'local.json'     # 本机配置（可选）：{"venv": "已装好依赖的离线环境"}
def venv_python(v):
    return os.path.join(v, 'Scripts', 'python.exe') if os.name == 'nt' else os.path.join(v, 'bin', 'python')
def has_packages(python):
    return bool(python) and os.path.exists(python) and subprocess.run(
        [python, '-IB', '-c', 'import numpy, scipy, cv2, tifffile, skimage, imagecodecs'], capture_output=True).returncode == 0
def own_venv(root, v):
    """技能自己建、可以安装依赖的环境只有一个：项目里的 venv/。"""
    return os.path.realpath(os.path.abspath(v)) == os.path.join(os.path.realpath(root), 'venv')
def local_venv():
    config = jload(LOCAL_CONFIG, {}) or {}
    v = config.get('venv') if isinstance(config, dict) else None
    return os.path.abspath(v) if isinstance(v, str) else None
def default_venv(proj):
    """没有 --venv 时的选择顺序：DUST_VENV → 技能目录 local.json 的 venv → 当前已激活、依赖齐全的环境（只复用）→ 项目里的 venv/（技能自己建）。"""
    if os.environ.get('DUST_VENV'): return os.path.abspath(os.environ['DUST_VENV'])
    config = jload(LOCAL_CONFIG, {}) or {}
    if isinstance(config, dict) and isinstance(config.get('venv'), str) and os.path.isfile(venv_python(config['venv'])):
        if has_packages(venv_python(config['venv'])): return os.path.abspath(config['venv'])
        say(f'技能目录 local.json 指定的环境 {config["venv"]} 缺少依赖，这次不用它（请修好它，或删掉 {LOCAL_CONFIG}）。')
    if sys.prefix != sys.base_prefix and has_packages(sys.executable): return sys.prefix
    return os.path.join(proj, 'venv')

class P:
    def __init__(s, root):
        # 项目根先解析成真实路径：根以上的链接（/tmp、$TMPDIR、用户的替身目录）放行；根以下的链接仍由 protect 拒绝。
        s.root = os.path.realpath(os.path.abspath(root)); s.f = os.path.join(s.root, 'project.json'); s.d = jload(s.f)
        if not s.d: die(f'no project at {s.root} (run: dust.py new <scans>)')
        s.rebase()
    def rebase(s):
        s.base = json.loads(json.dumps(s.d))
    def save(s): s.base = save_project(s.f, getattr(s, 'base', None), s.d)
    def wk(s, im): return os.path.join(s.root, 'work', im.get('work_directory') or im['code'])
    def out(s, im):
        directory = Path(s.root)/'成片'
        move = im.get('output_move')
        src = directory/output_names.current(im)
        if move and not src.exists():
            dest = directory/move['to']
            if dest.is_file() and output_names.signature(dest)==move['signature']: return str(dest)
        return str(src)
    def sheets(s, im): return os.path.join(s.root, 'sheets', im['code'])
    def station(s): return os.path.join(s.root, '复查站')
    def level(s, im): return im.get('level') or s.d['level']
    def find(s, name):
        for k in ('name', 'code'):      # a file called "B.tif" must not be mistaken for the image with code B
            for im in s.d['images']:
                if im[k] == name: return im
        die('no image named ' + name)
    def py(s, offline=False):
        v = s.d['venv']; p = venv_python(v)
        if has_packages(p): return p
        if offline or any(im.get('input_format','').lower() in film_formats.RAW for im in s.d.get('images',[])):
            die('RAW 处理需要本机已有的图像环境，请用 --venv 指向已有环境，或先导出 TIFF。')
        if not own_venv(s.root, v):
            # 不是技能自己在项目里建的环境（--venv、DUST_VENV、local.json 指定的，或调用者自己的环境）：绝不安装、绝不重建。
            me = f'python3 {shell_arg(os.path.join(HERE, "dust.py"))} new <原图> --project {shell_arg(s.root)}'
            die(f'图像环境 {v} 缺少依赖（{", ".join(PKGS)}）。技能不会往不是它自己建的环境里安装东西：'
                f'请在这个环境里自行安装；或改用一个已装好这些包的环境：{me} --venv <环境目录>；'
                f'要让技能在项目里自建（需要联网安装）：{me} --venv {shell_arg(os.path.join(s.root, "venv"))}。'
                + (f'这个环境来自 {LOCAL_CONFIG}，修好它或删掉这个文件后，不指定环境时就不会再选它。' if v == local_venv() else ''))
        say(f'setting up the Python environment in {v} (once, about a minute) ...'); env = dict(os.environ, UV_LINK_MODE='copy')
        if shutil.which('uv'):
            ok = subprocess.run(['uv', 'venv', '--python', '3.12', v], env=env).returncode == 0 and subprocess.run(['uv', 'pip', 'install', '--python', p] + PKGS, env=env).returncode == 0
        else:
            ok = subprocess.run([sys.executable, '-m', 'venv', v]).returncode == 0 and subprocess.run([p, '-m', 'pip', 'install', '-q'] + PKGS).returncode == 0
        if not ok: die('could not create the environment. Install uv (https://docs.astral.sh/uv/) or Python 3.11+, or pass an existing one: dust.py new ... --venv DIR')
        return p
    def stream(s, cmd, env, picture):
        lines = []
        with subprocess.Popen(cmd,env=dict(env,DUST_REPORT_STEPS='1'),start_new_session=os.name!='nt',stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT,text=True,encoding='utf8',errors='replace') as proc:
            for line in proc.stdout:
                if hasattr(s,'owner') and not still_mine(s):
                    if proc.poll() is None:
                        if os.name=='nt': proc.terminate()
                        else:
                            try: os.killpg(proc.pid,signal.SIGTERM)
                            except ProcessLookupError: pass
                    proc.wait()
                    sys.exit(3)
                if line.startswith(monitor.PREFIX):
                    if picture is not None: picture.tick(*json.loads(line[len(monitor.PREFIX):]))
                else:
                    lines.append(line)
            code = proc.wait()
        if code:
            say(''.join(lines)[-3000:])
            die(f'{os.path.basename(cmd[2])} 处理失败（退出码 {code}）')
        return ''.join(lines)
    def sh(s, im, script, *args, log=None, picture=None):
        env = dict(os.environ, DUST_WORKERS=str(workers_now(s)), NF_ORIG=film_formats.source(im), **film_formats.environment(im), NF_CACHE=os.path.join(s.wk(im), 'orig_cache.npy'), DUST_GRAIN_KEY=s.d.get('grain_key', ''), DUST_STABLE_SOURCES='1' if im.get('stable_sources') else ''); cmd = [s.py(), '-IB', os.path.join(HERE, script)] + [str(a) for a in args]
        if picture is not None or hasattr(s,'owner'):
            output = s.stream(cmd,env,picture)
            if log: Path(s.wk(im),log).write_text(output,encoding='utf8')
            return output
        r = subprocess.run(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace')
        if log: open(os.path.join(s.wk(im), log), 'w', encoding='utf-8').write(r.stdout)
        if r.returncode: say(r.stdout[-3000:]); die(f'{script} failed for {im["name"]}')
        return r.stdout

def workers_now(p):
    """实际使用的工作进程数：设了 DUST_WORKERS 就以它为准（内存紧张时可随时调低），否则用项目记录；RAW 项目最多 2 个。"""
    n = p.d.get('workers') or scan_plan.workers()[1]
    if (os.environ.get('DUST_WORKERS') or '').strip(): n = scan_plan.workers()[1]
    if any((im.get('input_format') or '').lower() in film_formats.RAW for im in p.d.get('images', [])): n = min(2, n)
    return n
def sync_workers(p):
    """执行者的处理命令开始时：把实际进程数写回项目记录（页面和命令行的估算随之一致），并在输出里写明。"""
    n, old = workers_now(p), p.d.get('workers')
    if n != old:
        p.d['workers'] = n; p.save()
        say(f'工作进程数：按环境变量 DUST_WORKERS 改为 {n}（项目原来记的是 {old}），已更新项目记录，耗时估算随之更新。')
    say(f'本次使用 {n} 个工作进程（DUST_WORKERS 可随时调整，下一条处理命令生效）。')

def phase(p, key, stage, detail, **kwargs):
    global CURRENT_STATION
    CURRENT_STATION = p.station()
    monitor.phase(p.station(),key,stage,detail,executor=detect_agent() if os.environ.get('DUST_ROLE')!='reviewer' else executor(p),**kwargs)


def timing(p, kind, seconds, images, cold=False, level=None):
    rows = jload(Path(p.station())/'feedback'/'planning.json',{})
    pixels = sum((rows.get(i['name'],{}).get('scan',{}).get('width',0) *
                  rows.get(i['name'],{}).get('scan',{}).get('height',0)) for i in images)
    def append(data,now):
        data.setdefault('timings',[]).append(dict(kind=kind,seconds=round(seconds,3),pixels=pixels,
            workers=p.d.get('workers',6),cold=cold,level=level,at=now,images=[i['name'] for i in images]))
    monitor.update(p.station(),append)


def cmd_new(a):
    ex=opt(a,'--executor');rv=opt(a,'--reviewer');mode=opt(a,'--mode','ask');low=flag(a,'--auto-low')
    if (ex and ex not in AG_NAME) or (rv and rv not in AG_NAME) or mode not in ('ask','auto'): die('离线执行者、复核者或复核模式无效。')
    level = opt(a, '--level'); proj = opt(a, '--project'); venv = opt(a, '--venv'); level = int(level) if level else None
    if level is not None and level not in LEVELS: die('level must be 1, 2, 3 or 4')
    polarity=opt(a,'--polarity')
    if polarity not in (None,'negative','positive'): die('极性请选择 negative 或 positive。')
    files = []; skipped = []
    def rank(f):
        ext=f.suffix.lower()[1:]
        return (0 if ext in film_formats.RAW else 1 if ext in film_formats.TIFF else 2 if ext=='png' else 3, f.name)
    for s in a:
        if os.path.isdir(s):
            # 同一文件夹里同名不同扩展名（扫描件+JPG 预览、RAW+JPEG）只收优先级最高的一份：RAW > TIFF > PNG > 其他。
            found = [f for f in Path(s).iterdir() if f.is_file() and f.suffix.lower()[1:] in film_formats.SUPPORTED
                     and '_除尘' not in f.name and not f.name.startswith('.')]
            groups = {}
            for f in found: groups.setdefault(f.stem.casefold(), []).append(f)
            for group in groups.values():
                group.sort(key=rank)
                skipped += [(f, group[0]) for f in group[1:]]
            files += sorted(str(group[0]) for group in groups.values())
        elif os.path.isfile(s) and Path(s).suffix.lower()[1:] in film_formats.SUPPORTED: files.append(s)
        else: die('找不到文件或当前解码器不支持该扩展名：' + s)
    files = [os.path.abspath(f) for f in dict.fromkeys(files) if '_除尘' not in os.path.basename(f) and not os.path.basename(f).startswith('.')]
    if not files: die('没有找到支持的图像文件。')
    for extra, kept in skipped:
        say(f'跳过 {extra}：与 {kept.name} 同名，按 RAW > TIFF > PNG > 其他 只收优先级最高的一份（需要它时请单独点名这个文件）。')
    proj = os.path.realpath(os.path.abspath(proj or os.path.join(os.path.dirname(files[0]), '除尘项目')))
    selected_env=venv or default_venv(proj)
    rs = RS()
    existing = jload(os.path.join(proj, 'project.json'), {}) or {}
    possible = list(existing.get('images', []))
    for f in files:
        if f not in {im['orig'] for im in possible}:
            n=len(possible)
            possible.append(dict(orig=f,code=chr(65+n) if n<26 else 'Z%d'%(n-25)))
    project_files.validate_layout(proj,possible)
    if polarity:
        # 已开工的图不能再改正负片：先整体检查再动手，点名是哪几张，免得整条命令中途报错、待确认的图也没确认上。
        locked = [im for im in existing.get('images', []) if im['orig'] in files and im.get('input_format')
                  and im.get('polarity') != polarity and film_formats.locked_input(im)]
        if locked:
            pending = [im['orig'] for im in existing.get('images', []) if film_formats.pending_polarity(im)]
            say('ERROR: 这些图已经开始修补，不能再改成'+('负片' if polarity=='negative' else '正片')+'（更改极性请用原图另建项目）：'
                + '、'.join(f'{im["name"]}（现按{"负片" if im.get("polarity")=="negative" else "正片"}处理）' for im in locked))
            me = f'python3 {shell_arg(os.path.join(HERE, "dust.py"))}'
            nxt((f'只为待确认的图重新运行：{me} new ' + ' '.join(shell_arg(f) for f in pending) + f' --project {shell_arg(proj)} --polarity {polarity}；'
                 if pending else '') + '或请用户在页面①逐张确认。')
            sys.exit(1)
    with rs.locked(os.path.join(proj,'复查站'),'.build.lock'), rs.locked(str(Path(proj)/'work'/'示意')), rs.locked(os.path.join(proj,'复查站')), contextlib.ExitStack() as resources:
        if existing.get('images'):
            q = P(proj); guard(q)
            if level is not None:
                # 对已有项目换档：同 set-level，在动手之前拒绝（交付时清理过的项目里已出片的图；或要整张重建而重建不了的图）。
                would = dict(q.d, level=level); ims = q.d['images']
                refuse_relevel(q, [im for im in ims if level_shape(would, im) != level_shape(q.d, im)],
                               stale_builds(ims, {im['code']: cands_at(q.d, im) for im in ims}, lambda im: cands_at(would, im)), f'换到 {level} 档', level,
                               '；这次要新加进本项目的图，先不带 --level 运行 new 加进来、照常出片；要给它们换档，请用户在复查页这张图的卡片上选档后提交'
                               if any(f not in {im['orig'] for im in ims} for f in files) else '')
        d = jload(os.path.join(proj, 'project.json')) or {'version': 1, 'level': None, 'venv': os.path.abspath(selected_env), 'images': [], 'created': time.strftime('%Y-%m-%d %H:%M'), 'grain_key': 'pos'}
        base = json.loads(json.dumps(d)) if d.get('images') else None
        d.setdefault('workers',scan_plan.workers()[1])
        if (ex or rv) and not existing:
            path=rs.paths(os.path.join(proj,'复查站'))[1]
            _,selected=rs.load(os.path.join(proj,'复查站'))
            if ex: rs.select_executor(selected,ex)
            if rv:
                rs.select_reviewer(selected,rv); selected.update(review_mode=mode,auto_low=low)
            rs.jsave(path,selected)
        if venv: d['venv'] = os.path.abspath(venv)
        level_before = {im['code']: cands_at(d, im) for im in d['images']}
        if level is not None: d['level']=level
        d['sample_requested'] = True
        have = {i['orig'] for i in d['images']}; names = {i['name'].casefold() for i in d['images']}
        probe = P.__new__(P)
        probe.d = d; probe.root = proj
        offline_import=any(Path(f).suffix.lower()[1:] in film_formats.RAW for f in files)
        import_python = None
        decode_tools = None
        for f in files:
            if f in have:
                registered=next(i for i in d['images'] if i['orig']==f)
                film_formats.check_source(registered)
                if polarity and registered.get('input_format'): film_formats.confirm(registered,polarity,proj)
                continue
            n = len(d['images']); code = chr(65 + n) if n < 26 else 'Z%d' % (n - 25); name = re.sub(r'[^\w.\-]+', '_', os.path.splitext(os.path.basename(f))[0]).strip('._') or code
            while name.casefold() in names: name += '_' + code
            names.add(name.casefold())
            im = {'code':code,'name':name,'orig':f,'pixel_model':2,'stable_sources':True}
            if import_python is None: import_python=probe.py(offline=True) if offline_import else probe.py()
            work=Path(proj)/'work'/code
            work.mkdir(parents=True,exist_ok=True)
            with tempfile.TemporaryDirectory(dir=work) as tmp:
                request=[import_python,'-IB',str(Path(HERE)/'film_formats.py'),f,tmp]
                if Path(f).suffix.lower()[1:] in film_formats.RAW:
                    if decode_tools is None: decode_tools=resources.enter_context(tempfile.TemporaryDirectory(dir=work.parent))
                    request.append(decode_tools)
                result=subprocess.run(request,capture_output=True,text=True)
                if result.returncode: die(f+'：'+result.stderr.strip().splitlines()[-1])
                fmt=json.loads(result.stdout)
                for key in ('working','decoded'):
                    if key in fmt:
                        path=Path(fmt[key]); dest=work/(uuid.uuid4().hex+'_'+path.name)
                        os.replace(path,dest); fmt[key]=str(dest)
                im.update(fmt)
            if polarity: im.update(polarity=polarity,confirmed=True)
            if im['pages']>1: say(f'{name}：共 {im["pages"]} 页，仅处理第一页。')
            im['output_file'] = output_names.choose(Path(proj)/'成片', im, {}, None, None, [],
                {output_names.current(i).casefold() for i in d['images']}, own=False)
            d['images'].append(im)
            # 大批 RAW 导入可能耗时很长。每张工作副本及其来源清单一起登记，断线可续。
            for key in ('working','decoded'):
                if key in im: d.setdefault('generated_files',{})[str(Path(im[key]).relative_to(proj))]=project_files.identity(Path(im[key]))
            base=save_project(os.path.join(proj,'project.json'),base,d)
        if len(have) != len(d['images']):
            prior=Path(proj)/'示意'/'sample.json'
            if prior.exists():
                if (jload(prior,{}) or {}).get('mode')=='reviewed':
                    prior.rename(prior.with_name('人工分级_'+str(time.time_ns())+'.json'))
                else: prior.unlink()
        if any(im.get('input_format','').lower() in film_formats.RAW for im in d['images']):
            d['workers']=min(2,d['workers'])
        d['level'] = level if level is not None else d.get('level')
        # 对已有项目改档：与 set-level 同一条作废规则（跨过 1 档 / 2 档这条线，旧成片的完成标记作废）
        drop_stale_builds(d['images'], level_before, lambda im: cands_at(d, im))
        save_project(os.path.join(proj, 'project.json'), base, d)
    free = shutil.disk_usage(proj).free / 1e9; need = 3.5 * len(d['images']); me = f'python3 {shell_arg(os.path.join(HERE, "dust.py"))}'
    say(f'PROJECT {proj}\n{len(d["images"])} image(s)' + (f', strength level {d["level"]} {LEVELS[d["level"]]}:' if d['level'] else ', strength level not chosen yet:')); [say(f'  {i["code"]}  {i["name"]}') for i in d['images']]
    say(f'disk: about {need:.0f} GB needed while working, {free:.0f} GB free' + ('  ** NOT ENOUGH: free space or move the project (--project) **' if free < need else ''))
    p = P(proj); st = p.station(); os.makedirs(os.path.join(st, 'pre'), exist_ok=True); b = jload(os.path.join(st, 'batch.json'), {'images': []}); known = {i['name'] for i in b['images']}
    fresh_import = not known or any(im['name'] not in known for im in p.d['images'])
    if fresh_import: phase(p,'import','importing','正在导入扫描件',active=True)
    plan_path = Path(st)/'feedback'/'planning.json'
    plan_rows = jload(plan_path,{})
    rs.copy_pages(st)
    url = ensure_server(p,soft=bool(level),samples=True)
    panel_note = station_panel.show(st,url)
    say(panel_note)
    for im in p.d['images']:
        if im['name'] in known and im['name'] in plan_rows: continue
        say(f'[{im["code"]}] preview of {im["name"]} ...'); os.makedirs(p.wk(im), exist_ok=True); H = W = 0
        try:
            o = p.sh(im, 'overview.py', film_formats.source(im), os.path.join(st, 'pre', im['name']+'.jpg'),16)
            scan = json.loads(next(line[10:] for line in o.splitlines() if line.startswith('SCAN_INFO ')))
            film_formats.scan_labels(scan,im)
            H,W = scan['height'],scan['width']
            plan_rows[im['name']] = dict(scan=scan)
            rs.jsave(plan_path,plan_rows)
        except SystemExit: pass
        if im['name'] in known: continue
        b['images'].append({'name': im['name'], 'width': W, 'height': H, 'pending': True, 'thumb': 'pre/' + im['name'] + '.jpg'})
    jsave(os.path.join(st, 'batch.json'), b)
    if level:
        with rs.locked(st):
            _, state = rs.load(st)
            state['level'] = {'n': level, 'name': LEVELS[level]}
            rs.jsave(rs.paths(st)[1], state)
    rs.copy_pages(st)
    if fresh_import: phase(p,'sample','sampling','导入完成，等待取样')
    if url: say(f'\nSTART PAGE: {url} （本机复查站）')
    unknown=[i for i in p.d['images'] if film_formats.pending_polarity(i)]
    if unknown:
        for i in unknown: say(polarity_note(i))
        return nxt(f'{panel_note}\n请让用户在①确认正负片（可逐张选，也可点“全部是负片/全部是正片”）：'+ '、'.join(i['name'] for i in unknown)+
                   f'。用户已明确说过这些图的极性时，也可只列出这几张重新运行 new 加 --polarity negative 或 --polarity positive（已开工的图不能改）：{me} new {" ".join(shell_arg(i["orig"]) for i in unknown)} --project {shell_arg(proj)} --polarity negative（或 positive）。确认后运行 {me} sample {shell_arg(proj)}')
    nxt(f'{panel_note}\n先生成本项目的强度示意，登记后再向用户展示选档结果：\n  {me} sample {shell_arg(proj)}')


def any_built(p):
    """出过成片（改档作废了完成标记的也算）：选档前的取样提示不再适用。"""
    return any(im.get('built_with') or im.get('built') for im in p.d['images'])
def sample_note(p, level):
    """已发布的示意过期（换过扫描件）或缺计时（旧取样）时，下一步是重跑 sample。"""
    import sample_project
    h = sample_project.health(p.root, p.d['images'])
    cmd = f'python3 {shell_arg(os.path.join(HERE, "dust.py"))} sample {shell_arg(p.root)}'
    if h['stale']:
        return f'示意已过期：{"、".join(h["stale"])} 的扫描件在取样后换过，页面①上的分级和计数对不上现在的图。先重新取样再选档：{cmd}'
    if h['untimed'] and not level:
        return f'这份取样是旧版本生成的，缺本机计时（{"、".join(h["untimed"])}），所以四档都“无法估算”。补测一次（会保留同一批的人工分级）后页面才有耗时估算：{cmd}'
    return ''

def describe_estimates(p):
    rows=jload(Path(p.station())/'feedback'/'planning.json',{})
    plan=scan_plan.estimates({im['name']:rows.get(im['name'],{}) for im in p.d['images']},
        (jload(monitor.path(p.station()),{}) or {}).get('timings',[]),reviewer(p),p.d.get('workers',6))
    for lv in range(1,5):
        row=plan['total'].get(str(lv))
        say(f'{lv} 档整批：'+(f"约 {row['low']}–{row['high']} 秒，Agent 预计看 {row['places']} 处（{row['reads']} 次）" if row else '无法估算'))
    say('你的审片时间另计。看图用时为计划区间，实际处理完成后会校准。')


def cmd_sample(a):
    take = flag(a, '--take-over')
    auto = flag(a, '--auto')
    replace = flag(a,'--replace-reviewed')
    if '--file' in a and a.index('--file') + 1 >= len(a): die('--file 后面要提供分级 JSON 路径。')
    file = opt(a, '--file')
    if len(a) != 1 or (auto and file is not None):
        die('用法：dust.py sample 项目 [--file 分级.json | --auto]')
    p = P(a[0])
    rs = RS()
    import sample_project as sample
    who = detect_agent()
    if not who: die('请先用 DUST_AGENT 标明执行者身份，再运行 sample。')
    if take: guard(p, True)

    def check_executor():
        state = sstate(p)
        ex = state.get('executor')
        if ex and ex != who:
            die(f'执行者已交给 {AG_NAME.get(ex, ex)}，请由该执行者接手示意图。')
        if state.get('reviewer') == who and ex != who:
            die('复核者不参与选档前的取样。')

    check_executor()
    require_polarity(p)
    report_sample = not any(im.get('built_with') for im in p.d['images'])
    sample.backfill(p)
    if report_sample: phase(p,'sample','sampling','正在生成本批取样',active=True)
    work = Path(p.root) / 'work' / '示意'
    output = Path(p.root) / '示意' / 'sample.json'
    cmd = f'python3 {shell_arg(os.path.join(HERE, "dust.py"))}'
    try:
        # 这个锁只串行化 sample，扫描期间复查站照常处理页面请求。
        with rs.locked(str(work)):
            p=P(p.root)
            require_polarity(p)
            images, sid = sample.prepare(p, file is None, check_executor)
            rows = [c for im in images for c in im['candidates']]
            ids = {c['id'] for c in rows}
            previous = jload(output, {}) or {}
            if previous.get('mode')=='reviewed' and previous.get('sample_id')==sid and (auto or file is None) and not replace:
                # 候选编号、坐标和原图指纹均相同；只更新测量字段，保留每一条人工判断。
                for old,new in zip(previous['images'],images):
                    for key in ('pixels','sample_seconds','scan'): old[key]=new[key]
                with rs.locked(p.station()):
                    check_executor()
                    rs.jsave(output,previous)
                    sample.planning(p,previous['images'])
                say('沿用本批逐项目视分级。')
            elif file is not None or auto:
                judgments = None if auto else sample.read_judgments(file, sid, ids)
                overrides = {} if auto else sample.corrections(file,images)
                prior = {i['code']:i.get('format_override') for i in previous.get('images',[])} if previous.get('sample_id')==sid else {}
                for im in images:
                    correction = overrides.get(im['code']) or prior.get(im['code'])
                    if correction: im['format_override'] = correction
                with rs.locked(p.station()):
                    check_executor()
                    if [im['orig'] for im in P(p.root).d['images']] != [im['orig'] for im in p.d['images']]:
                        die('扫描件清单已变更，请重新运行 sample。')
                    if previous.get('mode')=='reviewed':
                        if auto and not replace: die('已有人工分级，请核对新批次；如要改用自动结果请明确加 --replace-reviewed。')
                        backup=output.parent/('人工分级_'+str(time.time_ns())+'.json')
                        rs.jsave(backup,previous)
                    sample.publish(images, judgments, sid, output)
                    sample.planning(p,images)
                say('已发布：自动估计，未经 Agent 目视确认。' if auto else
                    f'已发布 {len(rows)} 处目视分级，其中 {sum(c["changed"] for c in rows)} 处改判。')
            elif previous.get('sample_id') != sid or previous.get('mode') == 'auto':
                with rs.locked(p.station()):
                    sample.planning(p,images)
                    if previous and previous.get('sample_id') != sid:
                        # 换了扫描件：旧示意（人工分级另存备查）不再作为当前示意，页面和 status 回到待分级。
                        if previous.get('mode') == 'reviewed':
                            output.rename(output.with_name('人工分级_'+str(time.time_ns())+'.json'))
                            say('扫描件与上次分级时不同，上次的人工分级已另存为 示意/人工分级_*.json，请按新的检查图重新分级。')
                        else: output.unlink(missing_ok=True)
                if previous and previous.get('sample_id') != sid and not p.d.get('sample_requested'):
                    p.d['sample_requested'] = True; p.save()
                if report_sample: phase(p,'sample','grading','取样完成，等执行者看图分级')
                template = work / '分级模板.json'
                entries = [dict(id=c['id'], category=c['category'], level=c['level'],
                                confidence=c['confidence'], reason='') for c in rows]
                jsave(str(template), dict(sample_id=sid, judgments=entries, formats={}))
                say('逐张看上述目录的 overview.jpg 和全部 候选_NN.jpg，按 criteria.md 对照 1:1 原图与增强图。')
                say('可选：在 formats 中按图片代号填写 name 与 reason，以片边或齿孔依据修正画幅。')
                say('可用类别与对应档位：', '、'.join(f'{k}（{v[1]}，{v[0]}）' for k, v in sample.CATEGORIES.items()))
                say('每行须有 id、category、level、confidence（high/medium/low）、reason（一句话目视依据）。')
                if previous.get('sample_id') != sid:
                    describe_estimates(p)
                    return nxt(f'执行者复制并填好 {template}，保留全部编号，然后运行：\n  {cmd} sample {shell_arg(p.root)} --file "填写后的分级.json"'
                               f'\n  看不了图时请如实说明，运行 {cmd} sample {shell_arg(p.root)} --auto')
                say(f'已有自动估计，未经 Agent 目视确认。如已逐张看图，可复制 {template} 填写，再用 --file 登记。')
            else:
                say('本批示意已就绪，已保存执行者提交的目视分级。')
    except (OSError, ValueError, subprocess.CalledProcessError) as e:
        die(f'示意图未完成：{e}')
    describe_estimates(p)
    if report_sample: phase(p,'sample','sample_ready','分级已登记，等待选档或开始处理')
    rs.copy_pages(p.station())
    url = ensure_server(p, soft=bool(p.d.get('level')), samples=True)
    # 口头指定档位时可直接 run；已在页面点开始则以页面实际选择为准。
    if p.d.get('level') and not sstate(p).get('started'):
        return nxt((f'示意页 {url}。' if url else '示意已保存到项目。') + f'已指定 {p.d["level"]} 档，可运行 {cmd} run {shell_arg(p.root)}。')
    nxt(f'把 {url} 展示给用户，在①看本批示意并选择强度、在②点执行者；然后运行 {cmd} wait {shell_arg(p.root)}。')

LONG = ('\n  (if your commands cannot run that long: give the user the address, end your turn, and when they say they are done run the same'
        ' command with --timeout 5)')
def polarity_note(im):
    if im.get('detected_polarity')=='negative':
        return f'  {im["name"]}：自动判断可能是负片（把握度{im.get("confidence","低")}，{im.get("reason","")}），待用户确认；确认前不按负片处理。'
    return f'  {im["name"]}：' + ('RAW 需要用户确认正负片。' if (im.get('input_format') or '').lower() in film_formats.RAW else '无法判断正负片，待用户确认。')
def legacy_polarity(p, images=None):
    """旧版自动判为负片、从未确认就已开工的图：不拦，但醒目说明（页面从 /api/state 的 inputs[].legacy_negative 读到同一状态）。"""
    names = [im['name'] for im in (p.d['images'] if images is None else images) if film_formats.legacy_negative(im)]
    for n in names: say(f'⚠ {n}：这张图按旧版自动判断的负片处理，从未经你确认；如果它其实是正片，请用原图另建项目。')
    return names
def polarity_next(p, missing, url=None):
    me = f'python3 {shell_arg(os.path.join(HERE, "dust.py"))}'
    return ('先请用户在页面①确认正负片（可逐张选，也可点“全部是负片/全部是正片”）：' + '、'.join(im['name'] for im in missing)
            + (f'。页面：{url}' if url else '') + f'。然后运行 {me} wait {shell_arg(p.root)}：它会打开复查站、给出网址并等用户确认，确认后再按它的 NEXT 继续。')
def require_polarity(p, images=None):
    """images：只检查这些图（返工时只看本次返工的图，与它无关的待确认图不挡、也不顺带处理）。"""
    images = p.d['images'] if images is None else images
    for im in images: film_formats.check_source(im)
    missing=[im for im in images if film_formats.pending_polarity(im)]
    if missing:
        for im in missing: say(polarity_note(im))
        say('ERROR: 请在页面①确认这是负片还是正片，再继续（没有用户确认不按负片处理）：'+'、'.join(im['name'] for im in missing))
        nxt(polarity_next(p, missing, station_url(p)))
        sys.exit(1)


REWORK_FILES = ('final.npy', 'mask_smooth.npy', 'gate_full.npy', 'mask_t2.npy')   # rework.py plan、finalize 读取的缓存
def missing_work_files(p, images, rework=True):
    """deliver --clean 删掉了返工（rework=True）或重建要用的工作文件：返回这些图的名字。
    解码件（RAW、JPG 等）删了补不回来；上一轮的用户蒙版删了，重建会悄悄丢掉用户之前的返工；
    返工还要 final.npy 等缓存和有损输出的编码前母版。TIFF 和其他格式同一条规则。"""
    gone = []
    for im in images:
        wk = p.wk(im)
        need = [n for n in im.get('cleaned_masks') or []]
        if rework and p.d.get('cleaned'):
            need += list(REWORK_FILES) + (['verdicts.json', 'review.pkl'] if im.get('built_with') == 'verdicts' else [])
        # 旧版本清理的项目没记下删过哪些用户蒙版：缓存已被清掉的已出片图，从头重建可能悄悄丢掉用户之前的返工，所以同样拒绝。
        unlogged = (p.d.get('cleaned') and not p.d.get('clean_logged') and (im.get('built') or im.get('built_with'))
                    and not os.path.exists(os.path.join(wk, 'final.npy')))
        if (unlogged or (film_formats.source(im) != im['orig'] and not os.path.exists(film_formats.source(im)))
                or (rework and im.get('encoding_master') and not os.path.exists(os.path.join(wk, im['encoding_master'])))
                or any(not os.path.exists(os.path.join(wk, n)) for n in need)):
            gone.append(im['name'])
    return gone
def cleaned_note(p, gone, rework=True):
    when = f'（{p.d["cleaned"]}）' if p.d.get('cleaned') else ''
    if not rework:      # run 要从头重新出片（成片不在了，或完成标记没了）
        return (f'项目已在交付时清理过中间文件{when}，{"、".join(gone)} 重新出片要用的工作文件（解码工作副本或之前的返工蒙版）已经删除'
                '（旧版本清理的项目没有记下删过哪些返工蒙版，同样不从头重建），不能在本项目里重新出片，也无法再返工。原图没有动；请用原图另建项目：'
                f'python3 {shell_arg(os.path.join(HERE, "dust.py"))} new <原图> --project <新的项目目录>')
    return (f'项目已在交付时清理过中间文件{when}，{"、".join(gone)} 返工要用的工作文件（解码工作副本、编码前母版、final.npy 等缓存或上一轮的返工蒙版）已经删除，'
            '无法再返工。成片和原图都还在；要再修，请用原图另建项目：'
            f'python3 {shell_arg(os.path.join(HERE, "dust.py"))} new <原图> --project <新的项目目录>')
def require_work_files(p, images=None, rework=True):
    """缺件时在改动任何状态之前拒绝，说明不能再返工，而不是报“文件不存在”或留下卡住的事务。"""
    gone = missing_work_files(p, p.d['images'] if images is None else images, rework)
    if gone: die(cleaned_note(p, gone, rework))

def lossy_output(im):
    """用户在①选了原格式再压缩：逐像素证明只到编码前母版，交付文件整幅有细微改变。"""
    return Path(output_names.current(im)).suffix[1:].lower() in film_formats.LOSSY
LOSSY_NOTE='（证明针对编码前母版；交付文件按原格式再压缩，整幅有细微改变）'
def cands_at(d, im):
    """这张图按项目记录 d 的档位是否要走纹理区候选（还没选档算否）。"""
    return (im.get('level') or d.get('level') or 0) >= 2 and not im.get('skip_cands')
def need_cands(p, im): return cands_at(p.d, im)
def stale_builds(images, before, after):
    """这次改档会让哪些图的旧成片作废（1 档 <-> 2 档及以上）。"""
    return [im for im in images if im.get('built_with') and after(im) != before.get(im['code'], after(im))]
def level_shape(d, im):
    """一张图按项目记录 d 会怎样处理：(档位, 是否走纹理区候选)。"""
    return (im.get('level') or d.get('level'), cands_at(d, im))
def refuse_relevel(p, changed, stale, what, n=None, more=''):
    """换档 / 跳过候选在改动任何记录之前拒绝的两种情况（changed：处理方式会变的图；stale：旧成片会作废、要整张重建的图）：
    1) 项目在交付时清理过（deliver --clean）：已出片的图一律不能改。改了等于重做，而清理后不能再返工；放行的话，新档位和用户验收时
       提交的档位对不上，deliver 被拒，status 又只会说“无法再返工”，已交付的项目就卡住了。
    2) 没清理过，但要整张重建而重建要用的工作文件已经不在。"""
    if p.d.get('cleaned'):
        gone = [im['name'] for im in changed if im.get('built_with')]
        why = f'项目已在交付时清理过中间文件（{p.d["cleaned"]}），{"、".join(gone)} 已经出片，{what}等于把它重做一遍，而清理后不能再返工'
    else:
        gone = missing_work_files(p, stale, rework=False)
        why = f'{"、".join(gone)} {what}后要整张重建，而重建要用的工作文件（解码工作副本或上一轮的返工蒙版）已经不在'
    if not gone: return
    me = f'python3 {shell_arg(os.path.join(HERE, "dust.py"))}'
    fresh = [im['name'] for im in changed if not im.get('built_with')] if n else []
    say(f'ERROR: 不能在这个项目里{what}：{why}。{"档位没有改" if n else "没有改成跳过"}，成片和原图都没有动。')
    nxt(f'如实告诉用户：这些图不能在本项目里{what}。要重做，请用原图另建项目：{me} new <原图> --project <新的项目目录>' + (f' --level {n}' if n else '')
        + (f'；还没出片的图（{"、".join(fresh)}）不受影响，照常出片；要给它们换档，请用户在复查页这张图的卡片上选档后提交（rework 会按新档重做）' if fresh else '') + more)
    sys.exit(1)
def drop_stale_builds(images, before, after):
    """1 档 <-> 2 档及以上会改变像素：像 rework 一样作废旧成片的完成标记，先 run 重建，复核者不在旧成片上记新档的账。"""
    stale = []
    for im in images:
        if im.get('built_with') and after(im) != before.get(im['code'], after(im)):
            im.pop('built_with', None); im['in_station'] = False; stale.append(im['name'])
    if stale: say('这些图的成片按旧档生成，需要重建后才能复核和验收：' + '、'.join(stale))
    return stale
def cmd_run(a):
    take = flag(a, '--take-over'); p = P(a[0]); guard(p, take); mark_agent(p)
    if not NEST[0]: sync_workers(p)
    if not p.d.get('level'): die('the strength level is not chosen yet. Run: dust.py wait PROJECT (the user picks it on the start page), or dust.py set-level PROJECT N')
    # 返工、手动标记里嵌套的 run 只处理本次返工的图（都带 rebuild 事务）：别的图待确认正负片不挡它，也不被顺带处理。
    targets = [im for im in p.d['images'] if im.get('rebuild')] if NEST[0] else p.d['images']
    require_polarity(p, targets)
    legacy_polarity(p, targets)
    project_files.upgrade_pixels(p)
    ran = False
    me = f'python3 {shell_arg(os.path.join(HERE, "dust.py"))}'; waiting = []; N = len(p.d['images'])
    for k, im in enumerate(p.d['images']):
        if not still_mine(p): sys.exit(3)
        if NEST[0] and not im.get('rebuild'): continue
        project_files.validate_layout(p.root,p.d['images'])
        project_files.protect_work(p,im)
        wk = p.wk(im); os.makedirs(wk, exist_ok=True); out = p.out(im); t0 = time.time(); os.makedirs(os.path.dirname(out), exist_ok=True)
        vj = os.path.join(wk, 'verdicts.json'); has_rev = os.path.exists(os.path.join(wk, 'review.pkl'))
        done_with = im.get('built_with')            # 'none' or 'verdicts'
        want = 'verdicts' if (need_cands(p, im)) else 'none'
        if (im.get('rebuild') or {}).get('abandoning'):
            # 上次放弃返工时被中断或换了执行者：把放弃做完，绝不改成发布。
            abandon_rework(p,im,None,want,vj); continue
        if os.path.exists(out) and done_with == want: say(f'[{im["code"]}] {im["name"]}: done'); continue
        require_work_files(p, [im], rework=False)
        if not film_formats.locked_input(im):
            im['settings_locked']=True
            p.save()
        project_files.claim(p, im)
        before = project_files.snapshot(p, im)
        ran = True
        key = 'rework' if NEST[0] else 'process'
        phase(p,key,'processing','正在'+('返工 ' if NEST[0] else '处理 ')+im['name'],active=True,image=im['name'],i=k+1,n=N)
        cycle = '返工第 '+str((sstate(p).get('round') or 1))+' 轮' if NEST[0] else '处理'
        picture = monitor.Picture(p.station(),im['name'],cycle)
        cold = not os.path.exists(wk+'/scan.done')
        picture.tick('读图',0)
        if os.path.exists(wk+'/扫描未完成') or not (os.path.exists(wk + '/mask_smooth.npy') and (os.path.exists(wk + '/scan.done') or os.path.exists(wk + '/smooth_comps.pkl'))):
            say(f'[{im["code"]}] {im["name"]}: finding the smooth zones and cleaning them ...')
            Path(wk,'扫描未完成').touch()
            if not os.path.exists(wk + '/stage0.npy'): p.sh(im, 'to_npy.py', wk + '/stage0.npy',picture=picture)
            p.sh(im, 'scan_gate.py', wk, wk + '/stage0.npy', '1.35', log='scan_gate.log',picture=picture); Path(wk,'scan.done').write_text(time.strftime('%Y-%m-%d %H:%M:%S')); Path(wk,'扫描未完成').unlink()
        if want == 'verdicts' and not has_rev:
            if not os.path.exists(wk+'/stage1.npy'):
                with tempfile.TemporaryDirectory(dir=wk,prefix='.纹理_') as temp:
                    stage=Path(temp)/'stage1.npy'
                    p.sh(im,'apply2.py',wk,stage,'valid='+wk+'/gate_full.npy','sky='+wk+'/mask_smooth.npy')
                    os.replace(stage,wk+'/stage1.npy')
            say(f'[{im["code"]}] collecting candidates in textured areas and drawing the review sheets ...')
            picture.tick('检测纹理区',50,detail='纹理区单遍')
            p.sh(im, 'scan_t2g.py', wk, wk + '/stage1.npy',picture=picture); o = p.sh(im, 'build_review2.py', wk, wk + '/stage1.npy', p.sheets(im), im['code'], log='sheets.log'); say('   ', o.strip().splitlines()[-1])
        if want == 'verdicts' and not os.path.exists(vj):
            waiting.append(im)
            picture.finish('等待纹理区候选裁决',62)
            project_files.register_cache(p, im, before)
            p.save()
            if cold:
                im['scan_seconds'] = time.time()-t0
                p.save()
            continue
        if os.path.lexists(out) and not im.get('built') and not im.get('stats'):
            reserved = {output_names.current(i).casefold() for i in p.d['images'] if i is not im}
            im['output_file'] = output_names.choose(Path(p.root)/'成片',im,{},None,None,[],reserved,own=False)
            out = p.out(im)
            p.save()
        tx=im.get('rebuild')
        if tx and not tx.get('planned'):
            die('返工计划尚未完成，请按原命令续跑。')
        failed=None
        with tempfile.TemporaryDirectory(dir=wk,prefix='.待核对_') as staging:
            candidate=Path(staging)/'候选.tiff'
            o=p.sh(im,'finalize.py',wk,im['code'],vj if want=='verdicts' else 'none',candidate,log='finalize.log',picture=picture)
            st=[l for l in o.splitlines() if l.startswith(('changed px','written'))]
            if not any('outside masks 0 ' in l for l in st) or not any('verified identical: True' in l for l in st):
                die(f'{im["name"]}：候选成片的逐位校验失败。')
            if film_formats.native_export(im):
                published=Path(staging)/('发布'+Path(out).suffix)
                proof=p.sh(im,'native_output.py',json.dumps(im),wk,candidate,published,log='native.log',picture=picture)
                if 'outside masks 0 | verified identical: True' not in proof: die('原始样本写出校验失败。')
                counts=next(line for line in proof.splitlines() if line.startswith('changed px'))
                spots=st[0].split(' | repaired spots ~ ')[-1]
                st=[counts+' | repaired spots ~ '+spots,proof.strip().splitlines()[-1]]
                candidate=published
            if tx:
                report=Path(p.root)/tx['report']
                if (report/'report.json').is_file():
                    p.sh(im,'rework.py','views',wk,report)
                try:
                    project_files.prove(p,im,candidate)
                except project_files.ProofFailed as error:
                    if not still_mine(p): sys.exit(3)    # 动手前先核对执行权：已切换就按交接处理，放弃由新执行者的下一条命令完成
                    failed=error     # 确定做不到框外 0 改动：出临时目录后放弃本次返工
                except SystemExit as error:
                    if error.code==3 or not still_mine(p): sys.exit(3)    # 证明进行中执行者被切换：按交接处理，不记 proof_failed
                    p.d['proof_failed']={im['name']:str(error)}
                    p.save()
                    die('PROOF FAILED：'+str(error))
                except (ValueError,OSError) as error:
                    if not still_mine(p): sys.exit(3)
                    # 比较中断或计数缺失：保留事务，可以按原命令续跑。
                    p.d['proof_failed']={im['name']:str(error)}
                    p.save()
                    die('PROOF FAILED：'+str(error))
            if failed is None:
                candidate_hash=project_files.digest(candidate)
                with RS().locked(p.station()):
                    if not still_mine(p): sys.exit(3)
                    film_formats.check_source(im)
                    project_files.protect(out,project_files.original_paths(p))
                    if not os.path.exists(out):
                        output_names.move_exclusive(candidate,Path(out),uuid.uuid4().hex)
                    elif im.get('built') or im.get('stats'):
                        os.replace(candidate,out)
                    else:
                        die('成片名已被占用，请重试。')
                    if Path(out).suffix[1:].lower() in film_formats.LOSSY:
                        master=Path(staging)/'编码前.tiff'
                        im['encoding_master']='编码前_'+candidate_hash[:16]+'.tiff'
                        im['encoding_sha256']=project_files.digest(master)
                        os.replace(master,Path(wk)/im['encoding_master'])
                        project_files.register(p,Path(wk)/im['encoding_master'])
                    im['output_sha256']=candidate_hash
                    # 复核记账按成片：整张重建换新的基准摘要；框内返工（已证明框外 0 改动）沿用原基准，只送复验。
                    if not (tx and tx.get('local') and im.get('review_base')): im['review_base']=candidate_hash
                    if tx: tx.update(published=True,candidate_sha256=candidate_hash)
                    project_files.register_cache(p,im,before)
                    im.update(built_with=want,stats=' | '.join(st),built=time.strftime('%Y-%m-%d %H:%M:%S'),in_station=False)
                    p.save()
        if failed is not None:
            abandon_rework(p,im,failed,want,vj)
            picture.finish('返工未发布：做不到框外 0 改动，已还原，成片保持返工前的版本')
            continue
        picture.finish('修补完成；编码前母版遮罩外 0、逐位一致。交付文件按原格式再压缩，整幅有细微改变' if lossy_output(im) else '修补完成，遮罩外 0，逐位核对一致')
        first_part = im.pop('scan_seconds',0)
        if not NEST[0]: timing(p,'run',time.time()-t0+first_part,[im],cold=cold or bool(first_part),level=p.level(im))
        p.save()
        say(f'[{im["code"]}] {im["name"]}: OK in {time.time() - t0:.0f} s | {im["stats"]}')
    p.save()
    if ran and (waiting or not NEST[0]):
        phase(p,'rework' if NEST[0] else 'process','candidates' if waiting else 'built',
              '等待纹理区候选裁决' if waiting else '成片已核对，等待生成复查页',images=[i['name'] for i in waiting])
    if waiting:
        say('\n' + '-' * 70 + f'\n{len(waiting)} image(s) wait for the candidate review (level 2 and up):')
        for im in waiting: say(f'  {im["code"]} {im["name"]}: {len(glob.glob(os.path.join(p.sheets(im), "*.jpg")))} sheets in {p.sheets(im)}')
        nxt(f'have TWO reviewers judge the sheets as described in "{os.path.join(HERE, "..", "references", "candidate-review.md")}", save their answers as JSON, then:\n'
            f'  {me} verdicts {shell_arg(p.root)} first.json second.json\n  (no reviewers available, or too many sheets? finish without these candidates: {me} skip-candidates {shell_arg(p.root)})')
    else: nxt(f'look at 2-3 fragile places per image yourself (qa_view.py, see SKILL.md), then open the review station for the user:\n  {me} review {shell_arg(p.root)}')

def restore_masks(p,im,tx):
    """用 prepare_marks 保存在 上一版/<uuid>/蒙版 的快照把用户蒙版还原到本轮开始前。"""
    wk=Path(p.wk(im))
    folder=(Path(p.root)/tx['baseline']).parent/'蒙版'
    saved=tx['mask_snapshot']['files']
    for name in MASK_FILES:
        if name in saved: shutil.copyfile(folder/name,wk/name)
        elif (wk/name).exists(): (wk/name).unlink()
    project_files.refresh(p,im,[n for n in MASK_FILES if n in project_files.CACHE_NAMES])

def abandon_rework(p,im,error,want,vj):
    """框外证明确定不为 0：放弃这次返工。蒙版还原到本轮开始前，旧成片原样保留，什么都不发布。
    “框外新增/撤销为 0”和“框外重绘为 0”仍是发布的硬条件，这里不放宽，只是给出出路。
    放弃可续：先在事务上记下 abandoning 再动手；中断或换执行者后，续跑（error=None）看到它就把放弃做完，绝不改成发布。"""
    tx=im['rebuild']
    if error is not None:
        say('PROOF FAILED：'+str(error))
        if not tx.get('local') or not tx.get('mask_snapshot'):
            p.d['proof_failed']={im['name']:str(error)}; p.save()
            die('PROOF FAILED：'+str(error)+'；缺少本轮开始前的蒙版快照，无法自动放弃，请从备份恢复项目记录。')
        if not still_mine(p): sys.exit(3)
        tx['abandoning']=dict(nums=list(error.nums),message=str(error),at=time.strftime('%Y-%m-%d %H:%M:%S'))
        p.save()
    else:
        say(f'{im["name"]}：续跑上次没做完的放弃（{tx["abandoning"]["message"]}），不发布任何改动。')
    nums=tx['abandoning']['nums']
    say(f'{im["name"]}：这次返工做不到“框外一个像素都不动”，自动放弃：蒙版还原到本轮开始前，旧成片原样保留，不发布任何改动。')
    restore_masks(p,im,tx)
    if 'prior' in tx:
        for key,value in tx['prior'].items():
            if value is None: im.pop(key,None)
            else: im[key]=value
    else:   # 旧版本开始的事务没有记下开工前字段：旧成片按当前档位生成，计划标记属于本事务
        im['built_with']=want
        if im.get('planned')==tx['key']: im.pop('planned',None)
    report=Path(p.root)/tx['report']
    data=jload(report/'report.json',{}) or {}
    reason=f'框外新增或撤销 {nums[0]} px、已修像素被重算 {nums[1]} px'
    data['abandoned']=dict(reason=reason,nums=nums,at=tx['abandoning']['at'])
    if data: jsave(report/'report.json',data)
    # 重新生成与旧成片对应的工作缓存（final.npy 等供下一轮返工和复核读取），并核对与已发布成片一致。
    wk=Path(p.wk(im))
    with tempfile.TemporaryDirectory(dir=wk,prefix='.还原_') as staging:
        candidate=Path(staging)/'候选.tiff'
        p.sh(im,'finalize.py',wk,im['code'],vj if want=='verdicts' else 'none',candidate,log='finalize.log')
        if film_formats.native_export(im):
            published=Path(staging)/('发布'+Path(p.out(im)).suffix)
            p.sh(im,'native_output.py',json.dumps(im),wk,candidate,published)
            candidate=published
        regenerated=project_files.digest(candidate)
    same=regenerated==tx['sha256']
    if not still_mine(p): sys.exit(3)
    if same: say('  已还原的工作状态重新生成的成片与已发布成片逐字节一致。')
    else:
        # 工作缓存对不上已发布成片：之后的返工证明和整张重建都以它为准，不能当作没事。记下并报错（已发布成片未动）。
        say(f'ERROR: {im["name"]} 放弃返工后，按还原的蒙版重新生成的成片与已发布成片不一致（已发布成片未动）。'
            '工作缓存可能残留了本轮的改动，之后整张重建可能把已放弃的改动带回来；已记在 project.json 的 abandon_mismatch，请先查明原因再继续这张图。')
        p.d.setdefault('abandon_mismatch',{})[im['name']]=dict(published=tx['sha256'],regenerated=regenerated,report=tx['report'],
                                                               at=time.strftime('%Y-%m-%d %H:%M:%S'))
    if not isinstance(tx['key'],list):
        boxes=[dict(x=f['x'],y=f['y'],w=f['w'],h=f['h'],category=f.get('category')) for f in data.get('findings',[])]
        p.d.setdefault('rework_failed',{})[im['name']]=dict(rev=tx['key'],reason=reason,nums=nums,report=tx['report'],
                                                            boxes=boxes,at=time.strftime('%Y-%m-%d %H:%M:%S'),**({} if same else {'mismatch':True}))
    im.pop('rebuild',None)
    p.d.pop('proof_failed',None)
    p.save()
    monitor.event(p.station(),f"{im['name']} · 返工未发布：{reason}，做不到框外 0 改动，已自动放弃"+('' if same else '；重新生成的成片与已发布成片不一致，已记录'))

def legacy_grain(p):
    """没有 grain_key 的旧项目：颗粒按斑点编号取样，撤销或改动任何一处都会让别处已修的像素被重算，画大框也没用。"""
    return p.d.get('grain_key')!='pos'
FAIL_TEXT='⚠ 没有返工：这个框做不到“框外一个像素都不动”（{reason}），已自动放弃，成片仍是返工前的版本。可以把框画大到盖住整处修补后重新提交，或改判通过。'
FAIL_TEXT_IMAGE=('⚠ 没有返工：这张图这次的返工整体没能完成——其中有框做不到“框外一个像素都不动”（{reason}），无法确定是哪一个框，'
                 '所以这张图的框都没有做，已自动放弃，成片仍是返工前的版本。可以把出问题那处的框画大到盖住整处修补后重新提交，或改判通过。')
FAIL_TEXT_LEGACY=('⚠ 没有返工：这是旧版本建的项目，颗粒按斑点编号取样，改动或撤销任何一处都会让框外已修的像素被重算，'
                  '做不到“框外一个像素都不动”（{reason}），已自动放弃，成片仍是返工前的版本。画大框也没用；可以改判通过，或用原图另建项目重做。')
def fail_text(p, rec):
    return (FAIL_TEXT_LEGACY if legacy_grain(p) else FAIL_TEXT_IMAGE if len(rec.get('boxes') or [])>1 else FAIL_TEXT).format(reason=rec['reason'])
def failure_choices(names, legacy=False):
    if legacy:
        return (f'如实告诉用户：{"、".join(names)} 这次的返工没有做。这是旧版本建的项目，颗粒按斑点编号取样，改动或撤销任何一处都会让框外已修的像素被重算，'
                '违反“框外一个像素都不动”，画大框也没用，所以已自动放弃，成片仍是返工前的版本，没有发布任何改动。可行的选择：'
                '1) 觉得现在可以接受，就把这张改判通过后提交；2) 用原图另建项目重做：'
                f'python3 {shell_arg(os.path.join(HERE, "dust.py"))} new <原图> --project <新的项目目录>。不要重跑同一条 rework，结果会一样。')
    return (f'如实告诉用户：{"、".join(names)} 这次的返工没有做。框里要改的修补和框外已修的斑点连在一起，照框返工会让框外已修的像素被重算，'
            '违反“框外一个像素都不动”，所以已自动放弃，成片仍是返工前的版本，没有发布任何改动。一张图有几个框时，无法确定是哪个框造成的，这张图的框都没有做。可行的选择：'
            '1) 在复查页把框画大，盖住这整处修补（连同和它相连的斑点）后重新提交；2) 觉得现在可以接受，就把这张改判通过后提交；'
            '3) 改成“误伤：请恢复”撤销整处修补。不要重跑同一条 rework，结果会一样。')
def pending_failures(p):
    """放弃过的返工，且用户还没有新的提交：需要执行者如实告诉用户。"""
    recs=p.d.get('rework_failed') or {}
    latest=max([d.get('rev') or 0 for d in subs(p)] or [0])
    return {n:r for n,r in recs.items() if not isinstance(r.get('rev'),int) or latest<=r['rev']}
def failure_blocks(p, fb):
    """这份提交里要返工的图都已在同一提交上放弃过：不再提示重跑 rework。"""
    if not fb: return False
    recs=p.d.get('rework_failed') or {}; sid=sub_id(fb)
    names=[i['image'] for i in fb.get('images',[]) if i.get('verdict')=='fix' or (i.get('strength') and level_of(p,i['image']) not in (None,i['strength']))]
    return bool(names) and all((recs.get(n) or {}).get('rev')==sid for n in names)
def open_rework(fb, p):
    return wants_fix(fb,p) and not failure_blocks(p,fb)
def cleaned_rework(p, fb):
    """这份提交要返工的图，工作文件已在交付时清掉：返回给执行者的说明（rework 会拒绝，不要让人去跑它）。"""
    gone = missing_work_files(p, rework_targets(p, fb))
    return ('如实告诉用户：' + cleaned_note(p, gone) + '（不要运行 rework，它会拒绝。）') if gone else ''
def rework_targets(p, fb):
    """这份提交真正要返工的图（和 wants_fix 同一个条件）：判了要修，或用户选的档位和现在的不一样。通过且档位没变的图不算：
    提交里每张图都带 strength，把“带 strength”当成要返工，清理过的旧图就会挡住之后新加进项目的图返工。"""
    names = {i['image'] for i in (fb or {}).get('images', [])
             if i.get('verdict') == 'fix' or (i.get('strength') and level_of(p, i['image']) not in (None, i['strength']))}
    return [im for im in p.d['images'] if im['name'] in names]
def station_failures(p, names):
    """在复查页的这张图和对应标记上写明“未能在不动框外像素的前提下返工”及原因。"""
    rs=RS(); st=p.station(); recs=p.d.get('rework_failed') or {}
    with rs.locked(st):
        _,s=rs.load(st)
        for n in names:
            rec=recs.get(n)
            if not rec: continue
            x=s['images'].setdefault(n,{})
            x['rework_failed']=dict(rev=rec['rev'],reason=rec['reason'],at=rec['at'])
            text=fail_text(p,rec)
            same=lambda m,b: abs(m['x']-b['x'])<=2 and abs(m['y']-b['y'])<=2 and abs(m['w']-b['w'])<=2 and abs(m['h']-b['h'])<=2
            for b in rec.get('boxes',[]):
                for m in x.get('marks',[]):
                    if not m.get('old') and same(m,b): m.update(failed=True,result=text)
                for g in x.get('sugs',[]):
                    # 没有人在手工处理：不记成 manual（“执行者手工处理中”），而是没有返工、等用户决定
                    if g.get('state')=='sent' and same(g,b): g.update(state='dropped',failed=True,result=text)
        rs.jsave(rs.paths(st)[1],s)

def cmd_verdicts(a):
    single = flag(a, '--single'); take = flag(a, '--take-over'); p = P(a[0]); guard(p, take); fs = a[1:]
    if not fs or (len(fs) < 2 and not single): die('two reviewers are required (first.json second.json). One reviewer only: add --single (more risk of removing real detail).')
    V = []
    for f in fs[:2]:
        d = jload(f);
        if d is None: die('cannot read ' + f)
        if isinstance(d, dict) and 'verdicts' in d: d = d['verdicts']
        if isinstance(d, list): d = {x['id']: x['verdict'] for x in d}
        V.append({k: str(v)[:1].lower() for k, v in d.items()})
    if single: V.append(V[0])
    for im in p.d['images']:
        if not os.path.exists(os.path.join(p.wk(im), 'review.pkl')): continue
        idx = jload(os.path.join(p.wk(im), 'review_index.json'), {}); A = {k: v for k, v in V[0].items() if k in idx}; B = {k: v for k, v in V[1].items() if k in idx}
        if not A: continue
        jsave(os.path.join(p.wk(im), 'verdicts.json'), {'result': [{'a': ','.join(f'{k}:{v}' for k, v in A.items()), 'b': ','.join(f'{k}:{v}' for k, v in B.items())}]})
        im.pop('built_with', None) if im.get('built_with') == 'verdicts' else None
        say(f'{im["code"]} {im["name"]}: {len(A)}/{len(idx)} candidates judged | both say dust: {sum(1 for k in A if A[k] == "d" and B.get(k) == "d")}' + (f' | NOT judged (will not be repaired): {len(idx) - len(A)}' if len(A) < len(idx) else ''))
    p.save(); monitor.event(p.station(),'已登记纹理区裁决'); nxt(f'python3 {shell_arg(os.path.join(HERE, "dust.py"))} run {shell_arg(p.root)}')

def cmd_skip(a):
    take = flag(a, '--take-over'); p = P(a[0]); guard(p, take)
    targets = [p.find(a[1])] if len(a) > 1 else p.d['images']
    flip = [im for im in targets if need_cands(p, im)]      # 现在按“带候选”处理的图：改成跳过后，已出片的要整张重建
    refuse_relevel(p, flip, [im for im in flip if im.get('built_with')], '跳过纹理区候选')
    for im in targets: im['skip_cands'] = True
    p.save(); monitor.event(p.station(),'执行者选择跳过纹理区候选'); say('textured-area candidates will not be repaired for', a[1] if len(a) > 1 else 'all images'); nxt(f'python3 {shell_arg(os.path.join(HERE, "dust.py"))} run {shell_arg(p.root)}')

def detect_agent():
    """Which agent is running this, for the station's look only (its character and colour). DUST_AGENT=claude|codex|gemini|deepseek
    overrides. Otherwise: markers each agent sets in the environment, then the names of the parent processes."""
    e = os.environ.get('DUST_AGENT', '').strip().lower()
    if e in ('claude', 'codex', 'gemini', 'deepseek', 'qwen', 'grok', 'minimax', 'kimi', 'zhipu', 'other'): return e   # the page's prompts set it; other = an agent without its own card
    # most specific first: an agent started from another agent's terminal inherits the outer one's markers too
    if os.environ.get('GEMINI_CLI') or os.environ.get('ANTIGRAVITY_AGENT') or os.environ.get('ANTIGRAVITY_CONVERSATION_ID'): return 'gemini'
    if os.environ.get('CODEX_SANDBOX') or os.environ.get('CODEX_THREAD_ID') or os.environ.get('CODEX_MANAGED_BY_NPM'): return 'codex'
    if os.environ.get('DSH_HOME') or os.environ.get('DSH_SESSION_ID') or os.environ.get('DSH_PERMISSION_MODE'): return 'deepseek'
    if os.environ.get('CLAUDECODE') or os.environ.get('CLAUDE_CODE_ENTRYPOINT'): return 'claude'
    if os.name == 'nt': return None
    pid = os.getppid()
    for _ in range(15):
        try: out = subprocess.run(['ps', '-o', 'ppid=,comm=', '-p', str(pid)], capture_output=True, text=True, timeout=3).stdout.strip()
        except Exception: return None
        if not out: return None
        pp, comm = (out.split(None, 1) + [''])[:2]; n = os.path.basename(comm).lower()
        if 'qoder' in n or 'qwen' in n: return 'qwen'
        if 'grok' in n or 'cursor' in n: return 'grok'          # Grok Build is the former Cursor (same app id)
        if 'minimax' in n or n in ('mcode', 'mmx'): return 'minimax'   # MiniMax Code's command is mcode
        if 'kimi' in n: return 'kimi'
        if 'zcode' in n: return 'zhipu'
        if 'claude' in n: return 'claude'
        if 'codex' in n: return 'codex'
        if n in ('agy',) or 'antigravity' in n or 'gemini' in n: return 'gemini'
        if 'deepseek' in n or n in ('dsh',): return 'deepseek'
        if not pp.isdigit() or int(pp) <= 1: return None
        pid = int(pp)
    return None
AG_NAME = {'claude': 'Claude', 'codex': 'Codex (GPT)', 'gemini': 'Antigravity (Gemini)', 'deepseek': 'DeepSeek', 'qwen': 'Qoder (Qwen)', 'grok': 'Grok Build', 'minimax': 'MiniMax Code', 'kimi': 'Kimi Code', 'zhipu': 'ZCode (Zhipu GLM)', 'other': 'the other agent (generic)'}
def sstate(p): return jload(os.path.join(p.station(), 'feedback', 'state.json'), {}) or {}
def executor(p): return sstate(p).get('executor')
def reviewer(p): return sstate(p).get('reviewer')
def guard_reviewer(p, take=False, claim=None):
    """reviewer commands: only the reviewer the user chose on the page (or an agent that cannot be identified).
    claim = (mode, auto_low) from a prompt made on the offline page: record this agent as the reviewer if the project has none yet"""
    rv = reviewer(p); me = detect_agent()
    if not me: die('请设置 DUST_ROLE=reviewer 和对应的 DUST_AGENT，再运行复核命令。')
    if not rv and claim is not None:
        rs = RS(); st = p.station()
        with rs.locked(st):
            _, s = rs.load(st)
            if not s.get('reviewer') and not s.get('reviewer_at'):
                s['reviewer'] = me; s['reviewer_at'] = time.strftime('%Y-%m-%d %H:%M:%S'); s['review_mode'] = claim[0] if claim[0] in ('ask', 'auto') else 'ask'; s['auto_low'] = bool(claim[1])
                rs.jsave(rs.paths(st)[1], s)
            rv = s.get('reviewer')
        say(f'reviewer of this project: {AG_NAME.get(rv, rv)} (chosen by the user on the offline page)' if rv == (me or 'claude') else '')
    if not rv: die('the user has not chosen a reviewer for this project (on the page: ② → 复核者). Only the executor works on it.')
    if me == rv: return me
    if take:
        rs = RS(); st = p.station()
        with rs.locked(st):
            _, s = rs.load(st); rs.select_reviewer(s, me); rs.jsave(rs.paths(st)[1], s)
        say(f'taking the reviewer role over from {AG_NAME.get(rv, rv)} (the user said so)'); return me
    die(f'the user chose {AG_NAME.get(rv, rv)} as the reviewer of this project, not you ({AG_NAME.get(me, me)}). Tell the user; only if the user tells YOU to review, repeat with --take-over')
def guard(p, take=False):
    """the user can hand the job to another agent on the page; the one that was running must then stop touching the project"""
    me=detect_agent();rs=RS();OWNER[0]=None
    with rs.locked(p.station()):
        _,s=rs.load(p.station())
        ex=s.get('executor');rv=s.get('reviewer')
        if NEST_OWNER is not None and NEST_OWNER!=(ex,s.get('executor_generation')):
            die('本次操作的执行权已切换，请由当前执行者续跑。')
        if (ex or rv or take) and not me: die(unidentified(ex, rv))
        if rv and me==rv and ex!=me and not take:
            die(f'you are the REVIEWER of this project. 请用 audit 和 suggest。')
        if ex and me!=ex and not take:
            die(f'the user handed this job to {AG_NAME.get(ex,ex)}；请由所选执行者操作。')
        if me and ex!=me:
            rs.select_executor(s,me);rs.jsave(rs.paths(p.station())[1],s)
            if ex: say(f'taking the job over from {AG_NAME.get(ex,ex)} (the user said so)')
        p.owner=me
        p.generation=s.get('executor_generation')
        OWNER[0]=(p.station(),me,p.generation)
        if not p.d.get('workers'):
            p.d['workers']=scan_plan.workers()[1];p.save()
def unidentified(ex, rv):
    """认不出调用者时的拒绝说明：只让它标明自己是哪一家；不是页面上选定的那位就停下问用户，不要冒用别人的身份。"""
    roles = '；'.join(x for x in ((f'执行者是 {AG_NAME.get(ex, ex)}（DUST_AGENT={ex}）' if ex else ''),
                                (f'复核者是 {AG_NAME.get(rv, rv)}（DUST_ROLE=reviewer DUST_AGENT={rv}）' if rv else '')) if x)
    return ('无法识别你是哪个 Agent。请在命令前加上你自己那一家的 DUST_AGENT（claude、codex、gemini、deepseek、qwen、grok、minimax、kimi、zhipu 或 other）。'
            + (f'用户在页面上选的：{roles}。' if roles else '')
            + '只有你就是用户选定的那一位时，才照上面写；如果你不是，就停下来问用户，不要借用别人的身份继续。status 可直接查看进度。')
def still_mine(p):
    state=sstate(p)
    ex=state.get('executor')
    if ((not ex or ex==getattr(p,'owner',detect_agent())) and
            state.get('executor_generation')==getattr(p,'generation',state.get('executor_generation'))): return True
    say('HANDED OVER：执行权已切换，旧任务已停止，尚未通过核对的候选不会发布。')
    nxt('请由当前执行者查看 status 并继续。')
    return False
def mark_agent(p):
    a = detect_agent(); ex = executor(p)
    if a and a == reviewer(p) and ex != a: return
    if a and (not ex or ex == a): jsave(os.path.join(p.station(), 'feedback', 'agent.json'), {'id': a, 'at': time.strftime('%Y-%m-%d %H:%M:%S')})
def station_url(p, samples=False):
    s = jload(os.path.join(p.station(), 'feedback', 'server.json'))
    if not s: return None
    try:      # straight to 127.0.0.1: sandboxes and proxy apps set http_proxy, and a proxy refuses or misroutes local addresses
        import urllib.request; op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        d = json.loads(op.open(s['url'] + 'api/state', timeout=2).read().decode('utf-8'))
        if (samples and any(im.get('input_format') for im in p.d['images']) and 'inputs' not in d) or d.get('panel_version',0)<3 or (samples and 'sample_version' not in d): return None  # 旧服务仍可运行，另开支持示意接口的端口。
        if d.get('station') and os.path.realpath(d['station']) != os.path.realpath(p.station()): return None   # that port now serves another project
        return s['url']
    except Exception: return None
def ensure_server(p, soft=False, samples=False):
    mark_agent(p)
    with RS().locked(p.station(),'.server-start.lock'):
        url = station_url(p,samples)
        if url: return url
        return start_server(p,soft,samples)


def start_server(p,soft,samples):
    st = p.station()
    os.makedirs(st, exist_ok=True); lf = os.path.join(st, 'server.log'); log = open(lf, 'a'); kw = dict(creationflags=0x00000008) if os.name == 'nt' else dict(start_new_session=True)
    cmd = [p.py(), '-IB', os.path.join(HERE, 'review_station.py'), 'serve', st, '--no-panel']
    pr = subprocess.Popen(cmd, stdout=log, stderr=log, stdin=subprocess.DEVNULL, **kw)
    for _ in range(40):
        time.sleep(0.25); url = station_url(p, samples)
        if url: return url
        if pr.poll() is not None: break
    try: pr.terminate()          # never leave a server behind that nobody can reach
    except Exception: pass
    tail = ''.join(open(lf, encoding='utf-8', errors='replace').readlines()[-5:]).strip()
    display_cmd=shlex.join(cmd)
    msg = (f'the review station web server did not answer (log: {lf}{": " + tail[-400:] if tail else ""}). The pages and files are built; only the '
           f'server is missing. Start it yourself where local servers are allowed (outside a sandbox), and keep it running:\n  {display_cmd}')
    if soft: say('WARNING:', msg); return None
    nxt('在允许本机监听的环境启动下列命令，打开它输出的 STATION_URL：\n  '+shlex.join(cmd))
    die(msg)
def RS():
    if HERE not in sys.path: sys.path.insert(0, HERE)
    import review_station
    return review_station
def cmd_panel(a):
    off = flag(a,'--off')
    on = flag(a,'--on')
    if len(a)!=1 or (off and on): die('用法：dust.py panel 项目 [--off | --on]')
    p=P(a[0])
    guard(p)
    if off or on:
        with RS().locked(p.station()):
            jsave(Path(p.station())/'feedback'/'panel.json',{'off':off})
    if off: return nxt('已关闭本项目后续自动弹窗，在内置面板保持当前复查页即可。')
    url=ensure_server(p,soft=True)
    nxt(station_panel.show(p.station(),url,explicit=on))
def handoff_command(p, rv, prompt_path, message):
    override = os.environ.get('DUST_REVIEWER_CMD')
    if override:
        return [arg.replace('{project}', p.root).replace('{prompt_file}', str(prompt_path))
                for arg in shlex.split(override)]
    if rv == 'codex':
        binary = '/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex'
        return [binary if os.path.isfile(binary) else 'codex', 'exec', '-C', p.root,
                '--skip-git-repo-check', '-s', 'workspace-write', '-o', str(prompt_path.parent / 'codex_last.md'), '-']
    if rv == 'minimax': return ['mcode', 'exec', '--cwd', p.root, '--permission', 'smart', '--input', '-']
    if rv == 'kimi': return ['kimi', '-p', message]
    if rv == 'claude': return claude_reviewer_command()
    return []

CLAUDE_NOTE = ('这是后台复核会话，只授予复核所需的最小权限：可读文件；只能运行本技能 dust.py 的 audit 和 suggest；'
               '只能在当前文件夹（项目/复核/）里写意见 JSON 和「交回执行者.md」。其他操作会被自动拒绝，不要换写法绕开；'
               '做不下去时把原因写进「交回执行者.md」后结束。')
def claude_reviewer_command():
    """Claude 后台复核：-p 非交互，只放行 dust.py 的 audit/suggest（带或不带 DUST_ROLE 前缀、三种引号写法），
    文件写入靠 acceptEdits 限在工作目录（cmd_handoff 以 项目/复核/ 为工作目录启动；acceptEdits 也会放行这个目录里的
    mv、rm 之类文件命令，碰不到原图和成片）；其他需要批准的请求交给 --permission-prompts none 自动拒绝。
    --setting-sources project,local：不加载用户级设置（~/.claude/settings.json 里的 allow 规则、钩子、插件），
    用户级的 PermissionRequest 钩子因此不参与后台复核；project/local 都在工作目录 项目/复核/ 下，cmd_handoff 启动前会移走那里的 .claude。
    托管（managed）设置仍会生效。万一仍然挂住，handoff_info 按 REVIEW_STALL 报“可能卡住”。
    结果用 --output-format json 输出，拒权按其中的 permission_denials 判断。参数按本机 claude --help 核对；没有用真实账号跑过。"""
    dust = str(Path(HERE) / 'dust.py')
    forms = dict.fromkeys([shlex.join(['python3', dust]), f'python3 "{dust}"', f"python3 '{dust}'"])
    rules = [f'Bash({prefix}{form} {sub} *)' for form in forms for prefix in ('', 'DUST_ROLE=reviewer DUST_AGENT=claude ')
             for sub in ('audit', 'suggest')]
    return ['claude', '-p', '--output-format', 'json', '--permission-mode', 'acceptEdits', '--permission-prompts', 'none',
            '--setting-sources', 'project,local', '--tools', 'Bash,Read,Write,Edit,Glob,Grep', '--append-system-prompt', CLAUDE_NOTE,
            '--allowedTools', *rules, 'Read', 'Glob', 'Grep']

def reviewer_alive(pid):
    if not pid: return False
    if os.name == 'nt':
        # Windows 上 os.kill(pid, 0) 会终止进程。tasklist 仅读取进程列表。
        result = subprocess.run(['tasklist', '/FI', f'PID eq {pid}', '/FO', 'CSV', '/NH'],
                                capture_output=True)
        return f'"{pid}"'.encode() in result.stdout
    try: return os.getsid(pid) == pid   # 后台复核者启动时独占一个会话
    except ProcessLookupError: return False
    except PermissionError: return True

def first_handoff_due(p, s):
    return (s.get('reviewer') and not s.get('handoff')
            and (s.get('audit') or {}).get('status') != 'reviewing'
            and any(audit_due(p, s)))

def reviewer_environment(rv, session):
    paths=os.environ.get('PATH',os.defpath).split(os.pathsep)
    paths.extend(map(os.path.expanduser,('~/.local/bin','~/.minimax/bin','/opt/homebrew/bin','/usr/local/bin')))
    env=dict(HOME=os.path.expanduser('~'),PATH=os.pathsep.join(dict.fromkeys(paths)),
             LANG='en_US.UTF-8',DUST_AGENT=rv,DUST_ROLE='reviewer',DUST_REVIEW_SESSION=session)
    allowed=['TMPDIR','TMP','TEMP','SystemRoot','USERPROFILE','APPDATA','LOCALAPPDATA']
    for key in ('HTTP_PROXY','HTTPS_PROXY','NO_PROXY','ALL_PROXY'):
        allowed.extend((key,key.lower()))
    if not os.environ.get('DUST_REVIEWER_CMD'):
        allowed.extend({'claude':['ANTHROPIC_API_KEY'],'kimi':['KIMI_API_KEY','MOONSHOT_API_KEY'],
                        'minimax':['MINIMAX_API_KEY'],'codex':['OPENAI_API_KEY']}.get(rv,[]))
    env.update({key:os.environ[key] for key in allowed if key in os.environ})
    return env

def current_prompt(p,s):
    settings=RS().prompt_settings(s)
    rv=settings['reviewer']; ex=settings['executor']
    cmd='DUST_ROLE=reviewer DUST_AGENT='+rv+' '+shlex.join(['python3',str(Path(HERE)/'dust.py')])
    proj=shlex.quote(p.root)
    mode='用户逐条决定采纳。' if settings['mode']=='ask' else (
        '意见自动送交返工。低把握意见也自动采纳。' if settings['auto_low'] else '意见自动送交返工，低把握意见由用户决定。')
    return (f"你是 {AG_NAME[rv]} 复核者；执行者 {AG_NAME.get(ex,ex)}，整批 {settings['level']} 档。{mode}\n"
            f"运行 {cmd} audit {proj}。按输出逐张看原尺寸检查图和增强图，对照 {Path(HERE).parent}/references/criteria.md。\n"
            "保留真实高光、结构与颗粒。报告框使用原图像素坐标，说明依据和把握度。只用 audit、suggest 参与复核。\n"
            f"在项目的复核目录保存意见 JSON，用 {cmd} suggest {proj} --file 意见.json 提交。"
            "看完本轮写 done 为 true，再运行 audit 检查下一轮，直到 ALL ACCEPTED。\n"
            "如需中断，在项目的复核/交回执行者.md 写明轮次、已查范围和下一步。\n")

def manual_activity(p,s):
    """复核者已在手动会话接手：本轮未交，或下一轮（首轮 / 复验）待开时，给出轮次、最后活动和恢复命令。"""
    audit=s.get('audit') or {}; h=s.get('handoff') or {}; rv=s.get('reviewer')
    if not h.get('manual_active') or rv not in AG_NAME: return ''
    when=h.get('last_activity') or audit.get('started_at') or audit.get('at') or '未记录'
    cmd=f'DUST_ROLE=reviewer DUST_AGENT={rv} '+shlex.join(['python3',str(Path(HERE)/'dust.py'),'audit',p.root])
    if audit.get('status')=='reviewing':
        where=f"手动复核第 {audit.get('round','?')} 轮尚未提交"
    else:
        full,re_=audit_due(p,s)
        if not full and not re_: return ''
        todo=([f"整张看 {'、'.join(full)}"] if full else [])+([f"复验 {'、'.join(re_)}"] if re_ else [])
        done=f"第 {audit['round']} 轮已交" if audit.get('round') else '还没有开过一轮'
        where=f"{done}，第 {(audit.get('round') or 0)+1} 轮待开（{'；'.join(todo)}）"
    return (f"{AG_NAME[rv]} 已在手动会话中接手复核。{where}，最后活动 {when}。"
            f"请在原来的 {AG_NAME[rv]} 会话继续运行：{cmd}（它会开下一轮）。那个会话已经关掉时，{manual_handoff(p, rv)}"
            "也可在页面②更换或取消复核者。")

def manual_handoff(p, rv):
    return f'请把「{p.root}/复核/交给复核者.md」的内容转贴到 {AG_NAME[rv]} 的新对话，再运行 wait。'

LAUNCH_EARLY = 30      # 秒：后台复核者在这之内退出、且本次会话从未开轮，算启动失败
def review_denial(p, d):
    """被拒的是不是复核必需的操作：本技能 dust.py 的 audit / suggest，或往 项目/复核/ 写文件。"""
    tool = str(d.get('tool_name') or ''); inp = d.get('tool_input') if isinstance(d.get('tool_input'), dict) else {}
    if tool == 'Bash':
        return bool(re.search(r'dust\.py["\']?\s+(audit|suggest)\b', str(inp.get('command') or '')))
    path = inp.get('file_path') or inp.get('notebook_path')
    if tool in ('Write', 'Edit', 'MultiEdit', 'NotebookEdit') and path:
        folder = os.path.realpath(os.path.join(p.root, '复核')); target = os.path.realpath(os.path.join(folder, str(path)))
        return target == folder or target.startswith(folder + os.sep)
    return False
def launch_failure(p, s):
    """后台复核者为什么退出：只看命令行与系统给出的结构化信息（Claude 的 JSON 结果、CLI 报错、存活时长），不看模型怎么措辞。
    返回 (类别, 说明)；看不出确定原因时返回 (None, 说明或 '')。"""
    rv = s.get('reviewer'); h = s.get('handoff') or {}
    tail = b''
    if h.get('log'):
        try:
            with open(h['log'], 'rb') as f:
                f.seek(max(h.get('log_offset', 0), f.seek(0, 2) - 65536)); tail = f.read()
        except OSError: pass
    raw = text = tail.decode('utf-8', 'replace'); note = ''
    a = s.get('audit') or {}
    began = a.get('by') == rv and (a.get('started_at') or '') >= (h.get('started_at') or '~')
    if rv == 'claude':
        result = None; cli = []
        for line in text.splitlines():
            item = None
            if line.strip().startswith('{'):
                try: item = json.loads(line.strip())
                except ValueError: item = None
            if isinstance(item, dict) and ('permission_denials' in item or item.get('type') == 'result'): result = item
            elif not isinstance(item, dict): cli.append(line)
        if result is not None:
            denied = [d for d in (result.get('permission_denials') or []) if isinstance(d, dict)]
            if denied:
                tools = '、'.join(dict.fromkeys(str(d.get('tool_name') or '?') for d in denied)) or '工具'
                why = f'Claude 后台会话的工具请求被自动拒绝（{tools}，共 {len(denied)} 次）'
                # 没开过轮、或被拒的正是复核必需的操作：重启也做不成，算拒权失败；已开轮的会话里被拒的无关请求只作说明。
                if not began or any(review_denial(p, d) for d in denied): return 'permission', why
                note = why + '，被拒的不是复核必需的操作，本次会话已开始复核，不影响重启'
            if result.get('is_error') or str(result.get('subtype') or '').startswith('error'):
                cli.append(str(result.get('result') or '')); cli.extend(str(e) for e in (result.get('errors') or []) if e)
        # 有 JSON 结果时，result 是模型写的正文：只看命令行自己的输出（非 JSON 的行）和 JSON 里表示出错的字段。
        text = '\n'.join(cli)
    low = text.lower()
    if 'permission denied' in low and ('env:' in low or 'errno' in low or len(text.strip()) < 400):
        return 'os_permission', '系统报 Permission denied（权限不足，无法运行复核者命令）'
    if rv == 'kimi' and '403' in low: return 'auth', 'Kimi 返回 403（账号或额度不允许这次调用）'
    if any(w in low for w in ('not logged in', 'please run /login', 'use /login', 'no model configured', 'invalid api key', '401 unauthorized', 'authentication_error')):
        return 'auth', '复核者没有登录或没有可用的模型账号'
    if any(w in low for w in ('unknown option', 'unrecognized option', 'unexpected argument', 'cannot combine', 'invalid value for', 'usage: ')):
        return 'usage', '复核者命令行不接受这次的启动参数'
    if 'command not found' in low or ('no such file or directory' in low and 'env:' in low):
        return 'missing', '找不到复核者命令或它依赖的程序'
    try: lived = os.path.getmtime(h['log']) - time.mktime(time.strptime(h['started_at'], '%Y-%m-%d %H:%M:%S'))
    except (KeyError, OSError, ValueError, OverflowError): lived = None
    if not began and lived is not None and lived < LAUNCH_EARLY and raw.strip():
        return 'early', f'复核者启动后约 {max(0, round(lived))} 秒就退出，本次没有开始复核'
    return None, note

REVIEW_STALL = 2 * 3600   # 秒：后台复核者还在运行、有活要做，却这么久没有任何进展，就提示可能卡住了（DUST_REVIEW_STALL 可改）
def review_stalled(p, s):
    """后台复核者还活着、本轮在看或有待看/待复验，却超过时限没有任何进展：返回停滞的秒数，否则 0。
    进展：交接开始、本轮开/交、日志、项目/复核/ 和本轮文件夹里的文件、成片（返工出片后才有新活）的最近改动时间。"""
    h = s.get('handoff') or {}; a = s.get('audit') or {}
    if a.get('status') != 'reviewing' and not any(audit_due(p, s)): return 0
    try: limit = float(os.environ.get('DUST_REVIEW_STALL') or REVIEW_STALL)
    except ValueError: limit = REVIEW_STALL
    marks = []
    for when in (h.get('started_at'), a.get('started_at'), a.get('done_at')):
        try: marks.append(time.mktime(time.strptime(when, '%Y-%m-%d %H:%M:%S')))
        except (TypeError, ValueError, OverflowError): pass
    folder = Path(p.root, '复核'); paths = [h.get('log'), folder] + [p.out(im) for im in p.d['images']]
    if a.get('round'):
        try: paths += [e.path for e in os.scandir(folder / f"第{a['round']}轮")]
        except OSError: pass
    try: paths += [e.path for e in os.scandir(folder)]
    except OSError: pass
    for path in paths:
        try: marks.append(os.path.getmtime(path))
        except (TypeError, OSError): pass
    idle = time.time() - max(marks) if marks else 0
    return idle if idle > limit else 0

def notice_key(status, action):
    """wait 去重用的键：同一件事只通知一次。“已有约 N 分钟没有任何进展”里的分钟数每分钟都在变，不算新情况。"""
    return re.sub(r'约 \d+ 分钟', '约 N 分钟', status) + ' ' + action
NO_RELAUNCH = ('permission', 'os_permission')
def handoff_info(p, s):
    """Return a status and an actionable interruption, if help is needed."""
    rv = s.get('reviewer')
    h = s.get('handoff') or {}
    if not rv or not h: return '', ''
    note = Path(p.root, '复核', '交回执行者.md')
    try:
        with note.open(encoding='utf-8', errors='replace') as f: reason = f.read(4096)
    except FileNotFoundError:
        reason = None
    except OSError as e:
        reason = str(e)
    if reason is not None:
        status = f'复核者已交回执行者：{note}\n{reason}'
    elif reviewer_alive(h.get('pid')):
        idle = review_stalled(p, s)
        if not idle: return f'复核者 {AG_NAME[rv]} 正在运行（PID {h["pid"]}）。', ''
        relaunch = f'python3 {shell_arg(os.path.join(HERE, "dust.py"))} handoff {shell_arg(p.root)} --relaunch'
        return (f'复核者 {AG_NAME[rv]} 仍在运行（PID {h["pid"]}），但已有约 {round(idle / 60)} 分钟没有任何进展，后台复核可能卡住了'
                f'（例如在等权限确认或网络）。日志：{h.get("log", "")}',
                f'告诉用户后台复核可能卡住了。运行 {relaunch}（会先结束卡住的 PID {h["pid"]} 再重启一次）；'
                f'或先结束它（kill {h["pid"]}），再{manual_handoff(p, rv)}')
    elif h.get('manual_active'):
        return manual_activity(p,s) or f'{AG_NAME[rv]} 已在手动会话中接手复核。', ''
    elif h.get('manual'):
        return f'{h["manual"]} {manual_handoff(p, rv)}', ''
    else:
        status = f'复核者 {AG_NAME[rv]} 已退出。日志：{h.get("log", "")}'
    if (s.get('audit') or {}).get('status') != 'reviewing' and not any(audit_due(p, s)):
        return status, ''
    relaunch = f'python3 {shell_arg(os.path.join(HERE, "dust.py"))} handoff {shell_arg(p.root)} --relaunch'
    kind, why = launch_failure(p, s) if h.get('log') else (None, '')
    if why and not kind: status = f'{status} {why}。'
    earlier = h.get('failures') or []
    if kind and (kind in NO_RELAUNCH or kind in earlier):
        # 确定性的原因：重启只会重复同样的失败（拒权、或同类原因已失败过一次），只给手动转贴并写明原因。
        again = '；上次重启后同样原因又失败了，不再建议重启' if kind in earlier else ''
        return f'{status} {why}{again}。', f'{manual_handoff(p, rv)}（原因：{why}{again}。）'
    if kind:
        return f'{status} {why}。', (f'{manual_handoff(p, rv)}（原因：{why}。重启只会得到同样的结果；只有先修好这个原因（例如已登录、已装好命令），'
                                     f'才可运行 {relaunch} 重试一次。）')
    return status, f'确认复核者已退出后运行 {relaunch}，或{manual_handoff(p, rv)}'

def cmd_handoff(a):
    if a[-1] in ('--file', '--reviewer', '--mode'): die('缺少参数：' + a[-1])
    source = opt(a, '--file'); again = flag(a, '--relaunch')
    chosen = opt(a, '--reviewer'); mode = opt(a, '--mode', 'ask'); low = flag(a, '--auto-low')
    if len(a) != 1 or mode not in ('ask', 'auto') or (chosen and (chosen not in AG_NAME or not source)):
        die('用法：handoff 项目 [--file 文件] [--relaunch]；离线说明另带 --reviewer 名字 [--mode ask|auto] [--auto-low]')
    p = P(a[0])
    if not executor(p): die('项目尚未登记执行者。先按页面选择完成首轮处理并运行 review。')
    guard(p); me = detect_agent()
    rs = RS(); st = p.station(); dest = Path(p.root, '复核', '交给复核者.md')
    with rs.locked(st):
        _, s = rs.load(st)
        if not me or s.get('executor') != me: die('只有当前执行者能交接，请核对 DUST_AGENT 和页面的选择。')
        if chosen and not s.get('reviewer') and not s.get('reviewer_at'):
            s.update(reviewer=chosen, reviewer_at=rs.now(), review_mode=mode, auto_low=low)
        rv = s.get('reviewer')
        if not rv or (chosen and chosen != rv): die('复核者为空或已改变，请以复查站当前选择为准。')
        if chosen and (mode != s.get('review_mode', 'ask') or (mode == 'auto' and low != bool(s.get('auto_low')))):
            die('复核模式已改变，请刷新页面并使用当前选择的说明。')
        h = s.get('handoff') or {}
        if reviewer_alive(h.get('pid')) and again and os.name != 'nt' and review_stalled(p, s):
            # 卡住的后台复核者：先结束它（独占的进程组），再按 --relaunch 重启。
            try: os.killpg(h['pid'], signal.SIGTERM)
            except OSError: pass
            for _ in range(50):
                if not reviewer_alive(h.get('pid')): break
                time.sleep(0.1)
            else:
                try: os.killpg(h['pid'], signal.SIGKILL)
                except OSError: pass
            say(f'已结束没有进展的复核者进程（PID {h["pid"]}），重新启动。')
        if reviewer_alive(h.get('pid')):
            say(f'复核者正在运行（PID {h["pid"]}），已跳过重复启动。'); return nxt(f'运行 wait {shell_arg(p.root)}')
        if h and not again:
            status, action = handoff_info(p, s)
            say(status); return nxt(action or manual_activity(p, s) or (manual_handoff(p, rv) if h.get('manual') else
                                    f'运行 python3 {shell_arg(os.path.join(HERE, "dust.py"))} wait {shell_arg(p.root)} 等复核意见与用户提交。'))
        failures = list(h.get('failures') or [])
        if h.get('log') and h.get('agent') == rv:
            kind, _ = launch_failure(p, s)
            if kind: failures.append(kind)     # 记下上次失败的类别：同类原因再失败就不再建议重启
        if source: src = Path(source)
        elif s.get('prompt_settings') == rs.prompt_settings(s) and Path(st,'feedback','reviewer_prompt.md').is_file(): src = Path(st, 'feedback', 'reviewer_prompt.md')
        elif h and dest.exists() and h.get('settings') == rs.prompt_settings(s): src = dest
        else: src=None
        try:
            if src is None: raw=current_prompt(p,s).encode('utf8')
            else:
                with src.open('rb') as f: raw=f.read(65537)
            message = raw.decode('utf-8')
            if not message.strip() or len(raw) > 65536: die('复核说明须为 1 至 65536 字节。')
            dest.parent.mkdir(exist_ok=True)
            rs.write_text(dest, message)
            note = dest.with_name('交回执行者.md')
            if note.exists(): note.rename(note.with_name(f'交回执行者_{time.time_ns()}.md'))
            cmd = handoff_command(p, rv, dest, message)
        except (OSError, ValueError) as e: die(f'读取或保存复核说明失败：{e}')
        h = dict(agent=rv, settings=rs.prompt_settings(s), started_at=rs.now(), session=uuid.uuid4().hex)
        if failures: h['failures'] = failures
        s['handoff'] = h
        if not cmd: h['manual'] = '此复核者需要手动交接。'
        else:
            log = dest.with_name(f'复核者_{rv}.log')
            local = dest.with_name('.claude')
            if rv == 'claude' and local.exists():   # 只加载 project/local 设置：工作目录里不留可被复核者自己写出的设置
                try: local.rename(local.with_name(f'.claude_停用_{time.time_ns()}')); say(f'已移走 {local}（后台复核不加载工作目录里的设置）。')
                except OSError as e: die(f'无法移走 {local}：{e}')
            env=reviewer_environment(rv,h['session'])
            try:
                with log.open('ab') as out, dest.open('rb') as inp:
                    h.update(log=str(log), log_offset=out.tell())
                    input_stream=subprocess.DEVNULL if rv=='kimi' and not os.environ.get('DUST_REVIEWER_CMD') else inp
                    # Claude 的文件写入只在工作目录内自动放行：以 项目/复核/ 为工作目录，写不到项目的其他文件。
                    workdir = str(dest.parent) if rv == 'claude' and not os.environ.get('DUST_REVIEWER_CMD') else p.root
                    child = subprocess.Popen(cmd, cwd=workdir, env=env, stdin=input_stream, stdout=out,
                                             stderr=subprocess.STDOUT, **(dict(creationflags=0x00000008) if os.name == 'nt' else dict(start_new_session=True)))
                    h['pid'] = child.pid
            except (OSError, ValueError) as e: h['manual'] = f'后台启动失败（{e}）。'
        rs.jsave(rs.paths(st)[1], s)
    monitor.reviewer(st,rv,'等待','已将复核说明交给 '+AG_NAME[rv])
    say('复核说明已保存：', dest)
    if h.get('manual'):
        say(h['manual']); return nxt(manual_handoff(p, rv))
    try: child.wait(timeout=0.35)
    except subprocess.TimeoutExpired: pass
    status, action = handoff_info(p, sstate(p))
    say(status); nxt(action or f'运行 python3 {shell_arg(os.path.join(HERE, "dust.py"))} wait {shell_arg(p.root)} 等复核意见与用户提交。')

def cmd_review(a):
    take = flag(a, '--take-over'); p = P(a[0]); guard(p, take); st = p.station(); py = p.py(); me = f'python3 {shell_arg(os.path.join(HERE, "dust.py"))}'; n = 0
    if project_files.legacy_gray(p): die('旧版灰度片需要先运行 run 重建，再生成复查页。')
    import sample_project
    sample_project.backfill(p)
    for im in p.d['images']:
        if not os.path.exists(p.out(im)): say(f'  {im["name"]}: not finished yet, left out'); continue
        if im.get('rebuild'):
            if not im['rebuild']['published']: continue
            project_files.validate_publication(p,im)
        if im.get('in_station'): continue
        if not still_mine(p): sys.exit(3)
        say(f'[{im["code"]}] building the before/after page for {im["name"]} (1-2 minutes) ...'); phase(p,'rework' if NEST[0] else 'process','pages','正在生成复查页 '+im['name'],active=True,image=im['name'])
        env=dict(os.environ,**film_formats.environment(im),NF_SCALE=json.dumps(im.get('scale')),DUST_PAGE_EXECUTOR=p.owner or '',DUST_PAGE_GENERATION=p.generation or '',
                 NF_ORIENTATION=str(im.get('orientation') or 1))
        if lossy_output(im) and im.get('encoding_master'):
            # 修补框按编码前母版标出，否则再压缩误差会被当成修补；页面注明交付文件整幅有细微改变。
            env['NF_REGION_SOURCE']=str(Path(p.wk(im))/im['encoding_master'])
        r = subprocess.run([py, '-IB', os.path.join(HERE, 'review_station.py'), 'add', st, film_formats.source(im), p.out(im), im['name']],env=env,capture_output=True,text=True,encoding='utf-8',errors='replace')
        if r.returncode==3 or (r.returncode and not still_mine(p)):
            # 建页期间执行者已切换：复查页保留原版本，这是交接而不是建页失败。
            if r.returncode==3: say('HANDED OVER：执行权已切换，旧任务已停止，复查页继续显示原版本。'); nxt('请由当前执行者查看 status 并继续。')
            sys.exit(3)
        if r.returncode: say(r.stdout[-1500:], r.stderr[-1500:]); die('could not build the review page')
        im['in_station'] = True; p.save(); n += 1
    rs = RS()
    if not n:
        os.makedirs(st, exist_ok=True)
        rs.copy_pages(st)   # 旧项目已有对比图时，也更新复查入口的交接页面。
    with rs.locked(st):
        _, s = rs.load(st)
        if not s.get('level') and p.d.get('level') in LEVELS: s['level'] = {'n': p.d['level'], 'name': LEVELS[p.d['level']]}; rs.jsave(rs.paths(st)[1], s)
    selected = reviewer(p)
    previous = jload(monitor.path(st),{}) or {}
    if not NEST[0] and any(i.get('in_station') for i in p.d['images']) and (n or previous.get('phase') not in ('review','audit','delivery')):
        phase(p,'review','ready','等你审片' if any(i.get('in_station') for i in p.d['images']) else '等待成片进入复查页')
    url = ensure_server(p, soft=bool(NEST[0])); rv = selected; guard(p, take)
    panel_note = station_panel.show(st,url) if not NEST[0] else ''
    if panel_note: say(panel_note)
    if rv and not NEST[0]: say(f'reviewer: {AG_NAME.get(rv, rv)} 的复核意见将出现在页面上' +
                               (' and, in auto mode, come back to you like a submission (wait returns)' if sstate(p).get('review_mode') == 'auto' else ', where the user accepts or rejects each one'))
    say(f'\nREVIEW STATION: {url}   ({n} page(s) built or refreshed; this address only works on this computer)')
    if not NEST[0] and first_handoff_due(p, sstate(p)):
        return nxt(f'{panel_note} 然后运行 {me} handoff {shell_arg(p.root)} 转交首轮复核。')
    nxt(f'{panel_note} 逐张审片，标通过或框出问题，看完点右上角提交。保持面板并运行：\n  {me} wait {shell_arg(p.root)}' + LONG)

def resume_operation(p):
    cmd=['python3',str(Path(HERE)/'dust.py')]
    for im in p.d['images']:
        tx=im.get('rebuild') or {}
        key=tx.get('key')
        if isinstance(key,list) and key and key[0]=='mark':
            return '续跑未完成的手动标记：'+shlex.join(cmd+['mark',p.root,im['name']]+list(map(str,key[1:6]))+['--note',key[6]])
    if p.d.get('active_feedback'):
        return '续跑已登记的返工：'+shlex.join(cmd+['rework',p.root])
    return ''

def cmd_wait(a):
    to = opt(a, '--timeout', '0'); take = flag(a, '--take-over'); p = P(a[0]); me = f'python3 {shell_arg(os.path.join(HERE, "dust.py"))}'
    if take: guard(p, True)
    if (executor(p) or reviewer(p)) and not detect_agent(): die(unidentified(executor(p), reviewer(p)))
    pend = [im for im in p.d['images'] if film_formats.pending_polarity(im)]
    if pend:
        # 待确认的正负片永远排在最前：开复查站、给出网址，阻塞等用户在①确认；确认之后才轮到补测 / 重新取样 / 处理。
        t0 = time.time(); url = ensure_server(p, samples=True)
        for im in pend: say(polarity_note(im))
        say(f'START PAGE: {url}  —— 请用户在①确认正负片：' + '、'.join(im['name'] for im in pend) + '（等待中）')
        while pend:
            if float(to) and time.time() - t0 > float(to):
                say('STATION_WAIT_TIMEOUT (the user has not confirmed the polarity yet)')
                nxt(polarity_next(p, pend, url) + LONG); sys.exit(2)
            time.sleep(2); p = P(p.root)
            pend = [im for im in p.d['images'] if film_formats.pending_polarity(im)]
        say('用户已在①确认正负片。')
        if p.d.get('sample_requested') and not any_built(p) and not (Path(p.root) / '示意' / 'sample.json').is_file():
            return nxt(f'{me} sample {shell_arg(p.root)}    （确认后生成本项目的选档示意）')
        if p.d.get('level') and any(not (os.path.exists(p.out(im)) and im.get('built_with')) for im in p.d['images']):
            return nxt(f'{me} run {shell_arg(p.root)}')
    state = sstate(p)
    page_start = state.get('started') and not any(im.get('built_with') for im in p.d['images']) and not p.d.get('page_start_synced')
    if not p.d.get('level') and not state.get('started') and not any_built(p):
        note = sample_note(p, None)
        if note: return nxt(note)
    if not p.d.get('level') or page_start:       # start page: wait for the user's level choice
        t0 = time.time(); ensure_server(p)
        while True:
            s = jload(os.path.join(p.station(), 'feedback', 'state.json'), {})
            if s.get('started') and s.get('level'): break
            if float(to) and time.time() - t0 > float(to): say('STATION_WAIT_TIMEOUT (the user has not pressed start yet)'); nxt('ask the user to pick a level and an agent on the start page, then run wait again.'); sys.exit(2)
            time.sleep(2)
        if handed_over(p, s): return
        p.d['page_start_synced'] = True
        p.d['level'] = int(s['level']['n']); per = []
        for im in p.d['images']:
            l = (s.get('images', {}).get(im['name']) or {}).get('level')
            if l and l != p.d['level']: im['level'] = int(l); per.append(f'{im["name"]} -> {l}')
        p.save()
        monitor.event(p.station(),f'已接到用户选择：{p.d["level"]} 档')
        say(f'USER CHOSE level {p.d["level"]} {LEVELS[p.d["level"]]}' + (' | per image: ' + ', '.join(per) if per else '')); return nxt(f'{me} run {shell_arg(p.root)}    (run it in the background if you can; when it is done: {me} review {shell_arg(p.root)})')
    if handed_over(p, sstate(p)): return
    resume=resume_operation(p)
    if resume: return nxt(resume)
    status, _ = handoff_info(p, sstate(p))
    if status: say(status)
    fails = pending_failures(p)
    if fails:
        say('上次返工没有做（做不到框外 0 改动，已自动放弃，成片仍是返工前的版本）：'+'；'.join(f'{n} {r["reason"]}' for n,r in fails.items()))
        say('如果还没告诉用户：'+failure_choices(list(fails),legacy_grain(p)))
    fb = merged_feedback(p)
    if open_rework(fb, p) and cleaned_rework(p, fb): return nxt(cleaned_rework(p, fb))
    if open_rework(fb, p):
        note_submission(p,fb)
        who = 'the reviewer (auto mode)' if fb.get('source') == 'auto' else 'the user' if is_user(fb) else 'the user and/or the reviewer'
        say(f'STATION_SUBMITTED by {who}, round {fb["round"]} (already waiting) | fix: {[i["image"] for i in fb["images"] if i["verdict"] == "fix"]} | findings: {len(fb.get("findings", []))} | not reviewed: {fb.get("not_reviewed")}\nFEEDBACK_FILE {fb["_file"]}')
        return nxt(f'{me} rework {shell_arg(p.root)}')
    done = [d.get('rev') for d in subs(p) if d.get('rev') and reworked(p, d)]
    if fb and failure_blocks(p, fb): done += [r for r in (fb.get('merged_revs') or [fb.get('rev')]) if isinstance(r, int)]
    if done:   # those submissions are dealt with: wait for a newer one
        ack = os.path.join(p.station(), 'feedback', 'ack.json')
        if (jload(ack, {}) or {}).get('rev', 0) < max(done): jsave(ack, {'rev': max(done), 'at': time.strftime('%Y-%m-%d %H:%M:%S')})
    if handed_over(p, jload(os.path.join(p.station(), 'feedback', 'state.json'), {})): return
    url = ensure_server(p); say('review station:', url); me_ag = detect_agent()
    previous = status
    def check_review(s):
        nonlocal previous
        status, action = handoff_info(p, s)
        if status and notice_key(status, '') != notice_key(previous or '', ''): say(status)     # 只是分钟数变了不算新状态
        previous = status
        if action:
            rs=RS()
            with rs.locked(p.station()):
                _,current=rs.load(p.station())
                h=current.get('handoff') or {}
                if h.get('session')!=(s.get('handoff') or {}).get('session'): return False
                notice=notice_key(status,action)
                if h.get('notified')!=notice:
                    h.update(notified=notice)
                    if not reviewer_alive(h.get('pid')): h['manual']=status
                    rs.jsave(rs.paths(p.station())[1],current)
                    nxt(action)
                    return True
        if first_handoff_due(p, s):
            nxt(f'{me} handoff {shell_arg(p.root)}'); return True
        if (last_submit(p, user=True) or {}).get('all_passed') and acceptance(p)[0]:
            nxt(f'{me} deliver {shell_arg(p.root)}'); return True
        return False
    try:
        if RS().wait(p.station(), float(to), me_ag, on_idle=check_review): return
    except SystemExit as e:
        if e.code == 3: return handed_over(p, sstate(p))
        s=sstate(p)
        if s.get('reviewer') and (any(audit_due(p,s)) or (s.get('audit') or {}).get('status')=='reviewing'):
            nxt(manual_activity(p,s) or f"本轮在等 {AG_NAME[s['reviewer']]} 的复核回执。{handoff_info(p,s)[0]} 也可在②更换或取消复核者。")
            raise
        nxt(f'nothing submitted yet. Ask the user to finish in the review station ({url}), then run wait again.'); raise
    fb = merged_feedback(p); lu = last_submit(p, user=True) or {}
    if fb or lu: note_submission(p,fb or lu)
    if open_rework(fb, p) and cleaned_rework(p, fb): nxt(cleaned_rework(p, fb))
    elif open_rework(fb, p): nxt(f'{me} rework {shell_arg(p.root)}' + (f'   (the user has not looked at {fb.get("not_reviewed")} yet: they stay for the next round)' if fb.get('not_reviewed') else ''))
    elif lu.get('all_passed') and acceptance(p)[0]: nxt(f'everything passed. {me} deliver {shell_arg(p.root)}')
    elif lu.get('all_passed') and first_handoff_due(p,sstate(p)): nxt(f'{me} handoff {shell_arg(p.root)}')
    elif lu.get('all_passed') and manual_activity(p,sstate(p)): nxt(manual_activity(p,sstate(p)))
    elif lu.get('all_passed'): nxt('the user passed everything, but: ' + '; '.join(acceptance(p)[1][:4]) + f'. Tell the user, then {me} wait {shell_arg(p.root)}')
    else: nxt(f'nothing to rework, but the user has not looked at: {lu.get("not_reviewed")}' + (f' ({lu.get("still_processing")} are still being processed)' if lu.get('still_processing') else '') + '. Ask them to finish those, then run wait again.')

def note_submission(p,fb):
    def append(data,now):
        key = sub_id(fb)
        if data.get('observed_submission')==key: return
        data['observed_submission']=key
        who='复核者' if fb.get('source')=='auto' else '审片'
        monitor.append_event(data,now,f"收到第 {fb.get('round')} 轮{who}提交，{len(fb.get('findings',[]))} 个标记")
    monitor.update(p.station(),append)


def handed_over(p, s):
    ex = (s or {}).get('executor'); me = detect_agent()
    if not ex or (me and ex == me): return False
    if not me: die(unidentified(ex, s.get('reviewer')))
    say(f'HANDED OVER: the user gave this job to {AG_NAME.get(ex, ex)} ({s.get("executor_at", "")}). You are {AG_NAME.get(me, me)}: stop working on this project.')
    nxt(f'tell the user (in their language) that the job is now {AG_NAME.get(ex, ex)}\'s: the review page shows the text to paste into {AG_NAME.get(ex, ex)}. Do not run any more commands for this project unless the user asks you to take it back (then add --take-over).')
    return True
def subs(p):
    """every submission, oldest first (the user's and, in auto mode, the reviewer's); older stations only have submit_round<N>.json"""
    out = []
    for f in sorted(glob.glob(os.path.join(p.station(), 'feedback', 'submits', 'rev*.json'))):
        d = jload(f) or {}; d['_file'] = f; out.append(d)
    if out: return out
    for f in sorted(glob.glob(os.path.join(p.station(), 'feedback', 'submit_round*.json')), key=lambda f: int(re.findall(r'round(\d+)', f)[-1]))[-1:]:
        d = jload(f) or {}; d['_file'] = f; out.append(d)
    return out
def is_user(d): return d.get('source', 'user') == 'user'
def last_submit(p, user=False):
    L = [d for d in subs(p) if is_user(d) or not user]; return L[-1] if L else None
def reworked(p, fb):
    v = p.d.get('reworked_rev')
    if fb.get('rev') and isinstance(v, int): return v >= fb['rev']
    return v == sub_id(fb) or (not fb.get('rev') and p.d.get('reworked_round') == fb.get('round') and p.d.get('reworked_at') == fb.get('submitted_at'))
def level_of(p, name):
    for im in p.d['images']:
        if im['name'] == name: return p.level(im)
    return None
def wants_fix(fb, p=None):
    """rework needed: an image marked fix, or (with p) an image the user asked to have at another level than its result"""
    if not fb: return False
    return any(i.get('verdict') == 'fix' or (p is not None and i.get('strength') and level_of(p, i['image']) not in (None, i['strength'])) for i in fb.get('images', []))
def merged_feedback(p):
    """everything submitted and not reworked yet, as ONE feedback file: the user's marks from their latest submission (it is a
    snapshot), plus every reviewer suggestion sent in any of them (the user's or the automatic ones) unless the user passed that
    image later. None when nothing is open."""
    L = [d for d in subs(p) if not reworked(p, d)]
    if not L: return None
    if len(L) == 1: return L[0]
    U = [d for d in L if is_user(d)]; U = U[-1] if U else None; uv = {i['image']: i for i in (U or {}).get('images', [])}
    imgs = {n: dict(i) for n, i in uv.items()}; finds = [f for f in (U or {}).get('findings', []) if not f.get('sug_id')]; seen = set()
    for d in L:
        for f in d.get('findings', []):
            sid = f.get('sug_id')
            if not sid or sid in seen: continue
            if U and d is not U and (d.get('rev') or 0) < (U.get('rev') or 0) and uv.get(f['image'], {}).get('verdict') == 'pass': continue
            seen.add(sid); finds.append(f)
            e = imgs.setdefault(f['image'], {'image': f['image'], 'verdict': 'fix', 'strength': next((i.get('strength') for i in d.get('images', []) if i['image'] == f['image']), None)}); e['verdict'] = 'fix'
    last = L[-1]; fb = {'reviewer': 'merged', 'source': 'merged', 'round': last.get('round'), 'rev': max((d.get('rev') or 0) for d in L), 'submitted_at': last.get('submitted_at'),
                        'images': list(imgs.values()), 'findings': finds, 'merged_revs': [d.get('rev') for d in L], 'not_reviewed': (U or {}).get('not_reviewed', []), 'all_passed': False}
    f = os.path.join(p.station(), 'feedback', 'merged', 'rev%03d.json' % fb['rev']); fb['_file'] = f; return fb
def sub_id(fb): return fb.get('rev') or f'{fb.get("round")}@{fb.get("submitted_at")}'   # older stations have no revision number

def cmd_rework(a):
    take = flag(a, '--take-over'); p = P(a[0]); guard(p, take); me = f'python3 {shell_arg(os.path.join(HERE, "dust.py"))}'
    if project_files.legacy_gray(p): die('请先运行 run 重建旧版灰度片，再重新审片提交。')
    if not subs(p): die('the user has not submitted anything yet')
    sync_workers(p)
    if any(isinstance((im.get('rebuild') or {}).get('key'),list) for im in p.d['images']): die(resume_operation(p))
    current=p.d.get('active_feedback')
    fb=jload(Path(p.root)/current) if current else merged_feedback(p)
    if not fb: die('没有待处理的返工提交。')
    if current: fb['_file']=str(Path(p.root)/current)
    if not current and not wants_fix(fb,p): die('当前提交没有返工要求。')
    for e in fb['images']: p.find(e['image'])     # 提交里有项目里没有的图名：照旧在这里报错
    todo=rework_targets(p,fb); todo+=[im for im in p.d['images'] if im.get('rebuild') and im not in todo]     # 本次真正要返工的图，加上续跑中的
    require_work_files(p, todo)
    require_polarity(p, todo)   # 只看本次返工的图，在改任何状态之前
    rnd=fb['round']; sid=sub_id(fb)
    rework_start=time.monotonic()
    if not current:
        folder=Path(p.root)/'返工'/f'第{rnd}轮'
        folder.mkdir(parents=True,exist_ok=True)
        record=folder/('提交_'+uuid.uuid4().hex+'.json')
        jsave(record,fb)
        p.d['active_feedback']=str(record.relative_to(p.root));p.save()
        fb['_file']=str(record)
    phase(p,'rework','rework',f'开始第 {rnd} 轮返工',active=True)
    ask=[];redo=[];lvl_notes=[];reports=[]
    for e in fb['images']:
        im=p.find(e['image'])
        local=not e.get('strength') or e['strength']==p.level(im)
        pending=im.get('rebuild')
        if not pending and e['verdict']!='fix' and local: continue
        F=[f for f in fb['findings'] if f['image']==im['name']]
        if not pending and not F and local:
            ask.append(im['name']);continue
        od=Path(p.root)/'返工'/f'第{rnd}轮'/im['name']
        if not pending and od.exists():
            od=od.parent/(im['name']+'_'+uuid.uuid4().hex[:12])
        tx=project_files.begin_rebuild(p,im,sid,od,local)
        od=Path(p.root)/tx['report']
        if not tx['planned']:
            if not tx['local']:
                old=p.level(im);im['level']=e['strength'];im['level_changed']=sid
                lvl_notes.append(f"{im['name']}: {old} -> {e['strength']}")
                if e['strength']>=2: im.pop('skip_cands',None)
            if F:
                prepare_marks(p,im,tx,fb['_file'],od)
                im['planned']=sid
            tx['planned']=True
            im.pop('built_with',None)
            p.save()
        redo.append((im['name'],str(od),bool(F)))
        if F: reports.append(str(od/'report.json'))
    failed=[]
    if redo:
        say('正在生成待核对的返工成片……')
        with nested(p):
            cmd_run([p.root]);p=P(p.root)
            # 证明确定不为 0 的图已自动放弃（事务已清，记在 rework_failed）
            failed=[name for name,_,_ in redo if not p.find(name).get('rebuild') and (p.d.get('rework_failed') or {}).get(name,{}).get('rev')==sid]
            waiting=[name for name,_,_ in redo if p.find(name).get('rebuild') and not p.find(name)['rebuild']['published']]
            if waiting:
                say('等待纹理区候选裁决：',waiting)
            elif len(failed)<len(redo):
                cmd_review([p.root])
        if waiting:
            return nxt(f'完成候选裁决后运行 {me} rework {shell_arg(p.root)}；then run rework again')
        p=P(p.root)
        for name,_,_ in redo:
            p.find(name).pop('rebuild',None)
        if failed:
            station_failures(p,failed)
            reports=[r for r in reports if (jload(r,{}) or {}).get('image') not in failed]
        if failed and len(failed)==len(redo):
            # 一张都没有发布：这份提交不算已返工，用户之后的新提交照常收下；status/wait 不再提示重跑同一条命令。
            p.d.pop('proof_failed',None); p.d.pop('active_feedback',None); p.save()
            phase(p,'review','ready','返工未发布：做不到框外 0 改动，等你决定')
            say('\n' + '=' * 70 + f'\nREWORK ROUND {rnd} NOT DONE: {"、".join(failed)} 做不到框外 0 改动，已自动放弃，成片仍是返工前的版本。')
            for n in failed: say(f'  {n}: {p.d["rework_failed"][n]["reason"]}，见 {p.d["rework_failed"][n]["report"]}')
            nxt(failure_choices(failed,legacy_grain(p))+f'\n然后运行 {me} wait {shell_arg(p.root)} 等用户重新提交。'+LONG)
            sys.exit(4)
    for name in list((p.d.get('rework_failed') or {})):
        if name not in failed and any(n==name for n,_,_ in redo): p.d['rework_failed'].pop(name)
    p.d.pop('proof_failed',None)
    p.d.pop('active_feedback',None)
    p.d['reworked_rev']=sid;p.d['reworked_round']=rnd
    receipts(p,reports,sid if isinstance(sid,int) else None)
    p.save()
    say('\n' + '=' * 70 + f'\nREWORK ROUND {rnd} DONE'); bad = []; manual = []
    for l in lvl_notes: say('  LEVEL:', l)
    for r in reports:
        d = jload(r); say(f'  {d["image"]}: ' + '; '.join(f'#{f["i"]} {f["action"]}' + (f' ({f.get("changed_px", 0)} px changed in the box)' if 'changed_px' in f else '') for f in d['findings'])); say('     views:', os.path.dirname(r))
        if d.get('outside_boxes_changed'): bad.append(f'{d["image"]}: {d["outside_boxes_changed"]} px outside the user\'s boxes were newly repaired or newly restored')
        if d.get('outside_boxes_redrawn'): say(f'     note: {d["outside_boxes_redrawn"]} already-repaired px outside the boxes were redrawn (same spots, recomputed grain); tell the user if it is many')
        manual += [f'{d["image"]} #{f["i"]} at ({f["x"]},{f["y"]}) {f["w"]}x{f["h"]} ({f["category"]}, note: {f.get("note") or "-"}): ' + ('NOTHING CHANGED in the box. ' if f.get('changed_px') == 0 and f['action'] not in ('skipped', 'needs_agent') else '') + f['detail']
                   for f in d['findings'] if f['action'] in ('skipped', 'needs_agent') or f.get('changed_px') == 0]
    if redo:
        timing(p,'rework',time.monotonic()-rework_start,[p.find(n) for n,_,_ in redo])
    for report in reports:
        result = jload(report,{})
        if 'outside_boxes_changed' in result:
            monitor.event(p.station(),f"{result['image']} · 返工第 {rnd} 轮：框外 {result['outside_boxes_changed']}/{result.get('outside_boxes_redrawn',0)}"+(LOSSY_NOTE if lossy_output(p.find(result['image'])) else ''))
    phase(p,'review','ready','返工结束，等你审片')
    if ask: say('  NO MARKS, ask the user what is wrong (do not guess):', ask)
    if bad: say('  ** PROOF FAILED **', bad); return nxt('do NOT show this round to the user: pixels outside their boxes changed. Find out why (rework.py, finalize.py), fix it, then run rework again.')
    if manual: say('  YOU must handle these by hand (or tell the user plainly they were not fixed and why):'); [say('   -', m) for m in manual]
    if failed:
        say(f'  ** {"、".join(failed)} 没有返工：做不到框外 0 改动，已自动放弃，成片仍是返工前的版本。')
        nxt(failure_choices(failed,legacy_grain(p))+'\n其余图：LOOK at every mark*.jpg in the views folders, tell the user what was done to each mark, then:\n  '
            f'{me} wait {shell_arg(p.root)}'+LONG)
        sys.exit(4)
    nxt('1) LOOK at every mark*.jpg in the views folders (top row: original | before rework | after rework; bottom row: the same with boosted contrast).\n'
        f'2) for each mark listed as "YOU must handle": decide what it needs and apply it with  {me} mark {shell_arg(p.root)} IMAGE X Y W H CATEGORY --note "..."'
        ' (categories as in the review page: leftover_dust, leftover_line, leftover_soft, bad_repair, false_removal, revert_prev); if you cannot fix it, say so plainly.\n'
        f'3) tell the user which images to look at again (flagged "已返工，请再看"; each old mark shows what was done) and what was done to each mark, then:\n  {me} wait {shell_arg(p.root)}' + LONG)

@contextlib.contextmanager
def nested(p):
    global NEST_OWNER
    previous=NEST_OWNER
    NEST_OWNER=(p.owner,p.generation)
    NEST[0]+=1
    try: yield
    finally:
        NEST[0]-=1
        NEST_OWNER=previous

MASK_FILES=['user_'+n for n in ('restore.npy','togen.npy','gen.npy','ghost.npy','masks.prev.npz','edits.json','edits.legacy.json')]
def prepare_marks(p,im,tx,feedback,report):
    # plan 会原地修改蒙版；中断重试须从本轮开始前的蒙版和撤销快照重新计算。
    wk=Path(p.wk(im))
    folder=(Path(p.root)/tx['baseline']).parent/'蒙版'
    files=MASK_FILES
    if not tx.get('mask_snapshot') and not im.get('stable_sources') and not any((wk/name).exists() for name in files):
        # 这张图还没有任何用户蒙版：旧成片在新旧取样规则下完全相同，可以从这一轮起改用稳定取样源。
        im['stable_sources']=True
    if not tx.get('mask_snapshot'):
        folder.mkdir(exist_ok=True)
        saved=[]
        for name in files:
            if (wk/name).is_file():
                shutil.copyfile(wk/name,folder/name);saved.append(name)
        tx['mask_snapshot']={'files':saved};p.save()
    else:
        for name in files:
            if name in tx['mask_snapshot']['files']: shutil.copyfile(folder/name,wk/name)
            elif (wk/name).exists(): (wk/name).unlink()
    project_files.claim(p, im)
    say(p.sh(im,'rework.py','plan',wk,feedback,im['name'],report,p.level(im)).strip())
    project_files.refresh(p, im, [n for n in files if n in project_files.CACHE_NAMES])

RESULT = {'added_to_mask': '✓ 已补修 {px} px', 'redo_other_method': '✓ 已换一种补法重修（{px} px 有变化）', 'undone': '↺ 已撤销这里的修补，恢复原图像素',
          'reverted': '↺ 已退回上一轮的样子', 'skipped': '⚠ 框里没找到明显亮于颗粒的痕迹，没有自动改；执行者会手工看', 'needs_agent': '✋ 执行者按你的说明手工处理'}
def receipts(p, reports, rev=None):
    """write what was done to each mark onto the user's (now previous-round) marks, so the review page shows it next to the mark;
    the reviewer's suggestions get the same, and suggestions this rework did not touch (the user passed their image later) are closed"""
    rs = RS(); st = p.station()
    with rs.locked(st):
        _, s = rs.load(st)
        if isinstance(rev, int):
            s['reworked_rev'] = rev
            done_imgs = {(jload(r) or {}).get('image') for r in reports}
            for n, x in s['images'].items():
                for g in x.get('sugs', []):
                    if g.get('state') == 'sent' and (g.get('sent_rev') or 0) <= rev and n not in done_imgs:
                        g.update(state='dropped', result='你后来把这张标了通过，这条没有返工')
        for r in reports:
            d = jload(r) or {}; ms = (s['images'].get(d.get('image')) or {}).get('marks', [])
            (s['images'].get(d.get('image')) or {}).pop('rework_failed', None)
            G = (s['images'].get(d.get('image')) or {}).get('sugs', [])
            for f in d.get('findings', []):
                px = f.get('changed_px', f.get('px', 0)); t = RESULT.get(f['action'], f['action']).format(px=px)
                if px == 0 and f['action'] in ('added_to_mask', 'redo_other_method', 'undone', 'reverted'): t = '— 这里没有变化（' + ('原本就没有修补' if f['action'] == 'undone' else '执行者会再看') + '）'
                same = lambda m: abs(m['x'] - f['x']) <= 2 and abs(m['y'] - f['y']) <= 2 and abs(m['w'] - f['w']) <= 2 and abs(m['h'] - f['h']) <= 2
                for m in ms:
                    if m.get('old') and same(m): m['result'] = t; break
                for g in G:
                    if g.get('state') == 'sent' and same(g):
                        manual = f['action'] in ('needs_agent', 'skipped')    # the executor still has to do it by hand (dust.py mark)
                        g.update(state='manual' if manual else 'done', result=t, action=f['action'], changed_px=px, reworked_at=time.strftime('%Y-%m-%d %H:%M:%S'))
                        if f.get('view_file'): g['view'] = f['view_file']
        rs.jsave(rs.paths(st)[1], s)

CATS = ('leftover_dust', 'leftover_line', 'leftover_soft', 'bad_repair', 'broken_structure', 'false_removal', 'revert_prev')
def cmd_mark(a):
    take = flag(a, '--take-over'); note = opt(a, '--note', ''); p = P(a[0]); guard(p, take); me = f'python3 {shell_arg(os.path.join(HERE, "dust.py"))}'
    if len(a) < 7 or a[6] not in CATS: die('usage: dust.py mark PROJECT IMAGE X Y W H CATEGORY [--note TEXT]; CATEGORY is one of ' + ', '.join(CATS))
    im = p.find(a[1]); x, y, w, h = (int(v) for v in a[2:6]); cat = a[6]
    if project_files.legacy_gray(p): die('请先运行 run 重建旧版灰度片，再重新审片提交。')
    require_work_files(p, [im])
    require_polarity(p, [im])     # 只看这张图，在改任何状态之前
    sync_workers(p)
    if p.d.get('active_feedback'): die('请先完成待办的用户返工。')
    key=['mark',x,y,w,h,cat,note]
    pending=im.get('rebuild')
    if pending and pending['key']!=key: die('还有一项手动返工待续跑：'+str(pending['key']))
    mark_start=time.monotonic()
    od=Path(p.root)/'返工'/'执行者'/(time.strftime('%Y%m%d-%H%M%S')+'_'+uuid.uuid4().hex[:8]+'_'+im['name'])
    tx=project_files.begin_rebuild(p,im,key,od,True)
    od=Path(p.root)/tx['report'];od.mkdir(parents=True,exist_ok=True)
    phase(p,'rework','rework','执行者按框返工 '+im['name'],active=True,image=im['name'])
    if not tx['planned']:
        fbf=od/'mark.json'
        jsave(fbf,{'reviewer':'agent','images':[{'image':im['name'],'verdict':'fix'}],
                   'findings':[dict(image=im['name'],x=x,y=y,w=w,h=h,category=cat,note=note)]})
        prepare_marks(p,im,tx,fbf,od)
        tx['planned']=True;im.pop('built_with',None);p.save()
    with nested(p):
        cmd_run([p.root]);p=P(p.root);im=p.find(a[1])
        abandoned=not im.get('rebuild')
        if not abandoned:
            if not im['rebuild']['published']: die('本轮未通过校验，按原 mark 命令继续。')
            cmd_review([p.root])
    if abandoned:
            # 框外证明确定不为 0，已自动放弃这次标记返工。（NEXT 在嵌套之外打印，否则会被吞掉）
            say(f'\nMARK NOT DONE {im["name"]}: 这个框做不到“框外一个像素都不动”，已自动放弃，成片仍是返工前的版本。报告：{od}')
            if legacy_grain(p):
                nxt('不要重跑同一条 mark，结果会一样。这是旧版本建的项目，颗粒按斑点编号取样，改动或撤销任何一处都会让框外已修的像素被重算，画大框也没用。'
                    '如果这是用户的标记，如实告诉用户没有做以及原因，让用户决定改判通过，或用原图另建项目重做。')
            else:
                nxt('不要重跑同一条 mark，结果会一样。可以把框画大到盖住整处修补（连同和它相连的斑点）再试；'
                    '如果这是用户的标记，如实告诉用户没有做以及原因，让用户决定画大框重新提交、改判通过或改成撤销整处修补。')
            sys.exit(4)
    p=P(p.root);im=p.find(a[1]);im.pop('rebuild',None);p.d.pop('proof_failed',None);p.save()
    d=jload(od/'report.json'); f=d['findings'][0]
    if f and f.get('action') not in ('needs_agent', 'skipped'):
        rs = RS(); st = p.station()
        with rs.locked(st):
            _, s = rs.load(st)
            for g in (s['images'].get(im['name']) or {}).get('sugs', []):
                if g.get('state') == 'manual' and rs.iou((x, y, w, h), (g['x'], g['y'], g['w'], g['h'])) > 0.2:
                    g.update(state='done', result='✋ 执行者手工处理：' + RESULT.get(f['action'], f['action']).format(px=f.get('changed_px', 0)), view=f.get('view_file'), reworked_at=time.strftime('%Y-%m-%d %H:%M:%S'))
            rs.jsave(rs.paths(st)[1], s)
    timing(p,'rework',time.monotonic()-mark_start,[im])
    monitor.event(p.station(),f"{im['name']} · 执行者返工，框外 {d.get('outside_boxes_changed','未核对')}/{d.get('outside_boxes_redrawn','未核对')}"+(LOSSY_NOTE if lossy_output(im) else ''))
    phase(p,'review','ready','按框返工结束，等你审片')
    say(f'\nMARK DONE {im["name"]}: {f.get("action")} ({f.get("changed_px", 0)} px changed in the box) | view: {f.get("view_file")}' + (f' | already-repaired px outside redrawn: {d["outside_boxes_redrawn"]}' if d.get('outside_boxes_redrawn') else ''))
    if d.get('outside_boxes_changed'): say('  ** PROOF FAILED **', d['outside_boxes_changed'], 'px outside the box were newly repaired or newly restored'); return nxt('find out why before showing anything to the user.')
    nxt(f'LOOK at {f.get("view_file")}. If it is right, tell the user what you did there; the image is flagged for them to look at again. Then: {me} wait {shell_arg(p.root)}')

def cmd_setlevel(a):
    take = flag(a, '--take-over'); p = P(a[0]); guard(p, take); n = int(a[1])
    if n not in LEVELS: die('level must be 1-4')
    targets = [p.find(a[2])] if len(a) > 2 else p.d['images']
    if len(a) > 2 and not p.d.get('level'):
        # 整批还没选档时单张设档，之后整批设档会清掉单张档位，run 也仍会说没选档：先整批，再单张改。
        me = f'python3 {shell_arg(os.path.join(HERE, "dust.py"))}'
        say(f'ERROR: 整批档位还没选，不能只给 {a[2]} 设档。先给整批选档，再单独改这一张。')
        nxt(f'{me} set-level {shell_arg(p.root)} N   （整批），然后 {me} set-level {shell_arg(p.root)} {n} {shell_arg(a[2])}')
        sys.exit(1)
    before = {im['code']: need_cands(p, im) for im in targets}; was = {im['code']: level_shape(p.d, im) for im in targets}
    if len(a) > 2: im = p.find(a[2]); im['level'] = n; (im.pop('skip_cands', None) if n >= 2 else None)
    else:
        p.d['level'] = n
        for im in p.d['images']: im.pop('level', None); (im.pop('skip_cands', None) if n >= 2 else None)
    # 到这里还只改了内存里的记录，拒绝时什么都没存
    refuse_relevel(p, [im for im in targets if level_shape(p.d, im) != was[im['code']]], stale_builds(targets, before, lambda im: need_cands(p, im)), f'换到 {n} 档', n)
    drop_stale_builds(targets, before, lambda im: need_cands(p, im))
    if len(a)==2:
        with RS().locked(p.station()):
            _,s=RS().load(p.station()); s['level']=dict(n=n,name=LEVELS[n]); RS().jsave(RS().paths(p.station())[1],s)
    p.save(); monitor.event(p.station(),f'执行者设置 {n} 档'); say('level set to', n, LEVELS[n], 'for', a[2] if len(a) > 2 else 'the whole batch'); nxt(f'python3 {shell_arg(os.path.join(HERE, "dust.py"))} run {shell_arg(p.root)}')

def acceptance(p):
    """(ok, problems, submission): every image of the project passed in the user's latest SUBMISSION (not a draft click), for the
    version that is in 成片/ now (a pass given before a rebuild does not count)."""
    fb = last_submit(p, user=True); b = jload(os.path.join(p.station(), 'batch.json'), {'images': []}); ent = {i['name']: i for i in b['images']}; probs = []
    if not fb: return False, ['the user has not submitted anything in the review station yet'], None
    for old in project_files.legacy_gray(p): probs.append(old['name']+': 旧版灰度片须先运行 run 重建，重新审片后交付。')
    v = {i['image']: i.get('verdict') for i in fb.get('images', [])}; rev = fb.get('rev') or 0
    for im in p.d['images']:
        n = im['name']; e = ent.get(n)
        if not (os.path.exists(p.out(im)) and im.get('built_with')): probs.append(f'{n}: not finished'); continue
        if not e or e.get('pending') or not im.get('in_station'): probs.append(f'{n}: not in the review station yet'); continue
        if v.get(n) != 'pass': probs.append(f'{n}: the user\'s latest submission says ' + {'fix': 'rework'}.get(v.get(n), 'not reviewed')); continue
        if (rev and e.get('rev_at_build', 0) >= rev) or (not rev and (e.get('built') or '') > (fb.get('submitted_at') or '')): probs.append(f'{n}: rebuilt after the user passed it, so they must look again')
    s = sstate(p)
    if s.get('dirty'): probs.append('the user changed verdicts or marks after the last submission and has not submitted again')
    if p.d.get('active_feedback') or any(im.get('rebuild') for im in p.d['images']): probs.append('尚有返工等待证明和发布。')
    if open_rework(merged_feedback(p), p): probs.append('a submission (the user\'s or the reviewer\'s in auto mode) is waiting for rework')
    for n in pending_failures(p): probs.append(f'{n}: 上次返工做不到框外 0 改动，已自动放弃，等用户重新提交（画大框）或改判通过')
    if p.d.get('proof_failed'): probs.append('上次候选未通过返工证明：'+'，'.join(f'{k} {v}' for k,v in p.d['proof_failed'].items()))
    for i in (fb or {}).get('images', []):
        if i.get('strength') and level_of(p, i['image']) not in (None, i['strength']): probs.append(f'{i["image"]}: the user asked for level {i["strength"]}, the result is level {level_of(p, i["image"])} (rework rebuilds it)')
    G = [g for im in s.get('images', {}).values() for g in im.get('sugs', [])]
    late = [g for g in G if g.get('state') == 'open' and not g.get('decision') and g.get('at', '') > (fb.get('submitted_at') or '')]
    if late: probs.append(f'the reviewer made {len(late)} suggestion(s) after the user\'s last submission; the user has not decided on them')
    if any(g.get('state') == 'open' and g.get('decision') == 'accept' for g in G): probs.append('the user accepted reviewer suggestions that are not submitted yet')
    if s.get('reviewer') and (s.get('audit') or {}).get('status') == 'reviewing': probs.append(f'the reviewer ({AG_NAME.get(s.get("reviewer"), s.get("reviewer"))}) is still checking (round {(s.get("audit") or {}).get("round")})')
    if s.get('reviewer') and any(audit_due(p, s)):
        probs.append('首轮复核或返工复验仍待完成；可在②取消复核，或全部通过时明确选择结束复核。')
    return not probs, probs, fb

def cmd_status(a):
    take = flag(a, '--take-over'); p = P(a[0])
    if take: guard(p, True)
    p = P(a[0]); me = f'python3 {shell_arg(os.path.join(HERE, "dust.py"))}'; st = jload(os.path.join(p.station(), 'feedback', 'state.json'), {}); L = p.d.get('level')
    ex = st.get('executor'); my = detect_agent()
    say(f'PROJECT {p.root} | level ' + (f'{L} {LEVELS[L]}' if L else 'not chosen yet') + f' | review round {st.get("round", "-")}' + (f' | done by: {AG_NAME.get(ex, ex)} (chosen by the user)' if ex else ''))
    snapshot = monitor.view(p.station(),st) or {}
    if snapshot.get('phase'):
        say('进度：',snapshot.get('detail'),snapshot.get('alert') or '')
    if my and st.get('reviewer') == my and ex and ex != my:     # this agent is the reviewer, not the executor
        A = st.get('audit') or {}
        say(f'you ({AG_NAME.get(my, my)}) are the REVIEWER here: you find problems, the executor ({AG_NAME.get(ex, ex)}) changes the pixels. Review round {A.get("round", 0)}: {A.get("status", "idle")}')
        return nxt(f'{me} audit {shell_arg(p.root)}   (waits until there is something to check, then prints what to look at and how to report)' + LONG)
    if ex and my and ex != my: return handed_over(p, st)
    pend = [im for im in p.d['images'] if film_formats.pending_polarity(im)]
    if pend:      # 待确认的正负片永远排在最前
        for im in pend: say(polarity_note(im))
        url = station_url(p); say('start page:', url or 'not running (wait 会启动它)')
        return nxt(polarity_next(p, pend, url))
    if legacy_polarity(p): say('  （上面这件事请原样转告用户。）')
    for n, r in (p.d.get('abandon_mismatch') or {}).items():
        say(f'  ⚠ {n}：放弃返工后按还原的蒙版重新生成的成片与已发布成片不一致（{r.get("at")}，见 {r.get("report")}），已发布成片未动；先查明原因再继续这张图。')
    resume=resume_operation(p)
    if resume: return nxt(resume)
    if (p.d.get('sample_requested') and not any_built(p)
            and not (Path(p.root) / '示意' / 'sample.json').is_file()):
        return nxt(f'{me} sample {shell_arg(p.root)}    （生成或继续本项目的选档示意）')
    if not any_built(p):
        note = sample_note(p, L)
        if note: return nxt(note)
    if L and st.get('started') and not p.d.get('page_start_synced') and not any(im.get('built_with') for im in p.d['images']):
        return nxt(f'页面已点开始，先同步所选档位：{me} wait {shell_arg(p.root)}')
    if L and project_files.legacy_gray(p): return nxt(f'旧版灰度成片需重建：{me} run {shell_arg(p.root)}')
    if not L:
        say('start page:', station_url(p) or 'not running'); sl = (st.get('level') or {}).get('n') if isinstance(st.get('level'), dict) else st.get('level')
        if st.get('started') and sl: return nxt(f'the user already chose level {sl} and started on the page: {me} wait {shell_arg(p.root)}   (returns at once with their choice), then follow its NEXT')
        return nxt(f'the user picks the level on the start page: {me} wait {shell_arg(p.root)}   (it reopens the page if needed; show the address to the user)')
    todo = None
    for im in p.d['images']:
        v = (st.get('images', {}).get(im['name']) or {}).get('verdict'); fin = os.path.exists(p.out(im)) and im.get('built_with')
        s = 'in the station, current mark: ' + {'pass': 'pass', 'fix': 'rework'}.get(v, 'not reviewed yet') if fin and im.get('in_station') else ('finished, not in the station yet' if fin else ('waiting for candidate verdicts' if os.path.exists(os.path.join(p.wk(im), 'review.pkl')) and need_cands(p, im) else 'not processed yet'))
        say(f'  {im["code"]} {im["name"]} (level {p.level(im)}): {s}')
        todo = todo or (None if fin else 'run')
    url = station_url(p); say('review station:', url or 'not running'); fb = last_submit(p); mf = merged_feedback(p)
    if fb: say(f'last submission: round {fb.get("round")}, {fb.get("submitted_at")}, ' + ('by the reviewer (auto mode)' if fb.get('source') == 'auto' else 'by the user') + ', rework ' + ('pending' if wants_fix(mf) else 'done' if reworked(p, fb) else 'not needed'))
    if st.get('reviewer'):
        A = st.get('audit') or {}; G = [g for x in st.get('images', {}).values() for g in x.get('sugs', [])]
        say(f'reviewer: {AG_NAME.get(st["reviewer"], st["reviewer"])} ({"the user decides each suggestion" if st.get("review_mode", "ask") == "ask" else "auto: the executor follows the reviewer"}) | review round {A.get("round", 0)} {A.get("status", "idle")}'
            f' | suggestions {len(G)}: undecided {sum(g.get("state") == "open" and not g.get("decision") for g in G)}, sent {sum(g.get("state") == "sent" for g in G)}, reworked {sum(g.get("state") == "done" for g in G)}')
    status, action = handoff_info(p, st)
    if status: say(status)
    ok, probs, _ = acceptance(p)
    fails = pending_failures(p)
    for n, r in fails.items(): say(f'  {n}: 上次返工没有做（{r["reason"]}，做不到框外 0 改动），成片仍是返工前的版本，等用户决定')
    if open_rework(mf, p) and cleaned_rework(p, mf): nxt(cleaned_rework(p, mf))
    elif open_rework(mf, p): nxt(f'{me} rework {shell_arg(p.root)}   (' + ('the reviewer\'s findings, auto mode' if mf.get('source') == 'auto' else f'asked for in round {mf["round"]}') + ')')
    elif todo: nxt(f'{me} run {shell_arg(p.root)}')
    elif not all(i.get('in_station') for i in p.d['images']): nxt(f'{me} review {shell_arg(p.root)}')
    elif fails: nxt(failure_choices(list(fails),legacy_grain(p))+f'\n告诉用户后运行 {me} wait {shell_arg(p.root)} 等用户重新提交。')
    elif manual_activity(p,st): nxt(manual_activity(p,st))
    elif action: nxt(action)
    elif first_handoff_due(p, st): nxt(f'{me} handoff {shell_arg(p.root)}')
    elif ok and snapshot.get('stage')=='delivered':
        nxt(f'已交付。成片与最终文件名见「{p.root}/交付说明.md」。')
    elif ok: nxt(f'{me} deliver {shell_arg(p.root)}')
    elif not url: nxt(f'{me} review {shell_arg(p.root)}   (the review station is not running: this reopens it)')
    else: nxt(f'{me} wait {shell_arg(p.root)}   (still open: ' + '; '.join(probs[:4]) + ')')

def cmd_deliver(a):
    clean = flag(a, '--clean'); partial = flag(a, '--partial'); take = flag(a, '--take-over'); p = P(a[0]); guard(p, take); me = f'python3 {shell_arg(os.path.join(HERE, "dust.py"))}'
    ok, probs, fb = acceptance(p)
    if not ok and not partial:
        say('NOT ACCEPTED YET - the hand-over needs the user\'s submitted pass for every image:'); [say('  -', x) for x in probs]
        nxt(f'{me} status {shell_arg(p.root)} says what to do. (To hand over only what is accepted so far, with the rest listed as open: {me} deliver {shell_arg(p.root)} --partial)'); sys.exit(2)
    if clean and not ok: die('--clean refused: not everything is accepted yet (the work files are needed for rework)')
    v = {i['image']: i.get('verdict') for i in (fb or {}).get('images', [])}
    if ok: phase(p,'delivery','delivering','正在整理交付成片',active=True)
    accepted = {i['name'] for i in p.d['images'] if v.get(i['name'])=='pass' and
                not any(msg.startswith(i['name']+':') for msg in probs) and i.get('built_with')}
    if partial and (p.d.get('active_feedback') or any(im.get('rebuild') for im in p.d['images']) or p.d.get('proof_failed') or sstate(p).get('dirty')): accepted = set()
    unreviewed = unreviewed_images(p, sstate(p))
    if partial and unreviewed & accepted:
        # 与正式交付同一条规则：选了复核者，复核者没看过这一版（或返工后还没复验）的图不交出。
        say('这些图复核者还没看过当前这一版，本次不交出：' + '、'.join(sorted(unreviewed & accepted)))
        accepted -= unreviewed
    output_names.commit(p,accepted)
    L = ['# 除尘交付说明', '', f'- 项目：{p.root}', f'- 日期：{time.strftime("%Y-%m-%d %H:%M")}', f'- 强度档位：{p.d["level"]} {LEVELS[p.d["level"]]}',
         f'- 用户验收：第 {fb.get("round") if fb else 0} 轮提交（{fb.get("submitted_at") if fb else "-"}）' + ('，全部通过' if ok else ''), '',
         '| 图片 | 档位 | 用户结论（以正式提交为准） | 改动像素 | 修补处数 | 遮罩外改动 | 写出校验 |', '|---|---|---|---|---|---|---|']
    for im in p.d['images']:
        s = im.get('stats', ''); g = lambda r: (re.findall(r, s) or ['?'])[0]
        cells = [im['name'], str(p.level(im)), {'pass': '通过', 'fix': '要求返修'}.get(v.get(im['name']), '未看'), g(r'changed px (\d+ \([\d.]+%\))'), g(r'repaired spots ~ (\d+)'), g(r'outside masks (\d+)'), '一致' if 'verified identical: True' in s else '?']
        if im.get('encoding_master') and lossy_output(im):
            cells[3]+='（编码前母版）'; cells[5]+='（编码前母版）'
            cells[-1]=('编码前母版一致' if cells[-1]=='一致' else cells[-1])+'；交付文件已再压缩，整幅有细微改变'
        L.append('| ' + ' | '.join(cells) + ' |')
    L.extend(['','| 输入 | 正负片 | 成片 | 格式选择 |','|---|---|---|---|'])
    for im in p.d['images']:
        ext=Path(output_names.current(im)).suffix.lower()
        kind=im.get('input_format','TIFF')
        reason=('线性 16 位相机解码' if kind.lower() in film_formats.RAW else
                ('用户选择再次有损编码，逐位证明针对编码前' if ext[1:] in film_formats.LOSSY else '避免再次有损压缩') if kind.lower() in film_formats.LOSSY else '保留原格式与原位深')
        if im.get('pages',1)>1: reason+='；仅第一页'
        L.append('| '+ ' | '.join([im['name']+' ('+kind+')',('负片' if im.get('polarity')=='negative' else '正片')+('（旧版自动判断，从未经你确认）' if film_formats.legacy_negative(im) else ''),ext[1:].upper(),reason])+' |')
    legacy=[im['name'] for im in p.d['images'] if film_formats.legacy_negative(im)]
    if legacy: L.extend(['',f'**⚠ {"、".join(legacy)} 按旧版自动判断的负片处理，从未经你确认；如果它其实是正片，请用原图另建项目。**'])
    s = sstate(p); G = [g for im in s.get('images', {}).values() for g in im.get('sugs', [])]
    if s.get('reviewer'):
        rc = [g for g in G if g.get('recheck')]; L.insert(6, f'- 复核者：{AG_NAME.get(s["reviewer"], s["reviewer"])}（' + ('你逐条决定' if s.get('review_mode', 'ask') == 'ask' else '执行者全听复核者的') + f'），{(s.get("audit") or {}).get("round", 0)} 轮，'
                 f'建议 {len(G)} 条：采纳 {sum(g.get("decision") == "accept" for g in G)}（其中自动 {sum(g.get("decided_by") == "auto" for g in G)}）、不采纳 {sum(g.get("decision") == "reject" for g in G)}、'
                 f'未决定 {sum(g.get("state") == "open" and not g.get("decision") for g in G)}；复验 {len(rc)} 条：已解决 {sum(g["recheck"]["verdict"] == "fixed" for g in rc)}')
    if (fb or {}).get('skipped_reviewer'):
        L.insert(6,'- 用户在本次正式提交时明确结束复核：'+AG_NAME.get(fb['skipped_reviewer'],fb['skipped_reviewer']))
    if not ok: L[6:6] = ['- **未验收完（部分交付）：**'] + [f'  - {x}' for x in probs] + (
        [f'  - 复核者还没看过当前这一版、本次未交出：{"、".join(sorted(unreviewed))}'] if unreviewed else [])
    lossy=[im['name'] for im in p.d['images'] if lossy_output(im)]
    L += ['', '本次交付的成片文件：', *['- 成片/' + output_names.current(im) for im in p.d['images'] if im['name'] in accepted], '遮罩外按原始解码样本核对。' +
          (f'注意：{"、".join(lossy)} 按用户选择再压缩为原格式，交付文件整幅都有细微改变（压缩误差），上表的改动像素、遮罩外 0 和逐位一致都只针对再压缩之前的编码前母版。' if lossy else ''), '无损图像保留原有分辨率与 ICC。TIFF 携带可用的 XMP、IPTC、厂商、机型、时间、作者标签；相机 RAW 按解码器提供的标签登记。', '在正片或检测用正像上判断亮痕；负片原样上的灰尘是暗点。', '',
          '## 执行者补充（请如实填写后再交给用户）', '', '- 我自己在 1:1 下实际看过的位置数：', '- 模型复核员的结论（3 档起）：', '- 没处理、或处理了但不理想的地方：', '- 待用户裁决的：']
    f = os.path.join(p.root, '交付说明.md')
    if os.path.exists(f) and '## 执行者补充' in open(f, encoding='utf-8').read():   # keep what the agent already filled in
        old = open(f, encoding='utf-8').read().split('## 执行者补充', 1)[1]; L = L[:L.index('## 执行者补充（请如实填写后再交给用户）')] + ['## 执行者补充' + old.rstrip('\n')]
    RS().write_text(f,'\n'.join(L)+'\n'); say('written', f)
    if ok: phase(p,'delivery','delivered','已交付')
    else: monitor.event(p.station(),'已写部分交付说明，仍有待验收项目')
    if clean:
        masks={im['code']:[n for n in MASK_FILES if os.path.exists(os.path.join(p.wk(im),n))] for im in p.d['images']}
        count,freed,kept=project_files.clean(p)
        for im in p.d['images']:
            # 记下被清掉的用户蒙版：之后重建或返工都会丢掉用户之前的返工，所以一律拒绝
            lost=[n for n in masks[im['code']] if not os.path.exists(os.path.join(p.wk(im),n))]
            if lost: im['cleaned_masks']=sorted(set(lost)|set(im.get('cleaned_masks') or []))
        # clean_logged：从第一次清理起就记下了删掉的用户蒙版（旧版本清理不记，那样的项目不能从头重建，见 missing_work_files）
        p.d['clean_logged']=bool(p.d.get('clean_logged') or not p.d.get('cleaned'))
        p.d['cleaned']=time.strftime('%Y-%m-%d %H:%M'); p.save()     # 之后 mark / rework 会明确说明不能再返工
        size=lambda n: f'{n/1e9:.2f} GB' if n>=1e8 else f'{n/1e6:.1f} MB'
        say(f'已按生成记录清理 {count} 份中间文件，释放约 {size(freed)}。')
        if kept:
            say(f'没有删除的文件 {len(kept)} 份，共约 {size(sum(k[1] for k in kept))}：')
            groups={}
            for key,n,reason in kept: groups.setdefault(reason,[]).append((key,n))
            for reason,rows in groups.items():
                say(f'  - {reason}：{len(rows)} 份，约 {size(sum(n for _,n in rows))}')
                for key,n in sorted(rows,key=lambda r:-r[1])[:6]: say(f'      {key}（{size(n)}）')
                if len(rows)>6: say(f'      …… 另有 {len(rows)-6} 份')
            say('  这些文件要删请由用户自己确认后手动处理；原图和成片不在其中。')
    nxt('fill in the "执行者补充" part of 交付说明.md honestly, then give the user: the folder 成片/, the note' + ('' if ok else ', and say plainly which images are not accepted yet') + (', and (if not cleaned) the offer to delete the work files with: deliver --clean' if ok and not clean else ''))

def unreviewed_images(p, s):
    """选了复核者、且用户没有明确结束复核时：复核者没看过当前成片（或返工后待复验、本轮正在看）的图。"""
    if not s.get('reviewer'): return set()
    full, re_ = audit_due(p, s); names = set(full)
    for sid in re_:
        n, _ = RS().find_sug(s, sid)
        if n: names.add(n)
    a = s.get('audit') or {}
    if a.get('status') == 'reviewing':
        names |= set(a.get('images') or [])
        for sid in a.get('rechecks') or []:
            n, _ = RS().find_sug(s, sid)
            if n: names.add(n)
    return names

RV_BUDGET = scan_plan.AUDIT_BUDGET   # per image: largest repairs to show, 1:1 tiles to show
def audit_due(p, s):
    """what the reviewer has to look at now: images never checked at their current level, and its reworked suggestions"""
    b = jload(os.path.join(p.station(), 'batch.json'), {'images': []}); ents = {e['name'] for e in b['images'] if not e.get('pending')}; full = []; re_ = []
    fl = (s.get('audit') or {}).get('full', {}); seen = (s.get('audit') or {}).get('bases', {})
    for im in p.d['images']:
        n = im['name']
        if n not in ents or not im.get('in_station') or not (os.path.exists(p.out(im)) and im.get('built_with')): continue
        # 档位相同但成片整张重建过（基准摘要不同）也要重看：复核记账对应实际成片，而不是只看档位。
        if fl.get(n) != p.level(im) or (n in seen and im.get('review_base') and seen[n] != im['review_base']): full.append(n)
        re_ += [g['id'] for g in (s.get('images', {}).get(n) or {}).get('sugs', []) if g.get('state') == 'done' and not g.get('recheck')]
    return full, re_
def cmd_audit(a):
    to = float(opt(a, '--timeout', '0')); take = flag(a, '--take-over'); claim = flag(a, '--claim'); cm = opt(a, '--mode', 'ask'); low = flag(a, '--auto-low'); t0 = time.time()
    if not os.path.exists(os.path.join(os.path.abspath(a[0]), 'project.json')):
        say(f'the project {os.path.abspath(a[0])} does not exist yet: waiting for the executor to create it ...')
        while not os.path.exists(os.path.join(os.path.abspath(a[0]), 'project.json')):
            if to and time.time() - t0 > to: say('AUDIT_WAIT_TIMEOUT'); nxt(f'the executor has not created the project yet. Tell the user; run the same command again later.'); sys.exit(2)
            time.sleep(3)
    p = P(a[0]); me = guard_reviewer(p, take, (cm, low) if claim else None); rs = RS(); st = p.station()
    global CURRENT_STATION
    CURRENT_STATION=st
    monitor.reviewer(st,me,'等待')
    # 手动转贴后接管已有说明；结束对旧后台进程的告警。
    if not os.environ.get('DUST_REVIEW_SESSION'):
        with rs.locked(st):
            _, s = rs.load(st)
            rs.check_reviewer(s, me)
            h = s.get('handoff') or {}
            if not reviewer_alive(h.get('pid')):
                note = Path(p.root, '复核', '交回执行者.md')
                if note.exists(): note.rename(note.with_name(f'交回执行者_{time.time_ns()}.md'))
                h.pop('manual', None)
                h.pop('pid', None)
                h.update(agent=me, manual_active=True,last_activity=rs.now())
                s['handoff'] = h
                rs.jsave(rs.paths(st)[1], s)
    D = f'python3 {shell_arg(os.path.join(HERE, "dust.py"))}'; ensure_server(p, soft=True); said = False
    while True:
        p = P(a[0]); s = sstate(p); rv = s.get('reviewer'); A = s.get('audit') or {}
        session = os.environ.get('DUST_REVIEW_SESSION')
        if not rv or (me and rv != me) or (session and session != (s.get('handoff') or {}).get('session')):
            say('REVIEWER CHANGED: the user ' + (f'now wants {AG_NAME.get(rv, rv)} to review this project.' if rv else 'removed the reviewer from this project.'))
            return nxt('tell the user (in their language) that you stop reviewing this project. Do not run more commands for it unless the user asks you to (then add --take-over).')
        if A.get('status') == 'reviewing': full, re_ = A.get('images', []), A.get('rechecks', []); break
        full, re_ = audit_due(p, s)
        if full or re_: break
        ok, _, _ = acceptance(p)
        if ok and os.path.exists(os.path.join(p.root, '交付说明.md')): say('ALL ACCEPTED: the user passed every image and the job is delivered; nothing more to check.'); return nxt('tell the user you are done as the reviewer.')
        if not said: say('nothing to check yet (the executor has not finished, or nothing changed since your last round): waiting ...'); said = True
        if to and time.time() - t0 > to:
            say('AUDIT_WAIT_TIMEOUT'); nxt(f'nothing to check yet. Tell the user you are waiting for the executor; run {D} audit {shell_arg(p.root)} again later (or when the user says so).'); sys.exit(2)
        time.sleep(3)
    levels = {n: p.level(p.find(n)) for n in full}
    bases = {n: p.find(n).get('review_base') for n in full if p.find(n).get('review_base')}
    rnd, new = rs.audit_start(st, me, full, levels, re_, bases); s = sstate(p)
    action = '复验中' if re_ else '看检查图'
    snap = jload(monitor.path(st),{}) or {}
    if snap.get('phase') not in ('rework','delivery') and not snap.get('active'):
        phase(p,'audit','auditing','复核者'+action)
    monitor.reviewer(st,me,action,f'复核第 {rnd} 轮 · '+action)
    root = os.path.join(p.root, '复核', f'第{rnd}轮'); os.makedirs(root, exist_ok=True)
    mode = s.get('review_mode', 'ask'); ex = s.get('executor')
    say(f'REVIEW ROUND {rnd}' + ('' if new else ' (still open: you have not closed it yet)') + f' | project {p.root}\nyou are the REVIEWER ({AG_NAME.get(me, me or "?")}): find problems, never change pixels or project files. '
        f'Executor: {AG_NAME.get(ex, ex)}. Your findings ' + ('go to the user, who accepts or rejects each one.' if mode == 'ask' else 'go straight to the executor (the user chose "the executor follows the reviewer"), so be sure: report low-confidence ones as low.'))
    say(f'rules for what is dust and what is real detail: {os.path.join(HERE, "..", "references", "criteria.md")} (read it once). Dark marks are out of scope. Coordinates are full-image pixels.')
    if full: say('\nCHECK SHEETS (look at every one at full size):')
    for n in full:
        im = p.find(n); od = os.path.join(root, n); R, T = RV_BUDGET.get(p.level(im), (24, 16))
        if not os.path.exists(os.path.join(od, 'index.json')): p.sh(im, 'audit_pack.py', p.wk(im), od, n, '--regions', R, '--tiles', T)
        ix = jload(os.path.join(od, 'index.json'), {})
        say(f'  {im["code"]} {n} (level {p.level(im)}, {ix.get("width")}x{ix.get("height")}): {od}\n'
            f'    修补检查_*.jpg: the {ix.get("regions_packed")} largest of {ix.get("regions_total")} repairs (original | result | result x4): real detail removed? -> false_removal; a visible patch, seam or smear? -> bad_repair; a line broken or bent? -> broken_structure\n'
            f'    搜查_*.jpg: {ix.get("tiles_packed")} of {ix.get("tiles_total")} 1:1 tiles of the result, the most bright specks first (plain on top, x4 below): dust or hair left? -> leftover_dust / leftover_line / leftover_soft. '
            f'Bright points that are real (glints, lamps, stars, highlights) are NOT findings. The tiles not shown are listed in index.json')
    if re_:
        say('\nRE-CHECKS (the executor reworked these suggestions of yours; look at each picture: top row original | before | after, bottom row the same x4):')
        for sid in re_:
            n, g = rs.find_sug(s, sid)
            if g: say(f'  {sid}  {n} ({g["x"]},{g["y"]}) {g["w"]}x{g["h"]} {g["category"]}: {g.get("result", "")}  view: {g.get("view", "(none)")}')
    jf = os.path.join(root, 'findings.json')
    say(f'\nHOW TO REPORT: write one JSON file, e.g. {jf}:\n'
        '  {"findings": [{"image": "<name>", "x": 2190, "y": 1300, "w": 24, "h": 24, "category": "leftover_dust", "confidence": "high", "note": "neutral white speck, 1 px edge"}],\n'
        '   "rechecks": [{"id": "R1-2", "verdict": "fixed", "note": ""}],\n'
        '   "verdicts": {"<name>": "pass or fix"}, "summary": "one line", "done": true}\n'
        '  categories: leftover_dust, leftover_line, leftover_soft, bad_repair, broken_structure, false_removal, revert_prev, other; confidence: high, medium, low; recheck verdict: fixed, not_fixed, worse\n'
        f'  then: {D} suggest {shell_arg(p.root)} --file {shell_arg(jf)}\n'
        f'  (one at a time instead: {D} suggest {shell_arg(p.root)} IMAGE X Y W H CATEGORY --confidence high --note "..."; {D} suggest {shell_arg(p.root)} --recheck ID fixed; close with {D} suggest {shell_arg(p.root)} --done --summary "...")')
    nxt(f'look at every sheet and re-check picture above, report as shown (with "done": true when you have looked at everything), then run {D} audit {shell_arg(p.root)} again: it waits for the next thing to check.' + LONG)
def cmd_suggest(a):
    take = flag(a, '--take-over'); f = opt(a, '--file'); rid = opt(a, '--recheck'); done = flag(a, '--done'); summary = opt(a, '--summary', ''); conf = opt(a, '--confidence', 'medium'); note = opt(a, '--note', '')
    p = P(a[0]); me = guard_reviewer(p, take); rs = RS(); st = p.station(); D = f'python3 {shell_arg(os.path.join(HERE, "dust.py"))}'; items = []; rech = []; verdicts = {}
    if (sstate(p).get('audit') or {}).get('status') != 'reviewing': die(f'no review round is open: run {D} audit {shell_arg(p.root)} first (it prints what to check and opens the round)')
    if f:
        d = jload(f)
        if not isinstance(d, dict): die(f'cannot read {f} (it must be a JSON object, see the format that dust.py audit printed)')
        items = list(d.get('findings') or []); rech = list(d.get('rechecks') or []); summary = summary or d.get('summary', ''); done = done or bool(d.get('done'))
        verdicts = d.get('verdicts') if isinstance(d.get('verdicts'), dict) else {i.get('image'): i.get('verdict') for i in d.get('images', []) if isinstance(i, dict)}
    elif rid: rech = [{'id': rid, 'verdict': a[1] if len(a) > 1 else None, 'note': note}]
    elif len(a) >= 7: items = [{'image': a[1], 'x': a[2], 'y': a[3], 'w': a[4], 'h': a[5], 'category': a[6], 'confidence': conf, 'note': note}]
    elif not done: die('usage: dust.py suggest PROJECT --file F.json | IMAGE X Y W H CATEGORY [--confidence c] [--note t] | --recheck ID fixed|not_fixed|worse | --done')
    names = {im['name']: im['name'] for im in p.d['images']}
    for im in p.d['images']: names.setdefault(im['code'], im['name'])
    if not isinstance(items, list) or not isinstance(rech, list): die('"findings" and "rechecks" must be lists')
    bad = [it for it in items if isinstance(it, dict) and names.get(str(it.get('image'))) is None]
    for it in items:
        if isinstance(it, dict): it['image'] = names.get(str(it.get('image')), it.get('image'))
    added, skipped = rs.audit_add(st, me, items) if items else ([], [])
    rc, rskip = rs.audit_recheck(st, me, rech) if rech else ([], [])
    if items: say(f'findings: {len(added)} added as suggestions {added}' + (f' | {len(skipped)} skipped:' if skipped else ''))
    for x in skipped + rskip: say('   -', x)
    if rech: say(f're-checks recorded: {rc}' + ('  (not fixed / worse ones became follow-up suggestions)' if any((rs.find_sug(sstate(p), i)[1] or {}).get('recheck', {}).get('follow_up') for i in rc) else ''))
    if bad: say(f'   ({len(bad)} finding(s) named an image that is not in this project)')
    if added or rc:
        monitor.reviewer(st,me,'看检查图',f'复核者提交 {len(added)} 条意见，登记 {len(rc)} 条复验')
    if not done: return nxt(f'add more, or close the round when you have looked at everything: {D} suggest {shell_arg(p.root)} --done --summary "..."')
    info = rs.audit_done(st, me, verdicts, summary)
    if info.get('error'): die(info['error'] + f': run {D} audit {shell_arg(p.root)} first')
    monitor.reviewer(st,me,'已交意见',f"复核第 {info['round']} 轮已交意见")
    if (jload(monitor.path(st),{}) or {}).get('phase')=='audit':
        phase(p,'review','ready','复核者已交意见，等待返工或审片')
    say(f'REVIEW ROUND {info["round"]} CLOSED | open suggestions: {info["open"]}')
    if info['mode'] == 'ask': say('the user decides on each suggestion on the page (accept / reject); the accepted ones go to the executor with the user\'s submission.')
    elif info.get('capped'): say(f'auto mode: {rs.AUTO_MAX} automatic rounds in a row reached, so these suggestions wait for the user\'s decision on the page.')
    else: say(f'auto mode: {info.get("accepted", 0)} suggestion(s) accepted for the executor' + (f', submitted (rev {info["submitted_rev"]}): it reworks them now' if info.get('submitted_rev') else '') +
              (f'; {info["left_for_user"]} low-confidence one(s) wait for the user' if info.get('left_for_user') else ''))
    nxt(f'tell the user in one or two lines what you found, then run {D} audit {shell_arg(p.root)}: it waits until the executor has reworked something for you to re-check.' + LONG)

CMDS = {'panel': cmd_panel, 'sample': cmd_sample, 'handoff': cmd_handoff, 'audit': cmd_audit, 'suggest': cmd_suggest, 'new': cmd_new, 'run': cmd_run, 'verdicts': cmd_verdicts, 'skip-candidates': cmd_skip, 'review': cmd_review, 'wait': cmd_wait, 'rework': cmd_rework, 'mark': cmd_mark,
        'set-level': cmd_setlevel, 'status': cmd_status, 'deliver': cmd_deliver}
def _fresh(command):
    def call(a):
        OWNER[0] = None     # 每条命令从头核对执行权
        return command(a)
    return call
CMDS = {name: _fresh(command) for name, command in CMDS.items()}
if __name__ == '__main__':
    if len(sys.argv) < 3 or sys.argv[1] not in CMDS: sys.exit(__doc__)
    for s in (sys.stdout, sys.stderr):
        try: s.reconfigure(encoding='utf-8')
        except Exception: pass
    if os.environ.get('DUST_ROLE') == 'reviewer':
        if sys.argv[1] not in ('audit', 'suggest') or '--take-over' in sys.argv:
            die('复核者只能运行 audit 和 suggest。')
        session = os.environ.get('DUST_REVIEW_SESSION')
        if session:
            p = P(sys.argv[2])
            with RS().locked(p.station()):
                if (sstate(p).get('handoff') or {}).get('session') != session:
                    die('复核者已经更换，此次后台交接已结束。')
            if '--claim' in sys.argv:
                # 离线页的说明带 --claim：后台交接已登记复核者和模式；与这次登记一致就当已满足，不一致才拒绝并给出正确命令。
                rest = list(sys.argv[2:]); claim_mode = opt(rest, '--mode', 'ask') if rest[-1:] != ['--mode'] else None
                claim_low = flag(rest, '--auto-low'); flag(rest, '--claim'); s = sstate(p); me = detect_agent()
                want, want_low = s.get('review_mode', 'ask'), bool(s.get('auto_low'))
                if me == s.get('reviewer') and claim_mode == want and (want != 'auto' or claim_low == want_low):
                    say(f'--claim：本次后台交接已登记 {AG_NAME.get(me, me)} 为复核者（模式 {want}），照此继续。')
                    sys.argv[2:] = rest
                else:
                    fixed = (f'DUST_ROLE=reviewer DUST_AGENT={s.get("reviewer")} '
                             + shlex.join(['python3', os.path.join(HERE, 'dust.py'), sys.argv[1]] + rest))
                    nxt(f'去掉 --claim、--mode、--auto-low，按本次交接登记的复核者和模式运行：{fixed}')
                    die(f'后台交接登记的复核者是 {AG_NAME.get(s.get("reviewer"), s.get("reviewer"))}、模式 {want}'
                        + ('（低把握意见也自动采纳）' if want == 'auto' and want_low else '')
                        + f'；这条命令的 --claim 写的是 {AG_NAME.get(me, me)}、模式 {claim_mode}' + ('（--auto-low）' if claim_low else '')
                        + '，与之不符。')
    try:
        command=sys.argv[1]
        if command in ('run','rework','mark','review','deliver','set-level','skip-candidates','verdicts'):
            project=P(sys.argv[2])
            if command!='deliver': project_files.validate_layout(project.root,project.d['images'])
            with RS().locked(project.station(),'.build.lock'):
                CMDS[command](sys.argv[2:])
        else:
            CMDS[command](sys.argv[2:])
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        die(str(exc))
