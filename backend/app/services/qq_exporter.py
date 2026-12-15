"""对接 qq-chat-exporter（NapCat 群聊导出插件）——在本机已登录 QQ 的前提下，
直接按群拉取聊天记录并走知言自己的解析导入管线。
"""
from __future__ import annotations

import json
import os
import time
import threading
import uuid
from urllib.parse import urlsplit, urljoin, quote
from datetime import datetime
from pathlib import Path

import httpx

from ..config import DATA_DIR, MAX_UPLOAD_MB

from . import qq_native

DEFAULT_BASE = "http://127.0.0.1:40653"


def _use_native(base: str | None) -> bool:
    if not qq_native.enabled():
        return False
    address = urlsplit((base or DEFAULT_BASE).rstrip('/'))
    return address.hostname in ('127.0.0.1', 'localhost', '::1') and address.port == 40653


PULL_DIR = DATA_DIR / "qq_export"
PULL_DIR.mkdir(parents=True, exist_ok=True)
TOOLS_DIR = DATA_DIR.parent.parent / "tools"
INSTALL_DIR = TOOLS_DIR / "QQChatExporter"
SUPPORTED_EXTS = (".json", ".jsonl", ".txt", ".xlsx", ".csv", ".zip")
RELEASES_API = "https://api.github.com/repos/shuakami/qq-chat-exporter/releases/latest"
ASSET_HINT = "napcat-qce-windows-x64"


def _token_or_local(token: str | None = None) -> str:
    if token:
        return token
    try:
        from .qq_token import read_token

        return read_token()
    except Exception:
        return ""


def _headers(token: str | None) -> dict:
    token = token or _token_or_local()
    if not token:
        return {}
    return {"Authorization": f"Bearer {token}", "X-Access-Token": token, "X-QCE-Token": token}


def ping(base: str, token: str | None = None) -> dict:
    if _use_native(base):
        from . import napcat

        state = napcat.login_state()
        running = qq_native.port_in_use(qq_native.WEBUI_PORT)
        return {'ok': running, 'logged_in': bool(state.get('is_login')),
                'message': state.get('error') or ('本机 QQ 已启动' if running else '本机 QQ 连接被拒绝，尚未启动')}
    base = (base or DEFAULT_BASE).rstrip('/')
    try:
        with httpx.Client(base_url=base, timeout=6.0, headers=_headers(token), trust_env=False) as c:
            info = c.get("/api/system/info")
            data = info.json() if info.status_code == 200 else {}
            try:
                status = c.get("/api/system/status")
                sdata = status.json() if status.status_code == 200 else {}
            except (httpx.HTTPError, ValueError):
                sdata = {}
            logged_in = None
            for blob in (sdata, data):
                payload = blob.get('data', {}) if isinstance(blob, dict) else {}
                online = payload.get('online') if isinstance(payload, dict) else None
                if online is None and isinstance(payload, dict):
                    online = (payload.get('napcat') or {}).get('online')
                if isinstance(online, bool):
                    logged_in = online
                    break
            tk = _token_or_local(token)
            return {
                "ok": info.status_code == 200,
                "base_url": base,
                "info": data if isinstance(data, dict) else {},
                "logged_in": logged_in,
                "has_token": bool(tk),
                "webui_url": f"{base}/qce?token={tk}" if tk else f"{base}/qce",
                "message": "已连接 qq-chat-exporter" if info.status_code == 200 else f"返回 {info.status_code}",
            }
    except (httpx.HTTPError, ValueError) as exc:
        return {
            "ok": False,
            "base_url": base,
            "message": f"连不上 {base}：{exc}。请先启动 qq-chat-exporter 并用 QQ 扫码登录。",
        }


def _find_groups(node, out: list, depth: int = 0):
    if depth > 5:
        return
    if isinstance(node, list):
        if node and all(isinstance(x, dict) for x in node) and any("groupCode" in x for x in node):
            out.extend([x for x in node if x.get("groupCode")])
            return
        for x in node:
            _find_groups(x, out, depth + 1)
    elif isinstance(node, dict):
        for v in node.values():
            _find_groups(v, out, depth + 1)


