"""review_station.py - the user's review desk for a batch: a list of all images with pass / fix, the zoomable
before/after viewer for each, and the user's marks written to disk where the agent reads them (no export step).

  review_station.py add   STATION BEFORE.tif AFTER.tiff [NAME]   build (or rebuild after rework) one image's review page
  review_station.py serve STATION [--port 8765]                  local web server on 127.0.0.1 only; prints STATION_URL <url>
  review_station.py wait  STATION [--timeout SECONDS] [--me AGENT]   block until the user presses "submit" (or hands the job to
                                                                another agent than AGENT: exit 3), then print the feedback file
  review_station.py status STATION                               one line per image

Files: STATION/index.html, STATION/imgs/<NAME>/, STATION/batch.json,
       STATION/feedback/state.json (live), STATION/feedback/submits/revNNN.json (every submission, never overwritten),
       STATION/feedback/submit_round<N>.json (the user's submission of round N).
The submit file has the reviewer-report schema of references/review-protocol.md.

Two agents per project (both chosen on the page): the EXECUTOR changes pixels; an optional REVIEWER only finds problems.
The reviewer's findings are "suggestions" (state.json images[NAME].sugs). In "ask" mode the user accepts or rejects each one
on the page; in "auto" mode the executor follows the reviewer: when the reviewer closes a round its suggestions are accepted and
submitted on its behalf (source "auto"; such a submission never counts as the user's acceptance). After a rework the reviewer
re-checks every reworked suggestion; "not fixed" or "worse" becomes a follow-up suggestion. At most AUTO_MAX automatic
rounds in a row, then the rest waits for the user."""
import sys, os, re, json, time, shutil, threading, contextlib
from pathlib import Path
HERE = os.path.dirname(os.path.abspath(__file__)); ASSETS = os.path.join(HERE, '..', 'assets')
sys.path.insert(0, HERE)
LOCKS = {}
LOCK = threading.RLock()
HELD = threading.local()
#  # 执行者持有取样锁时，可以短暂锁住另一目录里的复查状态。
def jload(p, d):
    try:
        with open(p,encoding='utf8') as stream: return json.load(stream)
    except (OSError,ValueError): return d
def jsave(p, o):
    os.makedirs(os.path.dirname(p), exist_ok=True); t = f'{p}.{os.getpid()}.{threading.get_ident()}.tmp'   # one temp name per writer
    with open(t, 'w', encoding='utf-8') as f: json.dump(o, f, ensure_ascii=False, indent=1)
    os.replace(t, p)
@contextlib.contextmanager
def locked(st, name='.lock'):
    """state changes are read-modify-write from two processes (the web server and the page builder / dust.py): one at a time"""
    directory=os.path.join(st,'feedback')
    key=os.path.abspath(os.path.join(directory,name))
    with LOCK:
        gate=LOCKS.setdefault(key,threading.RLock())
    with gate:
        held=getattr(HELD,'keys',set())
        if key in held:
            yield
            return
        os.makedirs(directory,exist_ok=True)
        with open(key,'a') as stream:
            try:
                import fcntl
                fcntl.flock(stream.fileno(),fcntl.LOCK_EX)
            except ImportError:
                if os.name=='nt':
                    import msvcrt
                    stream.seek(0);msvcrt.locking(stream.fileno(),msvcrt.LK_LOCK,1)
            HELD.keys=held|{key}
            try: yield
            finally: HELD.keys=held
def paths(st): return os.path.join(st, 'batch.json'), os.path.join(st, 'feedback', 'state.json')
# look of the station pages (character background, which agent's theme): kept per user, not per project, so it survives new
# projects and port changes; falls back to the station folder where the home folder is not writable (sandboxed agents)
AGENTS = ('claude', 'codex', 'gemini', 'deepseek', 'qwen', 'grok', 'minimax', 'kimi', 'zhipu', 'other')   # other = any agent without its own card (the shadow '?' girl)
UI_FILE = os.environ.get('DUST_UI_PREFS') or os.path.join(os.path.expanduser('~'), '.film-dust-removal', 'ui.json')
def ui_load(st):
    local = os.path.join(st,'feedback','ui.json')
    # 沙箱中全局偏好可能可读不可写。优先采用最后一次成功保存的那份。
    files = sorted((p for p in (UI_FILE,local) if os.path.isfile(p)),key=os.path.getmtime,reverse=True)
    return next((v for p in files for v in [jload(p,None)] if isinstance(v,dict)),{})
def ui_save(st, body):
    u = ui_load(st); a = body.get('agent')
    if a in AGENTS + ('auto',): u['agent'] = a
    if 'bg' in body: u['bg'] = bool(body['bg'])
    if 'motion' in body: u['motion'] = body['motion'] if body['motion'] in ('blink', 'loop') else ('blink' if body['motion'] is True else False)
    if isinstance(body.get('panel'), bool): u['panel'] = body['panel']
    if 'tour' in body: u['tour'] = 1 if body['tour'] else 0   # the first-use guide was seen
    if 'op' in body:
        try: u['op'] = max(5, min(45, int(body['op'])))
        except Exception: pass
    try: jsave(UI_FILE, u)
    except OSError: jsave(os.path.join(st, 'feedback', 'ui.json'), u)
    return u
def copy_pages(st):
    with open(os.path.join(ASSETS,'review-station.html'),encoding='utf8') as f:
        page=f.read()
    for name in ('index.html','strength.html'):
        write_text(os.path.join(st,name),page)
def load(st):
    bp, sp = paths(st); b = jload(bp, {'images': []}); s = jload(sp, {})
    s.setdefault('images', {}); s.setdefault('round', 1); s.setdefault('submitted_round', 0); s.setdefault('level', None)
    return b, s
def prompt_settings(s):
    level = s.get('level')
    return dict(reviewer=s.get('reviewer'), executor=s.get('executor'),
                mode=s.get('review_mode', 'ask'), auto_low=bool(s.get('auto_low')),
                level=level.get('n') if isinstance(level, dict) else level)

def write_text(path, text):
    tmp = str(path) + f'.{os.getpid()}.{threading.get_ident()}.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(text)
    os.replace(tmp, path)

def safe(name): return re.sub(r'[^\w.\-]+', '_', name).strip('._') or 'image'
def now(): return time.strftime('%Y-%m-%d %H:%M:%S')

