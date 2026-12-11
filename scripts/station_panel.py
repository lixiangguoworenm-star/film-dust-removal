"""为一个复查站复用一个独立窗口，只接收本站的回环地址。"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
from urllib.parse import urlsplit

import review_station as station


def screen():
    # AppKit 的点与 Chromium 的窗口参数同单位。将左下原点转换为主屏左上原点。
    if sys.platform == 'darwin':
        script = """ObjC.import('AppKit'); const s=$.NSScreen.mainScreen, r=s.visibleFrame;
        const top=$.NSScreen.screens.objectAtIndex(0).frame.size.height;
        [r.origin.x,top-r.origin.y-r.size.height,r.size.width,r.size.height].map(Math.round).join(',')"""
        try:
            raw = subprocess.check_output(['/usr/bin/osascript', '-l', 'JavaScript', '-e', script],
                                          text=True, stderr=subprocess.DEVNULL, timeout=4)
            x, y, w, h = map(int, raw.strip().split(','))
            if w > 0 and h > 0:
                return x, y, w, h
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    if os.name == 'nt':
        import ctypes
        from ctypes.wintypes import RECT
        area = RECT()
        if ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(area), 0):
            return area.left, area.top, area.right-area.left, area.bottom-area.top
    return 0, 0, 1440, 900


def chromium():
    if 'DUST_PANEL_BROWSER' in os.environ:
        return shutil.which(os.environ['DUST_PANEL_BROWSER'])
    if sys.platform == 'darwin':
        for base in (Path('/Applications'), Path.home() / 'Applications'):
            for name in ('Google Chrome', 'Microsoft Edge', 'Chromium', 'Brave Browser'):
                path = base / (name + '.app') / 'Contents/MacOS' / name
                if os.access(path, os.X_OK):
                    return str(path)
    if os.name == 'nt':
        for key in ('PROGRAMFILES', 'PROGRAMFILES(X86)', 'LOCALAPPDATA'):
            for name in ('Google/Chrome/Application/chrome.exe', 'Microsoft/Edge/Application/msedge.exe'):
                path = Path(os.environ.get(key, '')) / name
                if path.is_file():
                    return str(path)
    return next((p for name in ('google-chrome', 'chromium', 'chromium-browser', 'microsoft-edge')
                 for p in [shutil.which(name)] if p), None)


def alive(pid):
    if not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == 'nt':
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        if handle:
            ctypes.windll.kernel32.CloseHandle(handle)
        return bool(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def process_start(pid):
    """同一个 pid 被系统重新分配时，旧窗口记录失效。"""
    if os.name != 'nt' and alive(pid):
        try:
            return subprocess.check_output(['ps', '-p', str(pid), '-o', 'lstart='],
                                           text=True, stderr=subprocess.DEVNULL, timeout=2).strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return ''


def show(st, url, *, explicit=False):
    if not url:
        return '复查站尚未取得本机地址。'
    parsed = urlsplit(url)
    if parsed.scheme != 'http' or parsed.hostname != '127.0.0.1' or parsed.username or parsed.password:
        return '复查站地址无效。'
    mode = os.environ.get('DUST_PANEL', 'auto').lower()
    feedback = Path(st, 'feedback')
    with station.locked(st):
        if mode == 'off' or not station.ui_load(st).get('panel', True):
            return '已关闭自动弹窗。复查页 ' + url
        control = station.jload(feedback / 'panel.json', {})
        if control.get('off') and mode != 'browser':
            return '本项目使用内置面板或链接。复查页 ' + url
        if (os.environ.get('SSH_CONNECTION') or os.environ.get('SSH_TTY') or
                (sys.platform not in ('darwin', 'win32') and not (os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY')))):
            return '当前没有本地图形会话，请打开复查页 ' + url
        marker = feedback / 'panel-window.json'
        old = station.jload(marker, {})
        pid = old.get('pid')
        live = alive(pid) and (not old.get('start') or old['start'] == process_start(pid))
        if old.get('url') == url and (live and old.get('kind') == 'chromium'):
            return '沿用已打开的复查窗口。' + url
        if live and old.get('url') != url:
            # 端口被占用后站址可能改变。只结束能核对启动时间及专用资料目录的旧窗口。
            expected = '--user-data-dir=' + str((feedback/'panel-profile').resolve())
            if os.name=='nt' or not old.get('start'):
                return '站点地址已改变，请在原复查窗口打开 '+url
            try:
                argv = subprocess.check_output(['ps','-p',str(pid),'-o','command='],text=True,timeout=2)
                if expected not in argv:
                    return '站点地址已改变，请在原复查窗口打开 '+url
                import signal, time
                os.kill(pid,signal.SIGTERM)
                for _ in range(25):
                    if not alive(pid): break
                    time.sleep(.08)
                if alive(pid): return '请在原复查窗口中打开新地址 '+url
            except (OSError,subprocess.SubprocessError):
                return '请在原复查窗口中打开新地址 '+url
        browser = chromium()
        if browser:
            x, y, width, height = screen()
            w = min(width, max(720, round(width * .4)))
            profile = feedback / 'panel-profile'
            profile.mkdir(exist_ok=True)
            args = [browser, '--app=' + url, '--user-data-dir=' + str(profile.resolve()),
                    f'--window-position={x+width-w},{y}', f'--window-size={w},{height}',
                    '--no-first-run', '--no-default-browser-check', '--disable-background-networking',
                    '--disable-component-update', '--disable-sync', '--disable-extensions']
            try:
                with (feedback / 'panel.log').open('ab') as log:
                    child = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                             start_new_session=os.name != 'nt')
                try:
                    code = child.wait(timeout=.7)
                except subprocess.TimeoutExpired:
                    code = None
                if code is None or (code == 0 and live):
                    pid = child.pid if code is None else pid
                    station.jsave(marker, dict(kind='chromium', url=url, pid=pid, start=process_start(pid),
                                               profile=str(profile), bounds=[x+width-w, y, w, height]))
                    return '已打开右侧复查窗口。' + url
            except (OSError, subprocess.SubprocessError):
                pass
        return '未能打开项目专用浏览器，请手动打开复查页 '+url
