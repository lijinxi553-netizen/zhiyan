"""QQ 掉线自愈：有本站保存过的会话时优先“快速登录”，不用每次手动扫码。

原则：
- 只有容器里存在可用的快速登录会话（同一个号之前扫过码）才尝试；
- 只登录上次用过的那个号，不擅自换号；
- 失败就退回扫码，不反复重试（默认 5 分钟一次，风险控制时不尝试）。
"""
from __future__ import annotations

import json
import os
import threading
import time

from ..config import DATA_DIR
from . import napcat

_lock = threading.Lock()
_state = {'last_attempt': 0.0, 'last_result': '', 'uin': ''}
_FILE = DATA_DIR / 'qq-autologin.json'
_MIN_GAP = 300  # 两次自动恢复之间至少 5 分钟


def last_uin() -> str:
    try:
        return str(json.loads(_FILE.read_text(encoding='utf-8')).get('uin') or '')
    except (OSError, ValueError, TypeError):
        return ''


def remember(uin: str) -> None:
    uin = str(uin or '').strip()
    if not uin:
        return
    try:
        _FILE.parent.mkdir(parents=True, exist_ok=True)
        _FILE.write_text(json.dumps({'uin': uin, 'at': int(time.time())}, ensure_ascii=False), encoding='utf-8')
    except OSError:
        pass


def status() -> dict:
    with _lock:
        return {**_state, 'remembered': last_uin()}


def try_login(force: bool = False) -> dict:
    """尝试快速登录。返回 {'ok':bool,'attempted':bool,'message':str}"""
    if os.environ.get('ZHIYAN_WEB_ONLY') == '1':
        return {'ok': False, 'attempted': False, 'message': '网页版不启动 QQ'}
    if napcat.online():
        return {'ok': True, 'attempted': False, 'message': '已经在线'}

    with _lock:
        now = time.time()
        if not force and now - _state['last_attempt'] < _MIN_GAP:
            return {'ok': False, 'attempted': False, 'message': '刚刚尝试过，稍后再试'}
        _state['last_attempt'] = now

    try:
        accounts = [a for a in (napcat.accounts() or []) if a]
    except Exception as exc:  # WebUI 未就绪
        _set(result='登录服务暂不可用：' + str(exc)[:80])
        return {'ok': False, 'attempted': False, 'message': '登录服务暂不可用'}

    if not accounts:
        _set(result='没有可直接恢复的会话，需要扫码')
        return {'ok': False, 'attempted': False, 'message': '需要扫码登录'}

    wanted = last_uin()
    if wanted and wanted in accounts:
        uin = wanted
    elif len(accounts) == 1:
        uin = accounts[0]
    else:
        _set(result='有多个历史账号，等你在页面上选一个')
        return {'ok': False, 'attempted': False, 'message': '请在页面上选择要登录的账号'}

    _set(uin=uin, result=f'正在用上次的账号 {uin} 自动恢复登录')
    try:
        napcat.switch(uin)
    except Exception as exc:
        _set(result='自动恢复没成功：' + str(exc)[:100])
        return {'ok': False, 'attempted': True, 'message': '自动恢复没成功，需要扫码'}

    deadline = time.time() + 40
    while time.time() < deadline:
        if napcat.online():
            remember(uin)
            _set(result=f'已自动恢复登录（{uin}）')
            return {'ok': True, 'attempted': True, 'message': '已自动恢复登录', 'uin': uin}
        time.sleep(2)
    _set(result='自动恢复超时，可能需要扫码')
    return {'ok': False, 'attempted': True, 'message': '自动恢复超时，需要扫码'}


def _set(**values) -> None:
    with _lock:
        _state.update(values)