# ---- the reviewer's suggestions
SUG_CATS = ('leftover_dust', 'leftover_line', 'leftover_soft', 'bad_repair', 'broken_structure', 'false_removal', 'revert_prev', 'other')
CAT_NAME = {'leftover_dust': '残留：灰尘点没去掉', 'leftover_line': '残留：划痕/毛发没去掉', 'leftover_soft': '残留：柔和白痕没去掉', 'bad_repair': '修补效果不满意',
            'broken_structure': '结构被修坏', 'false_removal': '误伤：这是真实细节，请恢复', 'revert_prev': '这一处上一轮更好，请退回', 'other': '其他'}
DAMAGE = ('bad_repair', 'broken_structure', 'false_removal', 'revert_prev')
AUTO_MAX = 3            # automatic reviewer -> executor rounds in a row before the user has to step in
def queued(im): return [g for g in (im or {}).get('sugs', []) if g.get('state') == 'open' and g.get('decision') == 'accept']
def undecided(im): return [g for g in (im or {}).get('sugs', []) if g.get('state') == 'open' and not g.get('decision')]
def aud(s): return s.setdefault('audit', {'round': 0, 'status': 'idle', 'full': {}})
def iou(a, b):
    x0, y0 = max(a[0], b[0]), max(a[1], b[1]); x1, y1 = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    i = max(0, x1 - x0) * max(0, y1 - y0); return i / float(a[2] * a[3] + b[2] * b[3] - i or 1)
def find_sug(s, sid):
    for n, im in s['images'].items():
        for g in im.get('sugs', []):
            if g['id'] == sid: return n, g
    return None, None
def norm_conf(c):
    if isinstance(c, (int, float)) and not isinstance(c, bool): return 'high' if c >= 0.8 else 'medium' if c >= 0.5 else 'low'
    t = str(c or '').strip().lower()
    if t in ('high', 'h', '高', 'sure', 'certain', 'very high'): return 'high'
    if t in ('medium', 'med', 'm', 'mid', 'moderate', '中', '中等'): return 'medium'
    return 'low' if t else 'medium'
def _new_sug(s, a, n, f, by):
    im = s['images'].setdefault(n, {}); G = im.setdefault('sugs', []); cat = f['category']
    k = 1 + sum(1 for x in s['images'].values() for g in x.get('sugs', []) if g.get('round') == a['round'])
    g = dict(id=f"R{a['round']}-{k}", round=a['round'], x=f['x'], y=f['y'], w=f['w'], h=f['h'], category=cat, category_name=CAT_NAME[cat],
             type='damage' if cat in DAMAGE else 'leftover', confidence=norm_conf(f.get('confidence')),
             note=str(f.get('note', ''))[:1000], by=by, at=now(), decision=None, state='open')
    if f.get('follows'): g['follows'] = f['follows']
    if f.get('retry'): g['retry'] = int(f['retry'])
    G.append(g); return g
def select_executor(s,agent):
    if agent!=s.get('executor'):
        import uuid
        s.update(executor=agent,executor_at=now(),executor_generation=uuid.uuid4().hex)

def select_reviewer(s, reviewer):
    if reviewer != s.get('reviewer'):
        a = aud(s)
        if a.get('status') == 'reviewing':
            a.update(status='done', done_at=now(), abandoned=True, summary='复核者已变更，本轮中止。')
        if reviewer: a['full'] = {}; a['bases'] = {}
        s.pop('handoff', None)
        s.pop('prompt_settings', None)
    s['reviewer'] = reviewer
    s['reviewer_at'] = now()

def check_reviewer(s, by):
    session = os.environ.get('DUST_REVIEW_SESSION')
    if s.get('reviewer') != by or (session and (s.get('handoff') or {}).get('session') != session):
        sys.exit('复核者已更换，本轮操作已停止。')
    if (s.get('handoff') or {}).get('manual_active'):
        s['handoff']['last_activity']=now()


def audit_start(st, by, images, levels, rechecks, bases=None):
    """open a reviewer round (or return the one this reviewer left open). -> (round, opened_now)
    bases: per image the digest of the full build the reviewer is shown (local reworks keep it), so a rebuilt image is due again"""
    with locked(st):
        b, s = load(st); a = aud(s)
        check_reviewer(s, by)
        if a.get('status') == 'reviewing': return a['round'], False
        a['round'] = a.get('round', 0) + 1
        a.update(status='reviewing', by=by, started_at=now(), images=images, levels=levels, rechecks=rechecks, done_at=None, summary='', verdicts={}, capped=False,
                 round_bases=dict(bases or {}))
        jsave(paths(st)[1], s); return a['round'], True
def audit_add(st, by, items):
    """the reviewer's findings -> suggestions. -> (added ids, skipped reasons)"""
    with locked(st):
        b, s = load(st); a = aud(s); ents = {e['name']: e for e in b['images'] if not e.get('pending')}; added = []; skipped = []
        check_reviewer(s, by)
        if a.get('status') != 'reviewing': return [], ['no review round is open: run dust.py audit first']
        for f in items:
            if not isinstance(f, dict): skipped.append(f'not a finding (must be an object with image, x, y, w, h, category): {str(f)[:60]}'); continue
            n = f.get('image'); e = ents.get(n)
            if not e: skipped.append(f'{n}: not in the review station'); continue
            try: x0, y0, w, h = (int(round(float(f[k]))) for k in 'xywh')
            except Exception: skipped.append(f'{n}: x, y, w, h must be numbers'); continue
            W, H = int(e.get('width') or 0), int(e.get('height') or 0); x1, y1 = min(W, x0 + w), min(H, y0 + h); x, y = max(0, x0), max(0, y0); w, h = x1 - x, y1 - y
            if w < 4 or h < 4: skipped.append(f'{n} ({x0},{y0}) {f.get("w")}x{f.get("h")}: the box is (almost) outside the {W}x{H} image'); continue
            cat = f.get('category') or ('false_removal' if f.get('type') == 'damage' else 'leftover_dust')
            if cat not in SUG_CATS: skipped.append(f'{n} ({x},{y}): unknown category {cat}'); continue
            G = (s['images'].get(n) or {}).get('sugs', []); box = (x, y, w, h)
            def covers(g):   # the new box takes in most of a box the user turned down (a bigger or shifted box is still the same spot)
                gx, gy, gw, gh = g['x'], g['y'], g['w'], g['h']; ix = max(0, min(x + w, gx + gw) - max(x, gx)) * max(0, min(y + h, gy + gh) - max(y, gy)); return ix >= 0.5 * gw * gh
            dup = [g for g in G if (g.get('decision') == 'reject' and g.get('decided_by') == 'user' and (covers(g) or iou(box, (g['x'], g['y'], g['w'], g['h'])) > 0.5))
                   or (iou(box, (g['x'], g['y'], g['w'], g['h'])) > 0.5 and g['state'] not in ('done', 'dropped') and g['category'] == cat and g.get('decision') != 'reject')]
            if dup:
                d = dup[0]; skipped.append(f'{n} ({x},{y}) {w}x{h}: ' + (f'the user already turned down #{d["id"]} here (report it again only with new evidence, in another box)' if d.get('decision') == 'reject' else f'already reported as #{d["id"]}')); continue
            added.append(_new_sug(s, a, n, dict(f, x=x, y=y, w=w, h=h, category=cat), by)['id'])
        jsave(paths(st)[1], s); return added, skipped
