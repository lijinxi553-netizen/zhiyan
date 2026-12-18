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
AUTOSTART_FLAG = DATA_DIR / 'qq-native-autostart.off'
HIDDEN = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
BOOT_TIMEOUT = 40        # 拉起后等待 WebUI 端口就绪的秒数
FAIL_COOLDOWN = 600      # 启动失败后暂停自动重拉的秒数
_lock = threading.Lock()
_launch_at = 0.0
_cooldown_until = 0.0
_fail_reason = ''

_FAIL_HINT = (
    '便携版 QQ 启动失败：外壳自检没通过（通常会弹「文件已损坏，请重新安装QQ」）。'
    '已暂停自动重启，避免反复弹框。处理办法：彻底结束 QQ 进程后重装 runtime\\qq 便携包，'
    '或改用「导入聊天文件」。'
)


def enabled():
    return os.name == 'nt' and (ROOT / 'QQ.exe').is_file()


def autostart_blocked():
    """磁盘开关：存在即禁止自动拉起便携版 QQ（避免壳自检框反复弹出）。"""
    return AUTOSTART_FLAG.exists()


def port_in_use(port):
    with socket.socket() as client:
        client.settimeout(0.3)
        return client.connect_ex(('127.0.0.1', port)) == 0


def stop():
    global _launch_at, _cooldown_until, _fail_reason
    with _lock:
        _stop()
        _launch_at = 0.0
        _cooldown_until = 0.0
        _fail_reason = ''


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
    if autostart_blocked():
        raise RuntimeError(
            '便携版 QQ 自动拉起已关闭：它的壳每次启动都会弹「文件已损坏」自检框。'
            '需要联网接群时先修好 runtime\\qq 便携包，再删除 backend\\data\\qq-native-autostart.off。'
        )
    with _lock:
        if time.monotonic() < _cooldown_until:
            raise RuntimeError(_fail_reason or _FAIL_HINT)
        if time.monotonic() - _launch_at < 20:
            return
        _start()
        _launch_at = time.monotonic()


def _watch(proc):
    """拉起后盯端口：40 秒起不来就进入冷却期，不再自动重拉。"""
    global _cooldown_until, _fail_reason
    deadline = time.monotonic() + BOOT_TIMEOUT
    while time.monotonic() < deadline:
        if port_in_use(WEBUI_PORT):
            _cooldown_until = 0.0
            _fail_reason = ''
            return
        if proc.poll() is not None:
            time.sleep(1.0)
            break
        time.sleep(1.5)
    _cooldown_until = time.monotonic() + FAIL_COOLDOWN
    _fail_reason = _FAIL_HINT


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
    proc = subprocess.Popen(
        [str(ROOT / 'QQ.exe'), f'--user-data-dir={PROFILE}'],
        cwd=ROOT, env=env, creationflags=HIDDEN,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    threading.Thread(target=_watch, args=(proc,), name='qq-native-watch', daemon=True).start()
