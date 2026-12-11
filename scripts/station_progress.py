"""由命令和图像工作进程发布真实节点。子进程只往管道报数，单张图的快照限频。"""
import json
import os
from pathlib import Path
import statistics
import threading
import time

import review_station as station
from station_panel import alive

PREFIX = 'DUST_PROGRESS '
PHASES = {'import': '导入', 'sample': '取样', 'process': '处理', 'review': '等你审片',
          'rework': '返工', 'audit': '复核者检查', 'delivery': '交付'}


def emit(step, percent, done=0, total=0, detail=''):
    if os.environ.get('DUST_REPORT_STEPS') == '1':
        print(PREFIX + json.dumps([step, percent, done, total, detail], ensure_ascii=False), flush=True)


def path(st):
    return Path(st) / 'feedback' / 'progress.json'


def update(st, fn):
    with station.locked(st):
        data = station.jload(path(st), {}) or {}
        now = time.time()
        fn(data, now)
        data.update(at=time.strftime('%H:%M:%S'), updated=now)
        station.jsave(path(st), data)


def append_event(data, now, message):
    events = data.setdefault('events', [])
    events.append(dict(at=now, text=message))
    del events[:-50]


def event(st, message, **values):
    def change(data, now):
        data.update(values)
        append_event(data, now, message)
    update(st, change)


def phase(st, key, stage, detail, *, active=False, executor=None, **legacy):
    def change(data, now):
        history = data.setdefault('phases', [])
        if not history or history[-1]['key'] != key or (history[-1].get('end') and active):
            if history and not history[-1].get('end'):
                last = history[-1]
                last.update(end=now, seconds=round(now-last['start'], 3))
            history.append(dict(key=key, label=PHASES[key], start=now))
        if (key, detail) != (data.get('phase'), data.get('detail')):
            append_event(data, now, detail)
        data.update(phase=key, stage=stage, detail=detail, active=active, pid=os.getpid() if active else None,
                    error=None, **legacy)
        if active:
            data['active_start'] = now
        if executor:
            data['executor'] = executor
            data['executor_generation']=station.load(st)[1].get('executor_generation')
        if stage == 'delivered':
            last = history[-1]
            if not last.get('end'):
                last.update(end=now, seconds=round(now-last['start'], 3))
    update(st, change)


def failure(st, message, *, reviewer=False):
    def change(data, now):
        # 拒绝操作（如错角色、未验收交付）不应掩盖另一个正在运行的命令。
        owner = data.get('review_command_pid') if reviewer else data.get('pid')
        if owner != os.getpid():
            return
        data['review_error' if reviewer else 'error'] = message
        if not reviewer:
            data['active'] = False
        append_event(data, now, '出错：' + message)
    update(st, change)


def reviewer(st, name, action, message=None):
    def change(data, now):
        data.update(review_actor=name, review_activity=action, review_command_pid=os.getpid(), review_error=None)
        if message:
            append_event(data, now, message)
    update(st, change)