def audit_recheck(st, by, items):
    """the reviewer's verdict on reworked suggestions: fixed / not_fixed / worse; the last two become follow-up suggestions"""
    with locked(st):
        b, s = load(st); a = aud(s); done = []; skipped = []
        check_reviewer(s, by)
        if a.get('status') != 'reviewing': return [], ['no review round is open: run dust.py audit first']
        for r in items:
            if not isinstance(r, dict): skipped.append(f'not a re-check (must be an object with id and verdict): {str(r)[:60]}'); continue
            n, g = find_sug(s, str(r.get('id', ''))); v = r.get('verdict')
            if not g: skipped.append(f'{r.get("id")}: no such suggestion'); continue
            if g.get('recheck'): skipped.append(f'{g["id"]}: already re-checked as {g["recheck"]["verdict"]} in round {g["recheck"].get("round")} (a later change shows up as a new suggestion of its own)'); continue
            if v not in ('fixed', 'not_fixed', 'worse'): skipped.append(f'{g["id"]}: verdict must be fixed, not_fixed or worse'); continue
            if g['state'] != 'done': skipped.append(f'{g["id"]}: not reworked yet, nothing to re-check'); continue
            g['recheck'] = {'verdict': v, 'note': str(r.get('note', ''))[:1000], 'round': a['round'], 'at': now()}; done.append(g['id'])
            if v != 'fixed':
                cat = g['category'] if v == 'not_fixed' else 'revert_prev'
                nf = _new_sug(s, a, n, dict(x=g['x'], y=g['y'], w=g['w'], h=g['h'], category=cat, confidence=r.get('confidence') or g.get('confidence'),
                                            note=f'复验 #{g["id"]}：' + ('没修好' if v == 'not_fixed' else '返工后更差，请退回') + ('。' + str(r['note']) if r.get('note') else ''), follows=g['id']), by)
                if v == 'not_fixed': nf['retry'] = int(g.get('retry') or 0) + 1      # rework.py tries harder, then hands it to the executor
                g['recheck']['follow_up'] = nf['id']
        jsave(paths(st)[1], s); return done, skipped
def audit_done(st, by, verdicts=None, summary=''):
    """close the reviewer's round. In auto mode its suggestions are accepted and submitted for the executor (within AUTO_MAX)."""
    with locked(st):
        b, s = load(st); a = aud(s)
        check_reviewer(s, by)
        if a.get('status') != 'reviewing': return {'error': 'no review round is open'}
        a.update(status='done', done_at=now(), summary=str(summary or '')[:2000], verdicts=verdicts or {})
        a.setdefault('full', {}).update(a.get('levels') or {})
        a.setdefault('bases', {}).update(a.get('round_bases') or {})
        new = [g for im in s['images'].values() for g in undecided(im)]; info = {'round': a['round'], 'mode': s.get('review_mode', 'ask'), 'open': len(new)}
        if s.get('review_mode') == 'auto':
            mine = [g for g in new if g.get('round') == a['round'] and not g.get('user_touched')]   # held back earlier, or withdrawn by the user: theirs to decide
            if s.get('auto_rounds', 0) >= AUTO_MAX: info['capped'] = a['capped'] = True
            else:
                acc = [g for g in mine if g.get('confidence') != 'low' or s.get('auto_low')]
                for g in acc: g.update(decision='accept', decided_by='auto', decided_at=now())
                info['accepted'] = len(acc); info['left_for_user'] = len(new) - len(acc)
                if any(queued(im) for im in s['images'].values()):
                    rep, _ = _submit(st, b, s, 'auto'); info['submitted_rev'] = rep['rev']; return info
        jsave(paths(st)[1], s); return info
def sug_decide(s, n, ids, decision):
    im = s['images'].get(n) or {}; ch = 0
    for g in im.get('sugs', []):
        if g['id'] in ids and g.get('state') == 'open': g['decision'] = decision; g['decided_by'] = 'user' if decision else None; g['decided_at'] = now(); g['user_touched'] = True; ch += 1
    if decision == 'accept' and ch: im['verdict'] = 'fix'
    if ch and s.get('submit_rev'): s['dirty'] = True
    s['images'][n] = im; return ch

def add(st, before, after, name=None):
    sys.path.insert(0, HERE); import review_ui
    name = safe(name or os.path.splitext(os.path.basename(after))[0]); out = os.path.join(st, 'imgs', name)
    if Path(out).is_symlink(): raise ValueError('复查页目录不能指向链接')
    b0, _ = load(st); prev = [i for i in b0['images'] if i['name'] == name and not i.get('pending')]; versions = list(prev[0].get('versions', [])) if prev else []
    import project_files, tempfile, uuid
    root=Path(st).resolve()
    target=Path(out).resolve()
    images=jload(root.parent/'project.json',{}).get('images',[])
    for file in [before,after]+[im['orig'] for im in images]:
        if target.resolve() in Path(file).resolve().parents:
            raise ValueError('登记图像位于将要更新的页面目录，请先恢复项目布局：'+str(file))
    target.parent.mkdir(parents=True,exist_ok=True)
    new=Path(tempfile.mkdtemp(dir=target.parent,prefix='.new_'))
    try: _add_built(st, before, after, name, root, target, new, prev, versions, images, b0, review_ui, project_files, uuid)
    finally:
        # 构建目录只属于这一次：发布后已改名不在原处；被租约拒绝、构建出错或中断时由这里清掉。
        if new.exists() and not new.is_symlink() and new.parent==target.parent and new.name.startswith('.new_'):
            shutil.rmtree(new, ignore_errors=True)

