"""NapCat / OneBot 轻量封装：群列表、历史消息、发图发消息、账号切换。

- OneBot HTTP：http://127.0.0.1:3000（本机）
- WebUI API：http://127.0.0.1:6099（token 从 SnowCat 配置里读，账号切换/扫码用）
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import time
from pathlib import Path

import httpx

from ..config import PROJECT_DIR, DATA_DIR
from . import qq_native
import subprocess
import threading

OB11 = "http://127.0.0.1:3000"
WEBUI = "http://127.0.0.1:6100"
WEBUI_CFG = DATA_DIR / 'qce-runtime' / 'config' / 'webui.json'
if qq_native.enabled():
    OB11 = f'http://127.0.0.1:{qq_native.ONEBOT_PORT}'
    WEBUI = f'http://127.0.0.1:{qq_native.WEBUI_PORT}'
    WEBUI_CFG = qq_native.WEBUI_CONFIG

_configured_uin = ''
_config_lock = threading.Lock()
_auth_lock = threading.Lock()
_auth_cache = {'credential': '', 'expires': 0, 'fingerprint': '', 'retry_at': 0}
_AUTH_FILE = DATA_DIR / 'qce-runtime' / 'webui-session.json'
_qr_lock = threading.Lock()
_qr = {'pending': False, 'url': '', 'ready_at': 0.0, 'last_attempt': 0.0, 'last_restart': 0.0, 'message': ''}
_QR_RECOVERY_FILE = DATA_DIR / 'qce-runtime' / 'qr-recovery-at.txt'
try: _qr['last_restart'] = float(_QR_RECOVERY_FILE.read_text())
except (OSError, ValueError): pass


def _token() -> str:
    try:
        config = WEBUI_CFG
        if not config.is_file() and not qq_native.enabled():
            from .qq_exporter_runtime import mounted_file

            config = mounted_file('/app/napcat/config', 'webui.json') or config
        cfg = json.loads(config.read_text(encoding="utf-8-sig"))
        return str(cfg.get("token") or "")
    except Exception:
        return ""


def _cred() -> str:
    tok = _token()
    if not tok:
        return ""
    fingerprint = hashlib.sha256(tok.encode()).hexdigest()
    with _auth_lock:
        now = time.time()
        if not _auth_cache['credential']:
            try:
                cached = json.loads(_AUTH_FILE.read_text(encoding='utf-8'))
                # 只接受带有效凭证的缓存：空凭证 + 未过期时间会让 WebUI 认证一直卡住，
                # 导致扫码、换号等能力全部不可用。
                if (cached.get('fingerprint') == fingerprint and cached.get('expires', 0) > now
                        and cached.get('credential')):
                    _auth_cache.update(cached)
            except (OSError, ValueError): pass
        if (_auth_cache['credential'] and _auth_cache['fingerprint'] == fingerprint
                and _auth_cache['expires'] > now):
            return _auth_cache['credential']
        if _auth_cache['retry_at'] > now: return ''
        try:
            with httpx.Client(timeout=10, trust_env=False) as c:
                r = c.post(f"{WEBUI}/api/auth/login", json={'hash': hashlib.sha256((tok+'.napcat').encode()).hexdigest()})
                result = r.json()
                credential = str((result.get('data') or {}).get('Credential') or '')
                if not credential:
                    _auth_cache['retry_at'] = now + 65
                    return ''
                _auth_cache.update(credential=credential, expires=now+3000, fingerprint=fingerprint, retry_at=0)
                # 缓存只是加速，写不成功（目录不存在等）不能把一次成功的登录判成失败，
                # 否则 WebUI 会一直报「未就绪」，扫码换号功能随之失效。
                try:
                    _AUTH_FILE.parent.mkdir(parents=True, exist_ok=True)
                    tmp = _AUTH_FILE.with_suffix('.tmp')
                    tmp.write_text(json.dumps(_auth_cache), encoding='utf-8'); tmp.replace(_AUTH_FILE)
                except OSError: pass
                return credential
        except Exception:
            _auth_cache['retry_at'] = now + 15
            return ''


def webui(path: str, body: dict | None = None, timeout: float = 25.0) -> dict:
    cred = _cred()
    if not cred:
        raise RuntimeError("NapCat WebUI 未就绪")
    with httpx.Client(timeout=timeout, trust_env=False) as c:
        r = c.post(f"{WEBUI}{path}", json=body or {}, headers={"Authorization": f"Bearer {cred}"})
        result = r.json()
        if r.status_code in (401, 403) or (result.get('code') != 0 and any(x in str(result.get('message','')).lower() for x in ('unauthorized','credential','token is invalid'))):
            with _auth_lock:
                _auth_cache.update(credential='', expires=0, retry_at=time.time()+2)
                _AUTH_FILE.unlink(missing_ok=True)
        r.raise_for_status()
        if result.get('code') != 0:
            raise RuntimeError(str(result.get('message') or '登录服务暂未就绪')[:180])
        return result


def onebot(action: str, params: dict | None = None, timeout: float = 30.0) -> dict:
    if os.environ.get('ZHIYAN_WEB_ONLY') == '1':
        raise RuntimeError('当前是云端网页版，QQ连接和群发送请在电脑端使用')
    if not action.replace('_', '').isalnum():
        raise ValueError('无效的机器人操作')
    if qq_native.enabled():
        with httpx.Client(timeout=timeout, trust_env=False) as client:
            response = client.post(f'{OB11}/{action}', json=params or {}, headers={
                'Authorization': 'Bearer ' + _token(),
            })
            response.raise_for_status()
            result = response.json()
    else:
        script = "import sys,json,urllib.request; x=json.load(sys.stdin); r=urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:3000/'+x['action'],data=json.dumps(x['params']).encode(),headers={'Content-Type':'application/json'}),timeout=x['timeout']/1000); sys.stdout.write(r.read().decode())"
        r = subprocess.run(['docker', 'exec', '-i', 'zhiyan-qce', 'python3', '-c', script],
                           input=json.dumps({'action': action, 'params': params or {}, 'timeout': int(timeout * 1000)}),
                           capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=timeout + 5,
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if r.returncode:
            raise RuntimeError('隔离 QQ 正在连接，稍后重试；不需要重新启动电脑 QQ')
        result = json.loads(r.stdout)
    if not isinstance(result, dict):
        raise RuntimeError('QQ 返回了无效结果，发送未确认，请先查看群聊')
    if str(result.get('retcode')) != '0' or result.get('status') == 'failed':
        raise RuntimeError(str(result.get('wording') or result.get('message') or 'QQ 操作暂未完成')[:180])
    if action in ('send_group_msg', 'send_private_msg', 'send_msg'):
        message_id = (result.get('data') or {}).get('message_id')
        if message_id is None or str(message_id) in ('', '0'):
            raise RuntimeError('QQ 未返回消息回执，发送未确认，请先查看群聊，避免重复发送')
    return result


def ensure_adapter() -> bool:
    global _configured_uin
    with _config_lock:
        info = webui('/api/QQLogin/GetQQLoginInfo').get('data') or {}
        uin = str(info.get('uin') or info.get('user_id') or '')
        if not uin:
            return False
        if _configured_uin == uin:
            return True
        config = webui('/api/OB11Config/GetConfig').get('data') or {}
        if isinstance(config, str): config = json.loads(config)
        network = config.setdefault('network', {})
        server = {'name': 'zhiyan-local', 'enable': True, 'host': '127.0.0.1', 'port': qq_native.ONEBOT_PORT if qq_native.enabled() else 3000,
                  'enableCors': False, 'enableWebsocket': False, 'messagePostFormat': 'array',
                  'token': _token() if qq_native.enabled() else ''}
        network['httpServers'] = [x for x in network.get('httpServers', []) if x.get('name') != 'zhiyan-local'] + [server]
        webui('/api/OB11Config/SetConfig', {'config': json.dumps(config)})
        _configured_uin = uin
        return True


def online() -> bool:
    try:
        d = onebot("get_login_info", timeout=6)
        return str((d or {}).get("retcode")) == "0" and bool((d.get('data') or {}).get('user_id'))
    except Exception:
        return False


def self_info() -> dict:
    try:
        return (onebot("get_login_info", timeout=6).get("data") or {})
    except Exception:
        return {}


def groups() -> list[dict]:
    try:
        data = onebot("get_group_list", timeout=10).get("data") or []
        return [{"id": str(g.get("group_id")), "name": g.get("group_name") or str(g.get("group_id"))} for g in data]
    except Exception:
        return []


# 群成员头像同步：真实昵称 + QQ 号，短缓存保证实时又不过度请求 OneBot。
_members_cache: dict[str, dict] = {}
_MEMBERS_TTL = 45.0


def group_members(group_id: str, *, refresh: bool = False) -> list[dict]:
    """拉取群成员列表（真实昵称/群名片 + QQ 号），用于头像同步。"""
    key = str(group_id)
    now = time.monotonic()
    cached = _members_cache.get(key)
    if not refresh and cached and now - cached['at'] < _MEMBERS_TTL:
        return list(cached['data'])
    try:
        data = onebot("get_group_member_list", {"group_id": int(group_id)}, timeout=15).get("data") or []
    except Exception:
        return list(cached['data']) if cached else []
    out = []
    for m in data:
        uin = str(m.get("user_id") or "")
        if not uin.isdigit():
            continue
        out.append({
            "uin": uin,
            "nickname": m.get("nickname") or "",
            "card": m.get("card") or "",
        })
    _members_cache[key] = {'at': now, 'data': out}
    return list(out)


def all_group_members(*, refresh: bool = False) -> list[dict]:
    """汇总当前账号所有群成员（去重），供跨群头像匹配使用。"""
    seen = set()
    out = []
    for g in groups():
        for m in group_members(g['id'], refresh=refresh):
            if m['uin'] in seen:
                continue
            seen.add(m['uin'])
            out.append(m)
    return out


def history(group_id: str, count: int = 120, *, strict: bool = False) -> list[dict]:
    try:
        data = onebot("get_group_msg_history", {"group_id": int(group_id), "count": count}, timeout=15).get("data") or {}
        msgs = data.get("messages") or []
        out = []
        for m in msgs:
            sender = m.get("sender") or {}
            segs = m.get("message") or []
            if isinstance(segs, str): segs = [{'type': 'text', 'data': {'text': segs}}]
            txt = "".join(s.get("data", {}).get("text", "") for s in segs if s.get("type") == "text")
            imgs = [s.get("data", {}).get("url") or s.get("data", {}).get("file")
                    for s in segs if s.get("type") == "image"]
            if not txt.strip() and any(s.get('type') == 'at' for s in segs):
                txt = '叫了你一声'
            out.append({
                "user_id": str(m.get("user_id") or ""),
                "name": sender.get("card") or sender.get("nickname") or str(m.get("user_id") or ""),
                "text": (txt or "").strip(),
                "images": [u for u in imgs if u],
                "ts": int(m.get("time") or 0),
                'id': str(m.get('message_id') or m.get('message_seq') or ''),
                'segments': segs,
            })
        return out
    except Exception:
        if strict: raise
        return []


def send_text(group_id: str, text: str) -> dict:
    return onebot("send_group_msg", {"group_id": int(group_id), "message": [{"type": "text", "data": {"text": text}}]})


def set_group_card(group_id: str, uin: str, card: str) -> dict:
    """把机器人在某个群里的群名片设成角色名（只改自己那个号，不动其他成员）。"""
    return onebot("set_group_card", {"group_id": int(group_id), "user_id": int(uin), "card": card})


def send_image(group_id: str, path: Path) -> dict:
    b64 = base64.b64encode(Path(path).read_bytes()).decode()
    return onebot("send_group_msg", {
        "group_id": int(group_id),
        "message": [{"type": "image", "data": {"file": "base64://" + b64}}],
    }, timeout=90)


def send_message(group_id: str, text: str, image: Path | None = None) -> dict:
    if text and image: return send_reply(group_id,text,image)
    if image:
        result = send_image(group_id, image)
        return {**result, 'text_sent': False, 'image_sent': True, 'delay_ms': 0}
    if not text or not text.strip():
        raise ValueError('请写一句话，或选一张表情')
    result = send_text(group_id, text)
    return {**result, 'text_sent': True, 'image_sent': False, 'delay_ms': 0}


def send_reply(group_id: str, text: str, image: Path | None = None, can_continue=None, delay_ms: int | None = None) -> dict:
    """先发文字，停指定间隔再单独发表情；一步失败不影响另一部分，也绝不重发已成功的文字。

    delay_ms：指定文字成功后到发图的间隔（毫秒）；不传时沿用 2~4 秒的真人节奏。
    """
    delay = (delay_ms / 1000.0) if delay_ms is not None else (min(4.0, max(2.0, len(text or '') / 35)) if image else 0.0)
    try:
        result = send_text(group_id, text)
    except Exception as exc:
        return {'text_sent': False, 'image_sent': False, 'delay_ms': 0, 'text_error': str(exc)[:200]}
    if not image:
        return {**result, 'text_sent': True, 'image_sent': False, 'delay_ms': 0}
    time.sleep(delay)  # 先说一句，隔一会儿再补表情，看起来更像真人
    if can_continue and not can_continue():
        return {**result, 'text_sent': True, 'image_sent': False, 'delay_ms': int(delay * 1000),
                'image_error': '已切换群或已暂停，文字已发出，表情这次跳过'}
    if not Path(image).is_file():
        return {**result, 'text_sent': True, 'image_sent': False, 'delay_ms': int(delay * 1000),
                'image_error': '表情文件已不在，文字已正常发出'}
    try:
        sent = send_image(group_id, image)
        return {**result, 'text_sent': True, 'image_sent': True, 'delay_ms': int(delay * 1000), 'image_result': sent}
    except Exception as exc:
        return {**result, 'text_sent': True, 'image_sent': False, 'delay_ms': int(delay * 1000),
                'image_error': '表情没发出去（' + str(exc)[:100] + '），文字已发出，不会重复'}


def send_sticker_only(group_id: str, image: Path) -> dict:
    """文字已发、表情失败时，单独补发这一张。"""
    if not Path(image).is_file():
        raise ValueError('表情文件已不在')
    return send_image(group_id, image)


def send_voice(group_id: str, silk: bytes) -> dict:
    """发送一条语音消息（silk 格式，base64 内联）。"""
    if not silk or not silk.startswith(b'\x02#!SIL'):
        raise ValueError('语音数据不是有效的 silk 格式')
    b64 = base64.b64encode(silk).decode()
    return onebot("send_group_msg", {
        "group_id": int(group_id),
        "message": [{"type": "record", "data": {"file": "base64://" + b64}}],
    }, timeout=90)

def accounts() -> list[str]:
    if os.environ.get('ZHIYAN_WEB_ONLY') == '1': return []
    if qq_native.enabled():
        from .qq_autologin import last_uin

        remembered = last_uin()
        return [remembered] if remembered else []
    try:
        values = webui("/api/QQLogin/GetQuickLoginList").get("data") or []
        return [str(x.get('uin') or x.get('user_id')) if isinstance(x,dict) else str(x) for x in values]
    except Exception:
        return []


def switch(uin: str) -> dict:
    if os.environ.get('ZHIYAN_WEB_ONLY') == '1':
        raise ValueError('云端网页版保留浏览与管理，QQ扫码和换号请在电脑端使用')
    if uin and not uin.isdigit(): raise ValueError('QQ 号只能填数字')
    if qq_native.enabled() and uin and uin not in accounts():
        raise ValueError('请先用手机 QQ 扫码登录此账号')
    from . import qq_exporter_runtime as runtime
    existing = runtime._container()
    if not existing or not existing.get('State', {}).get('Running'):
        return runtime.start()
    st = login_state()
    if st.get('is_login'):
        current = webui('/api/QQLogin/GetQQLoginInfo').get('data') or {}
        if uin and str(current.get('uin')) == uin:
            return {'pending': False, 'message': '这个账号已经登录，不需要重新启动'}
        webui('/api/QQLogin/SetQuickLoginQQ', {'uin': uin})
        result = runtime._run(['restart', runtime.NAME], timeout=60)
        if result.returncode: raise RuntimeError('隔离环境切换未完成，请稍后检查状态')
        global _configured_uin
        _configured_uin = ''
        return {'pending':True,'message':'正在切换隔离账号，请稍等二维码；人格和群设置已保留'}
    if uin: return webui('/api/QQLogin/SetQuickLogin', {'uin':uin}, timeout=40)
    return webui('/api/QQLogin/RefreshQRcode')


def login_state() -> dict:
    if os.environ.get('ZHIYAN_WEB_ONLY') == '1':
        return {'is_login': False, 'phase': 'web_only', 'web_only': True,
                'mode': 'cloud_web', 'message': '云端网页可独立访问；QQ连接和群发送请在电脑端使用。'}
    # Prefer the actual message connection; a slow QR WebUI must not delay it.
    try:
        live = onebot('get_status', timeout=4).get('data') or {}
        if live.get('online') is True:
            info = self_info()
            if info.get('user_id'):
                return {'is_login': True, 'phase': 'online', 'core_ready': True,
                        'uin': str(info['user_id']), 'nick': info.get('nickname') or '',
                        'avatar': '', 'mode': 'isolated', 'source': 'onebot'}
    except Exception:
        pass
    error = ''
    d = {}
    try:
        d = webui("/api/QQLogin/CheckLoginStatus").get("data") or {}
        if d.get('isLogin'):
            try: ensure_adapter()
            except Exception: pass
        if d.get('isLogin'):
            return {
            "is_login": bool(d.get("isLogin")),
            "phase": d.get("loginPhase") or "",
            "core_ready": bool(d.get("coreReady")),
            "nick": "",
            "uin": "",
            "avatar": "",
            'mode': 'isolated',
            }
    except Exception as exc:
        error = str(exc)[:120]
    if d.get('loginError'):
        restricted = any(word in str(d['loginError']) for word in ('安全风险', '使用受限', '冻结', 'serverErrorCode":168'))
        duplicate = '已登录' in str(d['loginError']) and '重复登录' in str(d['loginError'])
        message = ('QQ提示账号存在安全风险或功能受限，请先在最新版手机QQ按提示恢复账号，再回来重新检查。'
                   if restricted else 'QQ未完成本次登录，请在手机QQ查看提示，再重新扫码；不需要反复重启。')
        if duplicate:
            message = '这个账号已在电脑 QQ 登录。请先退出该账号的电脑 QQ，再点刷新二维码；手机 QQ 保持登录。'
        return {'is_login': False, 'phase': 'blocked' if restricted else 'login_failed',
                'core_ready': False, 'mode': 'isolated', 'error': message,
                'needs_user_action': True}
    if d.get('loginPhase') == 'waiting_qrcode' and d.get('qrcodeurl'):
        # The login status already carries the active QR. Reuse it instead of
        # making the user wait for another refresh worker or login attempt.
        with _qr_lock:
            _qr.update(url=str(d['qrcodeurl']), ready_at=time.time(),
                       message='用手机QQ扫码，并在手机上确认；不用重复刷新。')
    result = {'is_login': False, 'phase': d.get('loginPhase') or 'offline',
              'core_ready': bool(d.get('coreReady')), 'mode': 'isolated'}
    if error: result['error'] = error
    return result


def me() -> dict:
    info = self_info()
    uin = str(info.get("user_id") or "")
    return {
        "uin": uin,
        "nick": info.get("nickname") or "",
        "avatar": f"https://q1.qlogo.cn/g?b=qq&nk={uin}&s=100" if uin else "",
    }


def _recover_login():
    from . import qq_exporter_runtime as runtime
    container = runtime._container()
    if not container or not container.get('State', {}).get('Running'):
        runtime.start()
        return
    # A running QQ process may be awaiting verification or reconnecting.
    # Never turn a timeout into a forced logout/restart.
    with _qr_lock:
        _qr['message'] = '保留当前QQ会话，正在等待连接；如手机QQ提示验证，请先在手机处理。'


def _prepare_qr(force=False):
    try:
        # Reopening the page should read the current QR, not replace it.
        data = {}
        if not force:
            try: data = webui('/api/QQLogin/GetQQLoginQrcode', timeout=8).get('data') or {}
            except Exception: pass
        if force or not data.get('qrcode'):
            try: webui('/api/QQLogin/RefreshQRcode', timeout=18)
            except Exception: pass  # A timeout does not prove generation failed.
        state = login_state()
        if state.get('is_login'):
            with _qr_lock: _qr.update(url='', message='已经登录，无需再次扫码')
            return
        if force or not data.get('qrcode'):
            data = webui('/api/QQLogin/GetQQLoginQrcode', timeout=8).get('data') or {}
        url = str(data.get('qrcode') or data.get('qrcodeurl') or '')
        with _qr_lock:
            if url: _qr.update(url=url, ready_at=time.time(), message='用手机 QQ 扫码即可，登录后会自动接上')
            else: _qr['message'] = 'QQ 正在准备二维码，会自动再检查，不用反复点刷新'
        if not url: _recover_login()
    except Exception:
        with _qr_lock: _qr['message'] = 'QQ 响应稍慢，正在自动等待并重试'
        try:
            _recover_login()
        except Exception: pass
    finally:
        with _qr_lock: _qr['pending'] = False


def qr_session(force=False):
    state = login_state()
    if state.get('web_only'):
        return {'state': 'web_only', 'pending': False, 'message': state['message']}
    if state.get('is_login'):
        return {'state':'online', 'online':True, 'message':'已经登录，无需再次扫码'}
    if state.get('needs_user_action') and not force:
        return {'state': state['phase'], 'pending': False, 'needs_user_action': True,
                'message': state['error']}
    if state.get('phase') in ('qrcode_scanned','initializing','reconnecting') and not (force and state.get('needs_user_action')):
        return {'state':'connecting', 'pending':True, 'message':'正在确认登录，请在手机 QQ 上完成确认；无需刷新二维码'}
    now = time.time()
    with _qr_lock:
        fresh = bool(_qr['url'] and now-_qr['ready_at'] < 90)
        if fresh and not force:
            return {'state':'ready','qr_url':f"/api/fans/qq/qr?v={int(_qr['ready_at']*1000)}",'message':_qr['message']}
        cooldown = 60
        if not _qr['pending'] and now-_qr['last_attempt'] >= cooldown:
            _qr.update(pending=True, last_attempt=now, message='正在自动准备二维码，稍等一下就好')
            threading.Thread(target=_prepare_qr, args=(force,), name='qq-qr-prepare', daemon=True).start()
        return {'state':'preparing','pending':True,'message':_qr['message'] or '正在自动准备二维码，稍等一下就好'}


def qr_png() -> bytes:
    """取当前登录二维码，渲染成 PNG。"""
    if qq_native.enabled():
        from .qq_exporter_runtime import qrcode as native_qrcode
        return native_qrcode().read_bytes()

    import qrcode

    with _qr_lock:
        url = _qr['url'] if time.time()-_qr['ready_at'] < 90 else ''
    try:
        if not url:
            url = str((webui("/api/QQLogin/GetQQLoginQrcode").get("data") or {}).get("qrcode") or "")
    except Exception:
        pass
    if not url:
        raise RuntimeError("拿不到登录二维码")
    img = qrcode.make(url)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def wait_login(seconds: int = 120) -> dict:
    end = time.time() + seconds
    while time.time() < end:
        st = login_state()
        if st.get("is_login"):
            st.update(me())
            return st
        time.sleep(2)
    return login_state()