class Picture:
    """每个工作周期的分母固定。短步骤合并进下一次快照，完成时结清。"""
    def __init__(self, st, image, cycle):
        self.st, self.image, self.cycle = st, image, cycle
        self.owner=station.load(st)[1].get('executor_generation')
        self.record = dict(cycle=cycle, start=time.time(), percent=0, steps=[])
        old = (station.jload(path(st),{}) or {}).get('files',{}).get(image,{})
        if old.get('cycle')==cycle and old.get('percent',100)<100:
            self.record = dict(old)
            self.record.pop('finished',None)
        self.last_write = time.monotonic() - max(0,time.time()-old.get('updated',0))
        self.last_label = None

    def tick(self, step, percent, done=0, total=0, detail=''):
        now = time.time()
        item = self.record
        if self.last_label != step:
            if self.last_label:
                item['steps'][-1]['seconds'] = round(now-item['step_start'], 3)
            self.last_label = step
            item['steps'].append(dict(step=step, start=now))
            item['step_start'] = now
        item.update(step=step, percent=max(item['percent'], min(100, int(percent))), detail=detail,
                    done=done, total=total, updated=now, eta=None)
        if total > done > 0:
            item['eta'] = round((now-item['step_start']) * (total-done)/done, 1)
        if time.monotonic()-self.last_write >= 1:
            self.flush()

    def flush(self, message=None):
        def change(data, now):
            if station.load(self.st)[1].get('executor_generation')!=self.owner: return
            files = data.setdefault('files',{})
            if files.get(self.image,{}).get('updated',0) > self.record.get('updated',0):
                return
            files[self.image] = self.record
            data['heartbeat'] = now
            if message:
                append_event(data, now, message)
        update(self.st, change)
        self.last_write = time.monotonic()

    def finish(self, label, percent=100):
        # 一个终态与事件一并写入，即使这张小图不到一秒就处理完也不会丢失。
        now = time.time()
        if self.record['steps']:
            self.record['steps'][-1]['seconds'] = round(now-self.record['step_start'], 3)
        self.record.update(step=label, percent=max(self.record['percent'], percent),
                           updated=now, finished=now, eta=None, done=0, total=0, detail='')
        remaining = 1-(time.monotonic()-self.last_write)
        message = self.image + ' · ' + label
        if remaining>0:
            # 与下一张图并行。短步骤合并为终态，退出前线程负责最后一次落盘。
            threading.Timer(remaining,self.flush,args=(message,)).start()
        else:
            self.flush(message)


def view(st, state, data=None):
    """查询时计算运行状态，不为时钟和进程检查反复写盘。"""
    data = station.jload(path(st), {}) if data is None else data
    if not data:
        return data
    now = time.time()
    data['executor_alive'] = alive(data['pid']) if data.get('pid') else None
    ownership_changed=(state.get('executor') and data.get('executor') and
                       (state['executor']!=data['executor'] or
                        ('executor_generation' in data and state.get('executor_generation')!=data['executor_generation'])))
    data['executor_switched']=bool(ownership_changed and data.get('active'))
    h = state.get('handoff') or {}
    rv = state.get('reviewer')
    a = state.get('audit') or {}
    command = data.get('review_command_pid') if rv == data.get('review_actor') else None
    data['reviewer_alive'] = alive(h['pid']) if rv and h.get('pid') else (True if rv and alive(command) else None)
    if rv:
        if a.get('status') == 'reviewing':
            activity = '复验中' if a.get('rechecks') else '看检查图'
        elif a.get('status') in ('closed', 'done'):
            activity = '已交意见'
        else:
            activity = '等待'
        data['reviewer_activity'] = activity
    alert = data.get('error') or (data.get('review_error') if rv == data.get('review_actor') else None)
    if data.get('active') and data.get('executor_alive') is False:
        alert = '执行进程已退出，进度已中断'
    if data['executor_switched']:
        alert='执行者已切换，旧任务正在停止' if data['executor_alive'] else '执行者已切换，旧任务已停止'
    if rv and h.get('pid') and data['reviewer_alive'] is False and a.get('status','idle') in ('idle','reviewing'):
        alert = '复核进程已退出，本轮复核尚未结束'
    if rv and h.get('manual') and h.get('notified'): alert=h['manual']
    image = (data.get('files') or {}).get(data.get('image'), {})
    if data.get('active') and not alert:
        start = data.get('active_start',data.get('updated',now))
        step = image.get('step') if image.get('updated',0)>=start and not image.get('finished') else None
        durations = [s['seconds'] for f in data.get('files', {}).values()
                     for s in f.get('steps', []) if s.get('step') == step and s.get('seconds', 0) > 0]
        limit = max(15, 3*statistics.median(durations)) if durations else 300
        if now-max(start,image.get('updated',0), data.get('heartbeat',0)) > limit:
            alert = '可能卡住了，这一步持续没有新进度'
    data['alert'] = alert
    return data