class LeaseLost(ValueError):
    """建页期间执行者已切换：这是交接，不是建页失败（命令行退出码 3）。"""

def _add_built(st, before, after, name, root, target, new, prev, versions, images, b0, review_ui, project_files, uuid):
    meta=review_ui.build(before,after,new,name)
    # 首次生成时登记文件身份；旧目录里的私人文件及旧项目没有清单的内容均保存在旧页中。
    ledger=root/'feedback'/'页面清单'/(name+'.json')
    old_files=jload(ledger,{})
    if prev and (target/'t'/'a').is_dir():
        k=len(versions)+1
        moves=[(v['k'],v['k']) for v in versions]+[('a','v%d'%k)]
        if meta.get('negative'):
            moves += [('pos_'+old,'pos_'+new_key) for old,new_key in moves]
        for old_key,new_key in moves:
            source=target/'t'/old_key
            if source.is_dir():
                # 发布切换前旧页面仍完整；复制的历史 JPEG 只来自预期的瓦片名。
                for tile in source.glob('*/*.jpg'):
                    rel=tile.relative_to(source)
                    if (not tile.is_symlink() and tile.resolve()==tile and
                            re.fullmatch(r'[0-9]+/[0-9]+_[0-9]+\.jpg',rel.as_posix())):
                        dest=new/'t'/new_key/rel
                        dest.parent.mkdir(parents=True,exist_ok=True)
                        shutil.copyfile(tile,dest)
        versions.append({'k':'v%d'%k,'label':'第 %d 轮'%k,'built':prev[0].get('built','')})
    files={str(item.relative_to(new)):project_files.identity(item) for item in new.rglob('*')
           if not item.name.startswith('._') and item.is_file()}
    with locked(st):
        lease=os.environ.get('DUST_PAGE_EXECUTOR')
        if lease is not None:
            current=load(st)[1]
            if (current.get('executor') or '')!=lease or (current.get('executor_generation') or '')!=os.environ.get('DUST_PAGE_GENERATION',''):
                raise LeaseLost('执行者已切换，复查页继续显示原版本。')
        old_dir=None
        if target.exists():
            old_dir=root/'feedback'/'旧页'/uuid.uuid4().hex
            old_dir.parent.mkdir(parents=True,exist_ok=True)
            target.rename(old_dir)
        try: new.rename(target)
        except OSError:
            if old_dir and not target.exists(): old_dir.rename(target)
            raise
        jsave(ledger,files)
        if old_dir and old_files:
            dirs=set()
            for rel,stamp in old_files.items():
                item=old_dir/rel
                if old_dir not in item.parents or item.resolve()!=item or not stamp or project_files.identity(item)!=stamp: continue
                project_files.protect(item,[Path(im['orig']).resolve() for im in images])
                item.unlink()
                dirs.update(d for d in item.parents if d==old_dir or old_dir in d.parents)
            for directory in sorted(dirs,key=lambda d:len(d.parts),reverse=True):
                try: directory.rmdir()
                except OSError: pass
        copy_pages(st)
        for image in b0['images']:
            folder=target.parent/safe(image['name'])
            if folder!=target and (folder/'meta.js').is_file():
                write_text(folder/'index.html',(Path(ASSETS)/'review-viewer.html').read_text(encoding='utf8'))
        with locked(st):
            b, s = load(st); ent = dict(name=name, before=os.path.abspath(before), after=os.path.abspath(after), width=meta['width'], height=meta['height'],
                                        regions=len(meta['regions']), levels=meta['levels'], built=time.strftime('%Y-%m-%d %H:%M:%S'), versions=versions,
                                        rev_at_build=s.get('submit_rev', 0))   # a "pass" only counts if it was submitted after this build
            old = [i for i in b['images'] if i['name'] == name]
            if old and old[0].get('pending'): b['images'][b['images'].index(old[0])] = ent   # first build of an image registered on the start page
            elif old:   # rebuilt after rework: the user must look again; last round's marks stay visible as "previous round"
                b['images'][b['images'].index(old[0])] = ent
                last = max(s['submitted_round'], s.get('auto_round', 0))
                if last >= s['round']: s['round'] = last + 1
                im = s['images'].get(name, {}); v2 = s.get('marks_v') == 2   # marks not submitted yet (the user's drafts) stay as they are
                for m in im.get('marks', []):
                    if m.get('sent') or not v2: m['old'] = True
                im['verdict'] = 'fix' if any(not m.get('old') for m in im.get('marks', [])) else None; im['reworked'] = True; s['images'][name] = im
            else: b['images'].append(ent)
            jsave(paths(st)[0], b); jsave(paths(st)[1], s)
    print(f'STATION_ADDED {name} ({len(b["images"])} images in the batch, round {s["round"]})')

def submit(st, source='user', skip_review=False):
    b, s = load(st); return _submit(st, b, s, source, skip_review)
