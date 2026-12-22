"""Isolated QCE runtime. No access to the Windows QQ installation or chat cache."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

from ..config import DATA_DIR
from . import qq_native

IMAGE = 'ghcr.io/shuakami/napcat-qce@sha256:e8ef4cd1b7573752a9cf861e10669d0a4212a9070d9b869f0678d04f0890e754'
NAME = 'zhiyan-qce'
ROOT = DATA_DIR / 'qce-runtime'
_lock = threading.Lock()
_busy = False
_error = ''


def _engine_ready():
    try: return _run(['info', '--format', '{{.ServerVersion}}'], timeout=5).returncode == 0
    except (OSError, subprocess.TimeoutExpired): return False


def _open_desktop():
    candidates = [Path(os.environ.get('ProgramFiles', 'C:/Program Files')) / 'Docker/Docker/Docker Desktop.exe',
                  Path(os.environ.get('LOCALAPPDATA', '')) / 'Programs/DockerDesktop/Docker Desktop.exe']
    executable = next((p for p in candidates if p.is_file()), None)
    if not executable: raise RuntimeError('没有找到 Docker Desktop，请先安装，之后就能自动启动')
    startup = subprocess.STARTUPINFO() if os.name == 'nt' else None
    if startup:
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = 0
    subprocess.Popen([str(executable)], startupinfo=startup,
                     creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _bootstrap():
    global _busy, _error
    try:
        if not _engine_ready():
            _error = '正在自动打开 Docker Desktop，等待引擎就绪后会继续启动 QQ，无需重复点击'
            _open_desktop()
            deadline = time.monotonic() + 180
            while not _engine_ready():
                if time.monotonic() >= deadline:
                    raise RuntimeError('Docker 启动时间较长，请查看是否有首次使用确认窗口，确认后再试')
                time.sleep(2)
        _error = 'Docker 已就绪，正在连接隔离 QQ 服务'
        _prepare()
        if not _error or _error == 'Docker 已就绪，正在连接隔离 QQ 服务':
            _error = 'QQ 服务已启动，正在检查登录；未登录时会自动准备二维码'
    except Exception as exc:
        _error = str(exc)[:200]
    finally:
        with _lock: _busy = False


def _run(args: list[str], timeout=20):
    if qq_native.enabled():
        if args == ['restart', NAME]:
            qq_native.stop()
            time.sleep(1)
            qq_native.start()
            return subprocess.CompletedProcess(args, 0)
        raise RuntimeError('此操作需要 Docker 版 QQ')
    return subprocess.run(['docker', *args], capture_output=True, text=True,
                          encoding='utf-8', errors='replace', timeout=timeout,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


def _container():
    if qq_native.enabled():
        return {'State': {'Running': True}} if qq_native.port_in_use(qq_native.WEBUI_PORT) else None
    r = _run(['inspect', NAME])
    if r.returncode:
        return None
    data = json.loads(r.stdout)[0]
    if data.get('Config', {}).get('Labels', {}).get('zhiyan.managed') != 'true':
        raise RuntimeError('容器名称已被其他程序使用，请勿重复创建')
    return data


def mounted_file(destination: str, filename: str) -> Path | None:
    if qq_native.enabled() or not shutil.which('docker'):
        return None
    try:
        container = _container() or {}
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired):
        return None
    for mount in container.get('Mounts', []):
        if mount.get('Type') == 'bind' and mount.get('Destination') == destination:
            source = Path(mount.get('Source') or '')
            if source.is_absolute():
                path = source / filename
                if path.is_file():
                    return path
    return None


def state() -> dict:
    return {'mode': 'native' if qq_native.enabled() else 'docker', 'pending': _busy, 'message': _error,
            'login_url': f'http://127.0.0.1:{qq_native.WEBUI_PORT if qq_native.enabled() else 6100}/webui/',
            'qr_url': '/api/qq-exporter/qrcode'}


def _prepare():
    global _busy, _error
    try:
        existing = _container()
        if existing:
            if not existing.get('State', {}).get('Running'):
                r = _run(['start', NAME], timeout=60)
                if r.returncode: raise RuntimeError('隔离导出服务启动失败，请检查 Docker Desktop')
            return
        if _run(['image', 'inspect', IMAGE]).returncode:
            r = _run(['pull', IMAGE], timeout=1200)
            if r.returncode: raise RuntimeError('导出环境下载失败，请检查网络后重试')
        args = ['run', '-d', '--name', NAME, '--label', 'zhiyan.managed=true',
                '--restart', 'unless-stopped', '--platform', 'linux/amd64',
                '-p', '127.0.0.1:40653:40653', '-p', '127.0.0.1:6100:6099']
        for folder, target in [('session', '/app/.config/QQ'), ('data', '/app/.qq-chat-exporter'), ('config', '/app/napcat/config')]:
            path = ROOT / folder
            path.mkdir(parents=True, exist_ok=True)
            args.extend(['--mount', f'type=bind,source={path.resolve()},target={target}'])
        r = _run([*args, IMAGE], timeout=90)
        if r.returncode: raise RuntimeError('隔离导出服务创建失败，请检查 40653、6100 端口是否被占用')
    except Exception as exc:
        _error = str(exc)[:200]
    finally:
        with _lock: _busy = False


def start() -> dict:
    if os.environ.get('ZHIYAN_WEB_ONLY') == '1':
        return {'ok': False, 'pending': False, 'message': '云端网页版不启动QQ，连接账号请在电脑端操作'}
    global _busy, _error
    from .qq_exporter import DEFAULT_BASE, ping
    if _busy:
        return {**state(), 'ok': True}
    if ping(DEFAULT_BASE).get('ok'):
        return {**state(), 'ok': True, 'pending': False, 'message': '导出服务已运行，直接连接即可，无需重复启动'}
    if qq_native.enabled():
        try:
            qq_native.start()
            return {**state(), 'ok': True, 'pending': not qq_native.port_in_use(qq_native.WEBUI_PORT),
                    'message': 'QQ 正在准备，首次连接请用手机 QQ 扫码'}
        except Exception as exc:
            return {**state(), 'ok': False, 'message': str(exc)}
    if not shutil.which('docker'):
        return {**state(), 'ok': False, 'message': '旧启动器与当前 QQ 不兼容，已停止调用。请使用 Docker Desktop 隔离导出，或直接导入聊天文件。'}
    with _lock:
        if not _busy:
            _busy = True
            _error = '正在自动准备 Docker 和 QQ 登录服务，无需手动打开 Docker'
            threading.Thread(target=_bootstrap, name='qce-isolated-start', daemon=True).start()
    return {**state(), 'ok': True, 'pending': True,
            'message': _error}


def qrcode() -> Path:
    if qq_native.enabled():
        from . import napcat
        login = napcat.login_state()
        image = qq_native.ROOT / 'cache' / 'qrcode.png'
        if login.get('phase') == 'waiting_qrcode' and image.is_file():
            return image
        raise RuntimeError('请等待 QQ 生成二维码')
    ROOT.mkdir(parents=True, exist_ok=True)
    target = ROOT / 'login.png'
    # Copy only the newly-created runtime's login QR; never inspect Windows QQ data.
    existing = _container()
    if not existing or not existing.get('State', {}).get('Running'):
        raise RuntimeError('隔离导出服务尚未运行')
    r = _run(['cp', f'{NAME}:/app/napcat/cache/qrcode.png', str(target)])
    if r.returncode or not target.exists():
        raise RuntimeError('二维码尚在生成，请稍后刷新')
    return target


def refresh_qrcode() -> None:
    import hashlib
    import httpx
    config = json.loads((ROOT / 'config' / 'webui.json').read_text(encoding='utf-8-sig'))
    token = config.get('token') or ''
    with httpx.Client(base_url='http://127.0.0.1:6100/api', timeout=20, trust_env=False) as client:
        response = client.post('/auth/login', json={'hash': hashlib.sha256((token + '.napcat').encode()).hexdigest()})
        response.raise_for_status()
        credential = (response.json().get('data') or {}).get('Credential')
        if not credential: raise RuntimeError('隔离登录服务尚未就绪，请稍后重试')
        result = client.post('/QQLogin/RefreshQRcode', json={}, headers={'Authorization': 'Bearer ' + credential})
        result.raise_for_status()
        if result.json().get('code') != 0:
            raise RuntimeError('无法刷新二维码，账号可能已登录，请检查群列表')