def list_groups(base: str, token: str | None = None) -> list[dict]:
    if _use_native(base):
        from . import napcat

        groups = napcat.onebot('get_group_list', timeout=10).get('data') or []
        return [{
            'code': str(g['group_id']), 'name': g.get('group_name') or str(g['group_id']),
            'member_count': g.get('member_count') or 0,
        } for g in groups if g.get('group_id')]
    base = (base or DEFAULT_BASE).rstrip('/')
    with httpx.Client(base_url=base, timeout=30.0, headers=_headers(token), trust_env=False) as c:
        resp = _read(c, "/api/groups", params={"limit": 2000})
        payload = _payload(resp)
    raw: list = []
    _find_groups(payload, raw)
    groups, seen = [], set()
    for g in raw:
        code = str(g.get("groupCode") or "").strip()
        if not code or code in seen:
            continue
        seen.add(code)
        groups.append(
            {
                "code": code,
                "name": str(g.get("groupName") or code),
                "member_count": g.get("memberCount") or g.get("maxMember") or 0,
                "avatar": g.get("avatarUrl") or f"https://p.qlogo.cn/gh/{code}/{code}/100/",
            }
        )
    groups.sort(key=lambda x: -int(x["member_count"] or 0))
    return groups


def _candidate_roots(base: str, token: str | None) -> list[Path]:
    roots: list[Path] = [PULL_DIR, DATA_DIR / 'qce-runtime' / 'data']
    try:
        with httpx.Client(base_url=base.rstrip("/"), timeout=10.0, headers=_headers(token), trust_env=False) as c:
            cfg = c.get("/api/config")
            if cfg.status_code == 200:
                import re

                for m in re.finditer(r'"([A-Za-z]:\\\\[^"]{3,240}|[A-Za-z]:\\[^"]{3,240})"', cfg.text):
                    p = Path(m.group(1).replace("\\\\", "\\"))
                    if p.is_absolute() and len(str(p)) < 260:
                        roots.append(p)
    except httpx.HTTPError:
        pass
    home = Path.home()
    for sub in ("Documents", "文档", "OneDrive/Documents"):
        roots.append(home / sub / "QQChatExporter" / "exports")
    return roots


def _scan_new_files(roots: list[Path], since: float) -> list[Path]:
    found: list[Path] = []
    for root in roots:
        if not root.exists() or not root.is_dir():
            continue
        try:
            for p in root.rglob("*"):
                if not p.is_file() or p.suffix.lower() not in SUPPORTED_EXTS:
                    continue
                try:
                    st = p.stat()
                except OSError:
                    continue
                if st.st_mtime >= since and st.st_size > 0:
                    found.append(p)
        except (OSError, PermissionError):
            continue
    found.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return found


def _wait_stable(path: Path, checks: int = 3) -> bool:
    last = -1
    for _ in range(checks):
        try:
            size = path.stat().st_size
        except OSError:
            return False
        if size > 0 and size == last:
            return True
        last = size
        time.sleep(0.8)
    try:
        return path.exists() and path.stat().st_size > 0
    except OSError:
        return False


class ExporterError(RuntimeError):
    pass


_progress: dict[tuple[str, str], dict] = {}
_export_lock = threading.Lock()


def progress(base: str, group_code: str) -> dict:
    return dict(_progress.get((base.rstrip('/'), group_code), {'state': 'idle', 'message': '尚未开始拉取'}))


def _read(client, url, **kwargs):
    """Only retry read operations; never duplicate an export POST blindly."""
    for attempt in range(3):
        try:
            response = client.get(url, **kwargs)
            if response.status_code not in (429, 502, 503, 504) or attempt == 2:
                return response
        except httpx.TransportError:
            if attempt == 2: raise ExporterError('导出服务连接暂时中断，请保持 QQ 在线后重试')
        time.sleep(0.6 * (attempt + 1))
    raise ExporterError('导出服务暂时繁忙，请稍后重试')