def _submit(st, b, s, source, skip_review=False):
    """source 'user': the user's verdicts, marks and accepted suggestions (a snapshot of everything still open).
    source 'auto': only the accepted reviewer suggestions (auto mode); never counts as the user's acceptance."""
    auto = source != 'user'; r = s['round']; rev = s.get('submit_rev', 0) + 1; imgs = []; finds = []; unrev = []; pend = []
    if s.get('marks_v') != 2:      # a station from before: every mark it already holds counts as submitted (as it always did)
        for x in s['images'].values():
            for m in x.get('marks', []):
                if not m.get('old'): m.setdefault('sent', s.get('submit_rev', 0) or 1)
    for e in b['images']:          # every image of the batch counts: one still being processed is "not reviewed", never silently left out
        n = e['name']; im = s['images'].get(n, {}); v = im.get('verdict'); q = queued(im)
        if e.get('pending'):
            if not auto: pend.append(n); unrev.append(n)
            continue
        if auto:
            if not q: continue
            v = 'fix'
        else:
            if q: v = 'fix'          # an accepted reviewer suggestion always means rework
            if not v: unrev.append(n); continue
        imgs.append({'image': n, 'verdict': v, 'strength': None if auto else (im.get('level') or (s.get('level') or {}).get('n')), 'built': e.get('built')})
        if v != 'fix': continue
        if not auto:
            for m in im.get('marks', []):
                if not m.get('old'):
                    finds.append({'image': n, 'x': m['x'], 'y': m['y'], 'w': m['w'], 'h': m['h'], 'type': m.get('type', 'leftover'), 'category': m.get('category', 'other'),
                                  'category_name': m.get('category_name', ''), 'confidence': 'high', 'note': m.get('note', '')}); m['sent'] = rev
        for g in q:
            finds.append({'image': n, 'x': g['x'], 'y': g['y'], 'w': g['w'], 'h': g['h'], 'type': g['type'], 'category': g['category'], 'category_name': g.get('category_name', ''),
                          'confidence': g.get('confidence', 'medium'), 'note': g.get('note', ''), 'sug_id': g['id'], 'source': 'reviewer', 'retry': int(g.get('retry') or 0)})
            g['state'] = 'sent'; g['sent_rev'] = rev
        s['images'][n] = im
    rep = {'reviewer': 'reviewer' if auto else 'user', 'source': 'auto' if auto else 'user', 'by': s.get('reviewer') if auto else 'user', 'round': r, 'rev': rev,
           'submitted_at': now(), 'strength': s.get('level'), 'images': imgs, 'findings': finds, 'not_reviewed': unrev, 'still_processing': pend,
           'all_passed': (not auto) and bool(imgs) and not unrev and all(i['verdict'] == 'pass' for i in imgs)}
    if skip_review:
        if auto or not rep['all_passed'] or not s.get('reviewer'):
            raise ValueError('结束复核仅适用于本人正式提交整批通过。')
        rep['skipped_reviewer']=s['reviewer']
        select_reviewer(s,None)
    sp = os.path.join(st, 'feedback', 'submits', f'rev{rev:03d}.json'); jsave(sp, rep)   # every submission is kept: never overwritten
    if auto: p = sp; s['auto_round'] = r; s['auto_rounds'] = s.get('auto_rounds', 0) + 1; s['auto_at'] = rep['submitted_at']
    else:
        p = os.path.join(st, 'feedback', f'submit_round{r}.json'); jsave(p, rep)
        s['submitted_round'] = r; s['submitted_at'] = rep['submitted_at']; s['dirty'] = False; s['auto_rounds'] = 0
    s['submit_rev'] = rev; s['marks_v'] = 2; jsave(paths(st)[1], s)
    return rep, p

def public_static(st,route):
    """所有可分享的静态内容都由页面生成器命名。目录名由已登记图像限定。"""
    root=Path(st).resolve()
    if route=='/': route='/index.html'
    if route not in ('/index.html','/strength.html'):
        m=re.fullmatch(r'/pre/([\w.-]+)\.jpg|/imgs/([\w.-]+)/(?:index\.html|strength\.html|meta\.js|t/(?:pos_)?(?:a|b|v[1-9][0-9]*)/[0-9]+/[0-9]+_[0-9]+\.jpg)',route)
        if not m or (m[1] or m[2]) not in {i['name'] for i in jload(root/'batch.json',{}).get('images',[])}:
            return None
    path=root/route[1:]
    try:
        if path.resolve()==path and path.is_file(): return path
    except (RuntimeError,OSError): pass
    return None


def open_public(root,target):
    import stat
    root=Path(root).resolve()
    if os.open not in os.supports_dir_fd or not hasattr(os,'O_NOFOLLOW'):
        stream=target.open('rb')
        try:
            if target.resolve()!=target or not os.path.samestat(target.stat(),os.fstat(stream.fileno())):
                raise OSError('公开资源已改变')
            return stream
        except BaseException:
            stream.close()
            raise
    parts=target.relative_to(root).parts
    flags=os.O_RDONLY|os.O_NOFOLLOW
    with contextlib.ExitStack() as stack:
        directory=os.open(root,flags|os.O_DIRECTORY); stack.callback(os.close,directory)
        for part in parts[:-1]:
            directory=os.open(part,flags|os.O_DIRECTORY,dir_fd=directory); stack.callback(os.close,directory)
        fd=os.open(parts[-1],flags,dir_fd=directory)
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd);raise OSError('公开资源须为普通文件')
        return os.fdopen(fd,'rb')


