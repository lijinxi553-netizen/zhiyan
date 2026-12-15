"""Process lifecycle for the bundled Windows QQ client."""
import json
import os
import secrets
import socket
import subprocess
import threading
import time
from pathlib import Path

from ..config import DATA_DIR, PROJECT_DIR

ROOT = PROJECT_DIR / 'runtime' / 'qq'
PROFILE = DATA_DIR / 'native-qq-profile'
WEBUI_PORT = 16100
ONEBOT_PORT = 13000
WEBUI_CONFIG = ROOT / 'config' / 'webui.json'
HIDDEN = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
_lock = threading.Lock()
_launch_at = 0.0


def enabled():
    return os.name == 'nt' and (ROOT / 'QQ.exe').is_file()


def port_in_use(port):
    with socket.socket() as client:
        client.settimeout(0.3)
        return client.connect_ex(('127.0.0.1', port)) == 0


def stop():
    global _launch_at
    with _lock:
        _stop()
        _launch_at = 0.0


def _stop():
    script = PROJECT_DIR / 'scripts' / 'stop-native-qq.ps1'
    result = subprocess.run(
        ['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(script)],
        check=False, timeout=20, creationflags=HIDDEN,
    )
    if result.returncode:
        raise RuntimeError('无法停止本项目的 QQ 进程')


def start():
    global _launch_at
    with _lock:
        if time.monotonic() - _launch_at < 20:
            return
        _start()
        _launch_at = time.monotonic()


def _start():
    from . import napcat

    if port_in_use(WEBUI_PORT):
        napcat.webui('/api/QQLogin/CheckLoginStatus', timeout=4)
        return
    if port_in_use(ONEBOT_PORT):
        raise RuntimeError('QQ 服务端口被占用。请关闭其他正在运行的便携版，再点击连接。')
    roaming = PROFILE / 'AppData' / 'Roaming'
    local = PROFILE / 'AppData' / 'Local'
    for directory in (roaming, local, PROFILE / 'Documents'):
        directory.mkdir(parents=True, exist_ok=True)
    WEBUI_CONFIG.parent.mkdir(parents=True, exist_ok=True)
    if not WEBUI_CONFIG.exists():
        WEBUI_CONFIG.write_text(json.dumps({
            'host': '127.0.0.1', 'port': WEBUI_PORT,
            'token': secrets.token_urlsafe(32), 'autoLoginAccount': '',
        }), encoding='utf-8')
    env = {
        **os.environ,
        'APPDATA': str(roaming),
        'LOCALAPPDATA': str(local),
        'USERPROFILE': str(PROFILE),
        'HOME': str(PROFILE),
    }
    subprocess.Popen(
        [str(ROOT / 'QQ.exe'), f'--user-data-dir={PROFILE}'],
        cwd=ROOT, env=env, creationflags=HIDDEN,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