def _payload(response):
    if response.status_code in (401, 403):
        raise ExporterError('导出服务登录凭证已失效，请重新连接导出服务，不需要重启 QQ')
    if response.status_code >= 400:
        raise ExporterError(f'导出服务暂未完成请求（HTTP {response.status_code}），请稍后重新检查')
    try:
        result = response.json()
    except ValueError:
        raise ExporterError('导出服务返回了不完整的数据，请稍后重试')
    if not isinstance(result, dict) or result.get('success') is False:
        raise ExporterError('导出服务未接受请求，请确认已登录且有该群的访问权限')
    return result.get('data', result)


def _task_status(client, task_id: str) -> tuple[str, dict]:
    # An exact task is mandatory: never silently use another group's newest task.
    data = _payload(_read(client, f'/api/tasks/{quote(task_id, safe="")}'))
    data = data.get('task', data) if isinstance(data, dict) else {}
    if data.get('taskId') and str(data['taskId']) != task_id:
        raise ExporterError('任务回执不匹配，已停止读取以免取错群聊文件')
    return str(data.get('status') or '').lower(), data


def _task_list(client) -> list[dict]:
    data = _payload(_read(client, '/api/tasks', params={'limit': 100}))
    return data.get('tasks', []) if isinstance(data, dict) else data if isinstance(data, list) else []


def _create_task(client, body):
    try:
        before = {str(t.get('taskId')) for t in _task_list(client)}
    except (ExporterError, httpx.HTTPError):
        before = None
    try:
        response = client.post('/api/messages/export', json=body)
    except httpx.TransportError:
        # A lost reply may still have created the job. Recover only an unambiguous new matching job.
        if before is not None:
            for attempt in range(3):
                time.sleep(1)
                candidates = [t for t in _task_list(client)
                              if str(t.get('taskId')) not in before
                              and str((t.get('peer') or {}).get('peerUid')) == body['peer']['peerUid']]
                if len(candidates) == 1: return candidates[0]
                if len(candidates) > 1: break
        raise ExporterError('导出请求已发出但回执丢失，请先在导出服务查看任务，避免重复创建')
    data = _payload(response)
    if not isinstance(data, dict) or not data.get('taskId'):
        raise ExporterError('导出服务没有返回任务编号，请先检查任务记录，避免重复拉取')
    return data


def _export_file(client, info: dict, base: str, token: str | None) -> Path:
    name = str(info.get('fileName') or '')
    if not name or Path(name).name != name or '/' in name or '\\' in name or Path(name).suffix.lower() not in SUPPORTED_EXTS:
        raise ExporterError('导出文件名无效，请在导出服务中检查该任务')
    download = info.get('downloadUrl')
    if download:
        source = urlsplit(base)
        target = urlsplit(urljoin(base.rstrip('/') + '/', str(download)))
        if (source.scheme, source.netloc) != (target.scheme, target.netloc) or not target.path.startswith('/downloads/'):
            raise ExporterError('导出服务返回了无法安全识别的下载地址，请手动上传该文件')
        response = _read(client, target.path + ('?' + target.query if target.query else ''))
        if response.status_code == 200:
            if len(response.content) > MAX_UPLOAD_MB * 1024 * 1024:
                raise ExporterError('记录文件较大，请缩短时间范围后拉取，或拆分后上传')
            if 'text/html' in response.headers.get('content-type', '').lower():
                raise ExporterError('下载返回了登录页面，请重新连接导出服务')
            dest = PULL_DIR / (uuid.uuid4().hex + '-' + name)
            temporary = dest.with_suffix(dest.suffix + '.part')
            temporary.write_bytes(response.content)
            temporary.replace(dest)
            return dest
        if response.status_code not in (404, 405): _payload(response)
    # Fallback only to this task's exact file, never the newest arbitrary JSON.
    task_path = str(info.get('filePath') or '')
    if task_path and not task_path.startswith('/'):
        path = Path(task_path)
        if path.name == name and path.exists() and _wait_stable(path): return path
    for root in _candidate_roots(base, token):
        if not root.exists(): continue
        for candidate in root.rglob('*'):
            if candidate.name == name and candidate.is_file() and _wait_stable(candidate): return candidate
    raise ExporterError('任务已完成，但文件尚未取到。请在导出服务下载该任务文件，再通过“导入聊天文件”上传')