def serve(st, port, panel=True):
    import station_panel, station_progress, scan_plan, output_names
    from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
    from urllib.parse import unquote, urlsplit, parse_qs
    st = os.path.abspath(st)
    samples = os.path.join(os.path.realpath(os.path.dirname(st)), '示意')
    class H(SimpleHTTPRequestHandler):
        def __init__(self, *a, **k): super().__init__(*a, directory=st, **k)
        def log_message(self, *a): pass
        def end_headers(self):
            if not self.path.endswith('.jpg') and not self.path.startswith('/agents/'): self.send_header('Cache-Control', 'no-store')
            super().end_headers()
        def agent_file(self, fn, ext):   # character media from the skill's assets; byte ranges, or Safari will not play the video
            f = os.path.join(ASSETS, 'agents', fn)
            if not os.path.isfile(f): return self.js({'error': 'not found'}, 404)
            data = open(f, 'rb').read(); n = len(data); rg = re.match(r'bytes=(\d*)-(\d*)$', self.headers.get('Range', '').strip())
            if rg and (rg.group(1) or rg.group(2)):
                a0, a1 = (int(rg.group(1)), int(rg.group(2) or n - 1)) if rg.group(1) else (max(0, n - int(rg.group(2))), n - 1); a1 = min(a1, n - 1)
                if a0 > a1: self.send_response(416); self.send_header('Content-Range', f'bytes */{n}'); self.end_headers(); return
                self.send_response(206); self.send_header('Content-Range', f'bytes {a0}-{a1}/{n}'); data = data[a0:a1 + 1]
            else: self.send_response(200)
            self.send_header('Content-Type', {'mp4': 'video/mp4', 'jpg': 'image/jpeg', 'png': 'image/png'}[ext]); self.send_header('Accept-Ranges', 'bytes')
            self.send_header('Content-Length', str(len(data))); self.send_header('Cache-Control', 'max-age=86400'); self.end_headers();
            if self.command != 'HEAD': self.wfile.write(data)
        def js(self, o, code=200):
            d = json.dumps(o, ensure_ascii=False).encode('utf-8'); self.send_response(code); self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(d))); self.end_headers()
            if self.command != 'HEAD': self.wfile.write(d)
        def sample_file(self, route):
            if route == '/api/sample.json':
                name, mime = 'sample.json', 'application/json; charset=utf-8'
            else:
                match = re.fullmatch(r'/api/sample/([\w.-]+)/(overview\.jpg|候选_[0-9]+\.jpg)', route)
                if not match or match[1] in ('.', '..'):
                    return self.js({'error': '示意文件路径无效'}, 404)
                name, mime = os.path.join(match[1], match[2]), 'image/jpeg'
            path = os.path.join(samples, name)
            if os.path.realpath(path) != path or not os.path.isfile(path):
                return self.js({'error': '没有这份示意文件'}, 404)
            try:
                f = open(path, 'rb')
            except OSError:
                return self.js({'error': '无法读取示意文件'}, 404)
            with f:
                self.send_response(200)
                self.send_header('Content-Type', mime)
                self.send_header('Content-Length', str(os.fstat(f.fileno()).st_size))
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.end_headers()
                if self.command != 'HEAD':
                    try: shutil.copyfileobj(f, self.wfile)
                    except (BrokenPipeError, ConnectionResetError): pass
        def local(self):
            h = (self.headers.get('Host') or '').rsplit(':', 1)[0].strip('[]').lower()
            if h in ('127.0.0.1', 'localhost', '::1'): return True
            self.js({'error': 'this station only answers to 127.0.0.1'}, 403); return False
        def static_file(self,route):
            target=public_static(st,route)
            if not target: return self.js({'error':'没有公开这份文件'},404)
            try: stream=open_public(st,target)
            except OSError: return self.js({'error':'无法读取公开文件'},404)
            with stream:
                self.send_response(200)
                self.send_header('Content-Type',self.guess_type(str(target)))
                self.send_header('Content-Length',str(os.fstat(stream.fileno()).st_size))
                self.send_header('X-Content-Type-Options','nosniff')
                self.end_headers()
                if self.command!='HEAD':
                    try: shutil.copyfileobj(stream,self.wfile)
                    except (BrokenPipeError,ConnectionResetError): pass
        def do_GET(self):
            if not self.local(): return
            route=unquote(urlsplit(self.path).path)
            if route.startswith('/api/sample'): return self.sample_file(route)
            if route == '/api/progress':
                query = parse_qs(urlsplit(self.path).query)
                file = station_progress.path(st)
                def revision():
                    try: return str(file.stat().st_mtime_ns)
                    except OSError: return '0'
                since = query.get('since',[''])[0]
                if query.get('idle')==['1']:
                    for _ in range(8):
                        if revision()!=since: break
                        time.sleep(.5)
                rev=revision()
                _, s = load(st)
                result=station_progress.view(st,s) or {}
                result['revision']=rev
                return self.js(result)
            if self.path.split('?')[0] == '/api/state':
                with locked(st): b, s = load(st)
                s['station'] = st
                project = jload(Path(st).parent/'project.json',{}) or {}
                s['review_pending']=False
                if s.get('reviewer') and project:
                    import dust
                    s['review_pending']=(s.get('audit') or {}).get('status')=='reviewing' or any(dust.audit_due(dust.P(Path(st).parent),s))
                s['progress'] = station_progress.view(st,s)
                s['panel_version'] = 3
                project = jload(Path(st).parent/'project.json', {}) or {}
                rows = jload(Path(st)/'feedback'/'planning.json', {}) or {}
                rows = {im['name']: rows.get(im['name'],{}) for im in project.get('images',[])}
                for row in rows.values():
                    if row.get('scan'): row['scan']['format']=scan_plan.current_format(row['scan'])
                import film_formats
                s['inputs']=[dict({k:im.get(k) for k in ('name','input_format','polarity','detected_polarity','confidence','reason','confirmed','output_ext','pages','input_bits')},locked=film_formats.locked_input(im),legacy_negative=film_formats.legacy_negative(im)) for im in project.get('images',[]) if im.get('input_format')]
                s['scans'] = rows
                s['estimates'] = scan_plan.estimates(rows,(s['progress'] or {}).get('timings',[]),s.get('reviewer'),project.get('workers',6))
                import sample_project
                s['sample_health'] = sample_project.health(Path(st).parent, project.get('images',[]))
                s['filenames'] = output_names.previews(Path(st).parent,project.get('images',[]),rows,s)
                s['panel_off'] = jload(Path(st)/'feedback'/'panel.json',{}).get('off',False)
                s['batch'] = {'images': [{k: i.get(k) for k in ('name', 'width', 'height', 'regions', 'levels', 'built', 'pending', 'thumb', 'versions')} for i in b['images']]}
                s['agent'] = jload(os.path.join(st, 'feedback', 'agent.json'), {}).get('id'); s['ui'] = ui_load(st)
                try:
                    sample = os.stat(os.path.join(samples, 'sample.json'))
                    s['sample_version'] = f'{sample.st_mtime_ns}-{sample.st_size}'
                except OSError: s['sample_version'] = None
                s['skill'] = os.path.abspath(os.path.join(HERE, '..')); s['project'] = os.path.dirname(st); return self.js(s)
            m = re.match(r'/agents/((?:%s)(?:-chip)?\.(mp4|jpg|png))$' % '|'.join(AGENTS), self.path.split('?')[0])
            if m: return self.agent_file(m.group(1), m.group(2))
            return self.static_file(route)
        def do_HEAD(self):
            if not self.local(): return
            route=unquote(urlsplit(self.path).path)
            if route.startswith('/api/sample'): return self.sample_file(route)
            if route.startswith('/agents/'): return self.do_GET()
            return self.static_file(route)
        def do_POST(self):
            if not self.local(): return
            if self.headers.get('Origin') and self.headers['Origin'] != 'http://' + self.headers['Host']: return self.js({'error': 'cross-origin'}, 403)
            try: body = json.loads(self.rfile.read(min(int(self.headers.get('Content-Length', 0)), 4 << 20)) or b'{}')
            except Exception: return self.js({'error': 'bad json'}, 400)
            if not isinstance(body, dict): return self.js({'error': '请求体须为 JSON 对象。'}, 400)
            p = self.path.split('?')[0]
            if p=='/api/input':
                import film_formats
                root=Path(st).parent
                with locked(st,'.build.lock'), locked(str(root/'work'/'示意')), locked(st), locked(st,'.project.lock'):
                    proj=jload(root/'project.json',{})
                    images=proj.get('images',[])
                    if body.get('all'):
                        # ①“全部是负片 / 全部是正片”：一次确认整批，已开工的图保持原样。
                        polarity=body.get('polarity')
                        if polarity not in ('negative','positive'): return self.js({'error':'正负片选项无效'},400)
                        kept=[i['name'] for i in images if i.get('input_format') and film_formats.locked_input(i)]
                        for i in images:
                            if i.get('input_format') and not film_formats.locked_input(i): film_formats.confirm(i,polarity,root)
                        jsave(root/'project.json',proj)
                        return self.js({'ok':True,'kept':kept})
                    im=next((i for i in images if i['name']==body.get('name')),None)
                    if not im or not im.get('input_format'): return self.js({'error':'找不到这张输入图'},400)
                    if film_formats.locked_input(im):
                        return self.js({'error':'已经开始修补；更改极性或输出格式请另建项目。'},409)
                    polarity=body.get('polarity')
                    choice=body.get('output')
                    if polarity not in (None,'negative','positive') or choice not in (None,'original','tiff'):
                        return self.js({'error':'正负片或输出选项无效'},400)
                    kind=im['input_format'].lower()
                    if choice and kind not in film_formats.LOSSY: return self.js({'error':'该格式使用无损输出'},400)
                    if polarity: film_formats.confirm(im,polarity,root)
                    if choice:
                        im['output_ext']='.'+kind if choice=='original' else '.tiff'
                        im['output_bits']=im['input_bits'] if choice=='original' else 16
                        reserved={output_names.current(i).casefold() for i in images if i is not im}
                        im['output_file']=output_names.choose(root/'成片',im,{},None,None,[],reserved,own=False)
                    jsave(root/'project.json',proj)
                return self.js({'ok':True})
            with locked(st):
                b, s = load(st); names = [i['name'] for i in b['images']]
                if p == '/api/reviewer_prompt':
                    msg = body.get('text')
                    if not s.get('reviewer') or body.get('settings') != prompt_settings(s):
                        return self.js({'error': '选择已经改变，请刷新页面。'}, 409)
                    try: size = len(msg.encode('utf-8')) if isinstance(msg, str) else 0
                    except UnicodeEncodeError: size = 0
                    if not 0 < size <= 65536 or not msg.strip():
                        return self.js({'error': '复核说明须为 1 至 65536 字节的文字。'}, 400)
                    write_text(os.path.join(st, 'feedback', 'reviewer_prompt.md'), msg)
                    s['prompt_settings'] = prompt_settings(s)
                    jsave(paths(st)[1], s)
                    return self.js({'ok': True})
                if p == '/api/image':
                    n = body.get('name')
                    if n not in names or body.get('verdict') not in (None, 'pass', 'fix'): return self.js({'error': 'unknown image or verdict'}, 400)
                    ent = [i for i in b['images'] if i['name'] == n][0]
                    if 'level' in body and ent.get('pending') and s.get('started') and (int(body['level']) if body['level'] in (1, 2, 3, 4) else None) != s['images'].get(n, {}).get('level'):
                        return self.js({'error': 'already being processed at the level chosen on the start page; change it when you review this image'}, 409)
                    im = s['images'].get(n, {})
                    if body.get('built') and ent.get('built') and body['built'] != ent['built']:   # a page left open on an older version
                        return self.js({'error': f'这张图已经更新（新版 {ent["built"]}），你看的是旧版。请刷新页面再看这一张。', 'stale': True}, 409)
                    if body.get('verdict') == 'pass' and queued(im): return self.js({'error': f'这张有 {len(queued(im))} 条已采纳的复核意见要返工：先把它们改成“不采纳”，再标通过'}, 409)
                    im['verdict'] = body.get('verdict'); im['updated'] = time.strftime('%Y-%m-%d %H:%M:%S')
                    if s.get('submit_rev'): s['dirty'] = True     # changed after a submission: the page says so until it is submitted again
                    if 'level' in body: im['level'] = int(body['level']) if body['level'] in (1, 2, 3, 4) else None
                    if isinstance(body.get('marks'), list):
                        ms = []
                        for m in body['marks'][:2000]:
                            try: e = {k: int(m[k]) for k in 'xywh'}
                            except Exception: continue
                            e.update(type='damage' if m.get('type') == 'damage' else 'leftover', category=str(m.get('category', 'other'))[:40], category_name=str(m.get('category_name', ''))[:60], note=str(m.get('note', ''))[:2000])
                            if m.get('old'): e['old'] = True
                            if isinstance(m.get('sent'), int): e['sent'] = m['sent']
                            if m.get('result'): e['result'] = str(m['result'])[:300]
                            ms.append(e)
                        im['marks'] = ms
                    s['images'][n] = im; jsave(paths(st)[1], s); return self.js({'ok': True})
                if p == '/api/level':
                    lv = body.get('level'); old = (s.get('level') or {}).get('n'); s['level'] = {'n': int(lv['n']), 'name': str(lv.get('name', ''))[:20]} if isinstance(lv, dict) and 'n' in lv else None
                    if s.get('submit_rev') and (s['level'] or {}).get('n') != old: s['dirty'] = True
                    jsave(paths(st)[1], s); return self.js({'ok': True})
                if p == '/api/filenames':
                    fields = body.get('fields')
                    if not isinstance(fields,list) or any(k not in output_names.FIELDS for k in fields):
                        return self.js({'error':'文件名标注选项无效'},400)
                    s['filename_fields'] = [k for k in output_names.FIELDS if k in fields]
                    jsave(paths(st)[1],s)
                    return self.js({'ok':True})
                if p == '/api/ui': return self.js({'ok': True, 'ui': ui_save(st, body)})
                if p == '/api/reviewer':   # who checks the executor's work (None = nobody)
                    a = body.get('agent')
                    if a not in AGENTS + (None, 'none'): return self.js({'error': 'unknown agent'}, 400)
                    select_reviewer(s, a if a in AGENTS else None)
                    jsave(paths(st)[1], s); return self.js({'ok': True})
                if p == '/api/mode':       # ask: the user decides each suggestion; auto: the executor follows the reviewer
                    m = body.get('mode')
                    if m not in ('ask', 'auto'): return self.js({'error': 'mode is ask or auto'}, 400)
                    if m != s.get('review_mode', 'ask'): s['auto_rounds'] = 0
                    s['review_mode'] = m; s['auto_low'] = bool(body.get('auto_low')); jsave(paths(st)[1], s); return self.js({'ok': True})
                if p == '/api/suggestion':
                    n = body.get('name'); ids = body.get('ids') or ([body['id']] if body.get('id') else []); d = body.get('decision')
                    if n not in names or d not in ('accept', 'reject', None) or not isinstance(ids, list): return self.js({'error': 'unknown image or decision'}, 400)
                    ch = sug_decide(s, n, [str(i) for i in ids], d); jsave(paths(st)[1], s); return self.js({'ok': True, 'changed': ch})
                if p == '/api/start':
                    if not s.get('level'): return self.js({'error': 'choose a level first'}, 400)
                    if body.get('agent') in AGENTS: select_executor(s,body['agent'])
                    s['started'] = s.get('started') or time.strftime('%Y-%m-%d %H:%M:%S'); jsave(paths(st)[1], s); return self.js({'ok': True})
                if p == '/api/executor':   # the user hands the job to another agent: the one waiting now stops (see wait)
                    if body.get('agent') not in AGENTS: return self.js({'error': 'unknown agent'}, 400)
                    select_executor(s,body['agent']); jsave(paths(st)[1], s); return self.js({'ok': True})
                if p == '/api/submit':
                    skip=body.get('skip_review') is True
                    if skip and body.get('reviewer')!=s.get('reviewer'):
                        return self.js({'error':'复核者已变更，请刷新后提交'},409)
                    try: rep,fp=submit(st,skip_review=skip)
                    except ValueError as exc: return self.js({'error':str(exc)},409)
                    return self.js({'ok': True, 'round': rep['round'], 'fix': sum(i['verdict'] == 'fix' for i in rep['images']), 'findings': len(rep['findings'])})
            return self.js({'error': 'not found'}, 404)
    srv = None
    ports = list(range(port,min(65536,port+20))) if port else [0]
    if port==8765:
        old = jload(os.path.join(st,'feedback','server.json'),{}) or {}
        match = re.fullmatch(r'http://127\.0\.0\.1:(\d{1,5})/',old.get('url',''))
        if match and 1024<=int(match[1])<=65535: ports.insert(0,int(match[1]))
        ports.append(0)
    for p in dict.fromkeys(ports):
        try: srv = ThreadingHTTPServer(('127.0.0.1', p), H); break
        except OSError: continue
    if not srv: sys.exit('no free port')
    url = f'http://127.0.0.1:{srv.server_address[1]}/'; jsave(os.path.join(st, 'feedback', 'server.json'), {'url': url, 'pid': os.getpid()})
    print('STATION_URL', url, flush=True)
    if panel:
        threading.Thread(target=lambda: print(station_panel.show(st,url),flush=True),daemon=True).start()
    try: srv.serve_forever()
    except KeyboardInterrupt: pass

