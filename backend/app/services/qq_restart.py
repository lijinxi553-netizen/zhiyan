"""Explicit restart of this project's managed QQ container, preserving data."""
import json
import os
import threading
import time
from ..config import DATA_DIR

_lock = threading.RLock()
_state = {'pending': False, 'phase': 'idle', 'message': '', 'started_at': 0}
_file = DATA_DIR / 'qq-manual-restart.json'


def status():
    with _lock:
        return dict(_state)


def _update(**values):
    with _lock:
        _state.update(values)


def request():
    if os.environ.get('ZHIYAN_WEB_ONLY') == '1':
        return {**status(), 'phase': 'web_only', 'message': '云端网页版不运行QQ服务，请在电脑端重启QQ'}
    with _lock:
        if _state['pending']:
            return status()
        try: last = float(json.loads(_file.read_text(encoding='utf-8')).get('started_at', 0))
        except (OSError, ValueError, TypeError): last = 0
        remaining = max(0, int(180 - (time.time() - last)))
        if remaining:
            return {**status(), 'message': f'刚刚重启过，请等待约{remaining}秒，避免反复登录。'}
        _update(pending=True, phase='checking', message='正在检查QQ服务，请勿重复点击')
        threading.Thread(target=_worker, name='qq-manual-restart', daemon=True).start()
        return status()


def _worker():
    from . import napcat, qq_exporter_runtime as runtime, companion, connection_recovery
    try:
        login = napcat.login_state()
        if login.get('needs_user_action'):
            _update(phase='blocked', message=login['error'])
            return
        container = runtime._container()  # Verifies the ownership label.
        if not container:
            runtime.start()
            _update(phase='starting', message='正在准备隔离QQ环境，稍后自动检查登录')
            return
        started = time.time()
        _file.parent.mkdir(parents=True, exist_ok=True)
        _file.write_text(json.dumps({'started_at': started}), encoding='utf-8')
        _update(phase='restarting', started_at=started, message='正在重启QQ服务，聊天记录和登录资料会保留')
        result = runtime._run(['restart', runtime.NAME], timeout=75)
        if result.returncode:
            raise RuntimeError('QQ服务暂未重启成功，请检查Docker是否正常运行。')
        with napcat._qr_lock:
            napcat._qr.update(url='', ready_at=0, last_attempt=0)
        napcat._configured_uin = ''
        companion._seen.clear()
        companion._drawings.clear()
        _update(phase='completed', message='QQ服务已重启，正在检查登录；需要时请扫码。')
        connection_recovery.record('手动重启QQ服务完成')
    except Exception:
        _update(phase='failed', message='重启暂未完成，请检查Docker连接；原有聊天记录和登录资料未删除。')
    finally:
        _update(pending=False)