def _pull_native(group_code: str, days: int, update) -> Path:
    from . import napcat

    cutoff = time.time() - days * 86400 if days > 0 else 0
    seen, records = set(), []
    cursor = None
    while True:
        params = {
            'group_id': group_code, 'count': 100, 'reverse_order': bool(cursor),
            'disable_get_url': True, 'parse_mult_msg': False,
        }
        if cursor:
            params['message_seq'] = cursor
        try:
            data = napcat.onebot('get_group_msg_history', params, timeout=20).get('data') or {}
        except RuntimeError as exc:
            if '不存在' not in str(exc):
                raise
            break
        batch = data.get('messages') or []
        fresh = [m for m in batch if m.get('message_id') is not None and m['message_id'] not in seen]
        if not fresh:
            break
        for message in fresh:
            seen.add(message['message_id'])
            if message.get('time', 0) >= cutoff:
                records.append(message)
        update('running', f'已读取 {len(records)} 条群消息')
        oldest = fresh[0]
        if oldest.get('time', 0) < cutoff:
            break
        cursor = str(oldest['message_id'])
    records.sort(key=lambda msg: msg.get('time', 0))
    output = PULL_DIR / f'qq-{group_code}-{uuid.uuid4().hex}.json'
    output.write_text(json.dumps({'messages': records}, ensure_ascii=False), encoding='utf-8')
    update('completed', f'已读取 {len(records)} 条群消息')
    return output