def wait(st, timeout, me=None, on_idle=None):
    ack = os.path.join(st, 'feedback', 'ack.json'); t0 = time.time()
    while True:      # every submission has its own revision number, so a resubmission within the same second is still seen
        _, s = load(st); seen = jload(ack, {}).get('rev', 0)
        if me and s.get('executor') and s['executor'] != me: print('STATION_HANDED_OVER to', s['executor'], 'at', s.get('executor_at')); sys.exit(3)
        if s.get('submit_rev', 0) > seen:
            rev = s['submit_rev']; p = os.path.join(st, 'feedback', 'submits', f'rev{rev:03d}.json')
            if not os.path.exists(p): p = os.path.join(st, 'feedback', f'submit_round{s["submitted_round"]}.json')
            r = jload(p, {}); jsave(ack, {'rev': rev, 'round': r.get('round'), 'at': r.get('submitted_at')})
            fx = [i['image'] for i in r.get('images', []) if i['verdict'] == 'fix']; ps = [i['image'] for i in r.get('images', []) if i['verdict'] == 'pass']
            who = f'by the REVIEWER ({r.get("by")}, auto mode: the executor follows it)' if r.get('source') == 'auto' else 'by the user'
            print('STATION_SUBMITTED', who, 'round', r.get('round'), '| pass:', len(ps), '| fix:', len(fx), fx, '| findings:', len(r.get('findings', [])), '| not reviewed:', r.get('not_reviewed'),
                  '| strength:', r.get('strength'), '| ALL PASSED' if r.get('all_passed') else '', '\nFEEDBACK_FILE', p); return
        if on_idle and on_idle(s): return True
        if timeout and time.time() - t0 > timeout: print('STATION_WAIT_TIMEOUT (nothing submitted yet)'); sys.exit(2)
        time.sleep(2)

def status(st):
    b, s = load(st); a = s.get('audit') or {}
    print('round', s['round'], '| submitted round', s['submitted_round'], '| strength', s.get('level'), '| executor', s.get('executor'), '| reviewer', s.get('reviewer'), s.get('review_mode', 'ask'),
          f"| review round {a.get('round', 0)} {a.get('status', 'idle')}")
    for i in b['images']:
        im = s['images'].get(i['name'], {}); G = im.get('sugs', [])
        print(f"{i['name']}: {im.get('verdict') or 'not reviewed'}, marks {sum(not m.get('old') for m in im.get('marks', []))}, repaired regions {i['regions']}, "
              f"suggestions {len(G)} (undecided {len(undecided(im))}, accepted {len(queued(im))}, sent {sum(g['state'] == 'sent' for g in G)}, reworked {sum(g['state'] == 'done' for g in G)})")

if __name__ == '__main__':
    a = sys.argv[1:]
    if len(a) < 2: sys.exit(__doc__)
    opt = lambda k, d: (a[a.index(k) + 1] if k in a else d)
    if a[0] == 'add' and len(a) >= 4:
        try: add(a[1], a[2], a[3], a[4] if len(a) > 4 else None)
        except LeaseLost as lost:
            print('HANDED OVER：', lost, flush=True); sys.exit(3)
    elif a[0] == 'serve': serve(a[1], int(opt('--port', 8765)), '--no-panel' not in a)
    elif a[0] == 'wait': wait(a[1], float(opt('--timeout', 0)), opt('--me', None))
    elif a[0] == 'status': status(a[1])
    else: sys.exit(__doc__)