def pull_group(base: str, token: str | None, group_code: str, group_name: str,
               days: int = 7, timeout: int = 900) -> Path:
    base = (base or DEFAULT_BASE).rstrip('/')
    key = (base, group_code)
    if not _export_lock.acquire(blocking=False):
        raise ExporterError('已有群聊正在拉取，请等待当前任务完成，避免 QQ 同时处理多个历史查询')
    def update(state, message, **extra):
        _progress[key] = {'state': state, 'message': message, 'updated_at': time.time(), **extra}
    try:
        update('preparing', '正在确认群聊与登录状态')
        if _use_native(base):
            if not any(group['code'] == group_code for group in list_groups(base, token)):
                raise ExporterError('当前账号不在这个群中')
            return _pull_native(group_code, days, update)
        with httpx.Client(base_url=base, timeout=httpx.Timeout(20, connect=5), headers=_headers(token), trust_env=False) as client:
            groups = list_groups(base, token)
            if not any(g['code'] == group_code for g in groups):
                raise ExporterError('当前登录账号不在这个群中，请刷新群列表后重新选择')
            now_ms = int(time.time() * 1000)
            body = {'peer': {'chatType': 2, 'peerUid': group_code}, 'sessionName': group_name or group_code,
                    'format': 'JSON', 'filter': {'includeRecalled': False},
                    'options': {'batchSize': 200, 'includeResourceLinks': False, 'includeSystemMessages': True,
                                'filterPureImageMessages': True, 'prettyFormat': True,
                                'exportAsZip': False, 'preferGroupMemberName': True, 'debugExport': False}}
            if days > 0: body['filter']['startTime'] = now_ms - days * 86400000
            deadline = time.monotonic() + timeout
            for export_attempt in range(2):
                update('exporting', '正在创建轻量导出任务', attempt=export_attempt + 1)
                task = _create_task(client, body)
                task_id = str(task['taskId'])
                failures = 0
                while time.monotonic() < deadline:
                    time.sleep(2)
                    try:
                        status, detail = _task_status(client, task_id)
                        failures = 0
                    except ExporterError as exc:
                        failures += 1
                        if failures >= 4 or '凭证' in str(exc): raise
                        update('reconnecting', '连接短暂中断，正在恢复任务进度，不会重复创建任务', task_id=task_id)
                        continue
                    task.update(detail)
                    percent = task.get('progress')
                    update('exporting', str(task.get('message') or '正在分批读取群聊，请稍候')[:160], task_id=task_id, progress=percent)
                    if status in ('completed', 'success', 'done', 'finished'):
                        update('downloading', '导出完成，正在取回该任务的文件', task_id=task_id)
                        path = _export_file(client, task, base, token)
                        update('completed', '文件已取回，正在解析并导入', task_id=task_id)
                        return path
                    if status in ('cancelled', 'canceled'):
                        raise ExporterError('导出任务已取消，可以重新选择范围后拉取')
                    if status in ('failed', 'error'):
                        message = str(task.get('error') or task.get('message') or '')
                        if export_attempt == 0 and any(term in message.lower() for term in ('2004007', 'reach max retry', 'timeout', '超时')):
                            update('retrying', 'QQ 历史查询超时，冷却后以更小批次重试一次', task_id=task_id)
                            time.sleep(min(10, max(0, deadline - time.monotonic())))
                            body['options']['batchSize'] = 100
                            break
                        raise ExporterError('QQ 暂未返回这段历史记录。请先在 QQ 中打开该群等待记录同步，再尝试近 7 天；无需重新启动 QQ')
                else:
                    raise ExporterError('等待导出超时，任务可能仍在运行。请在导出服务查看该任务进度，勿立即重复拉取')
            raise ExporterError('QQ 历史查询暂时不可用，请同步该群记录后重试')
    except Exception as exc:
        message = str(exc) if isinstance(exc, ExporterError) else '拉取暂未完成，请检查导出服务与 QQ 登录状态后重试'
        update('failed', message)
        raise ExporterError(message) from exc
    finally:
        _export_lock.release()


def describe(path: Path) -> dict:
    st = path.stat()
    return {
        "path": str(path),
        "name": path.name,
        "size_mb": round(st.st_size / 1024 / 1024, 2),
        "mtime": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
    }


def _candidate_dirs() -> list[Path]:

    local = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
    roaming = Path(os.environ.get("APPDATA", Path.home() / "AppData/Roaming"))
    pf = Path(os.environ.get("ProgramFiles", "C:/Program Files"))
    pf86 = Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)"))
    return [
        INSTALL_DIR,
        local / "Programs" / "QQChatExporter",
        local / "Programs" / "qq-chat-exporter",
        local / "QQChatExporter",
        roaming / "QQChatExporter",
        pf / "QQChatExporter",
        pf86 / "QQChatExporter",
        Path.home() / "Documents" / "QQChatExporter",
        PULL_DIR.parent / "QQChatExporter",
    ]


def detect_installed() -> dict:
    hits: list[Path] = []
    for d in _candidate_dirs():
        if not d.exists():
            continue
        try:
            for p in d.rglob("*"):
                if not p.is_file():
                    continue
                name = p.name.lower()
                if name in ("qce-server.exe", "launcher-user.bat", "launcher-user.sh",
                            "qq-chat-exporter.exe", "start.bat", "launcher.bat"):
                    hits.append(p)
                if len(hits) >= 6:
                    break
        except (OSError, PermissionError):
            continue
    return {
        "installed": bool(hits),
        "launchers": [str(p) for p in hits[:6]],
        "download_url": "https://github.com/shuakami/qq-chat-exporter/releases/latest",
    }


def autostart() -> dict:
    """Start the isolated exporter; never invoke QQ-patching Windows launchers."""
    from .qq_exporter_runtime import start
    return start()
