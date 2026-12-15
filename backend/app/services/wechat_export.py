"""微信 4.x 本机聊天记录导出与入库（适配层）。

底层工具：tools/wechat-chat-export（自带 WCDB 密钥工具 + 分页 HMAC 校验）。
流程：
    1. 定位本机账号的 db_storage
    2. 调用工具按会话导出 TXT/JSON（只读，不动微信）
    3. 转成知言文本格式 -> parsers -> 建 Group(platform="微信") -> apply_import

不支持的能力（工具侧限制）：
    - 发消息（只读库）
    - 图片/语音/视频文件本体（只保留类型标记）
    - 实时推送（小时级定时同步可以，秒级不行）
"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path

from ..config import DATA_DIR, PROJECT_DIR
from ..database import SessionLocal
from ..models import Group
from .parsers.base import ParseResult, RawMessage, detect_msg_type, parse_datetime
from .importer import apply_import

TOOL_DIR = PROJECT_DIR / "tools" / "wechat-chat-export"
EXPORTER = TOOL_DIR / "scripts" / "export_wechat.py"
EXPORT_ROOT = DATA_DIR / "wechat_exports"
XWECHAT_ROOT = Path.home() / "Documents" / "xwechat_files"

_lock = threading.Lock()
_state = {
    "running": False,
    "phase": "idle",
    "total": 0,
    "done": 0,
    "failed": 0,
    "imported": 0,
    "message": "",
    "started_at": "",
    "finished_at": "",
}


# ------------------------------------------------------------------ 环境


def _py() -> str:
    return sys.executable


def tool_ready() -> bool:
    return EXPORTER.is_file()


def accounts() -> list[dict]:
    out: list[dict] = []
    if not XWECHAT_ROOT.is_dir():
        return out
    for d in XWECHAT_ROOT.iterdir():
        if not d.is_dir() or not d.name.startswith("wxid_"):
            continue
        db = d / "db_storage" / "message"
        if not db.is_dir():
            continue
        newest = max((p.stat().st_mtime for p in db.glob("*.db")), default=0)
        out.append({
            "wxid": d.name.rsplit("_", 1)[0] if d.name.count("_") > 1 else d.name,
            "db_dir": str(d / "db_storage"),
            "message_dbs": len(list(db.glob("*.db"))),
            "newest": datetime.fromtimestamp(newest).isoformat(timespec="seconds") if newest else "",
        })
    return sorted(out, key=lambda x: x["newest"], reverse=True)


def pick_db_dir(preferred: str = "") -> str:
    acc = accounts()
    if preferred:
        return next((a["db_dir"] for a in acc if Path(a["db_dir"]) == Path(preferred)), "")
    return acc[0]["db_dir"] if acc else ""


def wechat_running() -> bool:
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq Weixin.exe", "/FO", "CSV", "/NH"],
                         capture_output=True, text=True, errors="ignore").stdout
    return "Weixin.exe" in out


def _run(args: list[str], timeout: int = 900) -> tuple[int, str, str]:
    p = subprocess.run([_py(), "-B", str(EXPORTER), *args], cwd=str(TOOL_DIR),
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=timeout)
    return p.returncode, (p.stdout or ""), (p.stderr or "")


def list_chats(db_dir: str) -> list[dict]:
    code, out, err = _run(["--list-chats", "--db-dir", db_dir], timeout=300)
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                continue
            return data.get("chats") or []
    raise RuntimeError(f"列会话失败: {(err or out).strip()[-300:]}")


# ------------------------------------------------------------------ 导入


def _parse_messages(payload: dict) -> ParseResult:
    parsed = ParseResult(ok=True, fmt="json")
    for index, item in enumerate(payload.get("messages") or [], start=1):
        stamp = str(item.get("time") or "").replace("T", " ")[:19]
        sender = str(item.get("sender") or "").strip()
        ts = parse_datetime(stamp) if len(stamp) >= 16 else None
        if ts is None or not sender:
            parsed.skipped += 1
            continue
        body = str(item.get("content") or "").strip()
        kind = str(item.get("type") or "文本")
        if not body or kind not in ("文本", "text"):
            body = f"[{kind}] {body}".rstrip()
        parsed.messages.append(RawMessage(ts, sender, body, detect_msg_type(sender, body), index))
    return parsed


def import_file(json_path: Path) -> dict:
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    meta = payload.get("metadata") or {}
    chat = str(meta.get("chat") or json_path.parent.name.split("_20")[0]).strip()
    username = str(meta.get("chat_username") or "")
    parsed = _parse_messages(payload)
    if not parsed.messages:
        reason = "无法解析会话" if parsed.skipped else "无可用正文"
        return {"chat": chat, "parsed": 0, "imported": 0, "skipped": reason}

    db = SessionLocal()
    try:
        groups = db.query(Group).filter(Group.platform == "微信")
        identity = f"微信会话 {username}"
        group = (groups.filter(Group.description == identity).first() if username else None)
        if group is None and not username:
            group = groups.filter(Group.name == chat).first()
        if not group:
            group = Group(name=chat, description=f"微信会话 {username}".strip(), platform="微信")
            db.add(group)
            db.flush()
        try:
            res = apply_import(db, group, parsed, filename=json_path.name, stored_path=str(json_path))
        except ValueError as exc:
            db.rollback()
            return {"chat": chat, "parsed": len(parsed.messages), "imported": 0, "skipped": str(exc)}
        return {"chat": chat, "parsed": len(parsed.messages),
                "imported": int(res.get("imported") or 0), "group_id": group.id}
    finally:
        db.close()


# ------------------------------------------------------------------ 同步


def status() -> dict:
    return {
        "tool_ready": tool_ready(),
        "tool_dir": str(TOOL_DIR),
        "wechat_running": wechat_running(),
        "accounts": accounts(),
        "export_root": str(EXPORT_ROOT),
        "job": dict(_state),
        "limits": ["不能发消息", "图片/语音/视频只留类型标记", "无实时推送，靠定时同步"],
    }


def export_one(db_dir: str, username: str, timeout: int = 900) -> dict:
    code, out, err = _run(["--chat", username, "--all-history",
                           "--db-dir", db_dir, "--output-root", str(EXPORT_ROOT)], timeout=timeout)
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue
    return {"status": "failed", "reason": (err or out).strip()[-200:] or f"exit={code}"}


def sync_all(db_dir: str = "", only: str = "") -> dict:
    """全量（或指定会话）导出并入库。阻塞执行，调用方决定是否放线程里。"""
    if not tool_ready():
        return {"ok": False, "error": "缺少导出工具 tools/wechat-chat-export"}
    if not wechat_running():
        return {"ok": False, "error": "微信没在运行，先登录电脑版微信"}
    db_dir = pick_db_dir(db_dir)
    if not db_dir:
        return {"ok": False, "error": "没有找到微信数据目录（Documents/xwechat_files）"}

    chats = list_chats(db_dir)
    if only:
        chats = [c for c in chats if only in str(c.get("name")) or only in str(c.get("username"))]
    if not chats:
        return {"ok": False, "error": "没有匹配的会话"}

    EXPORT_ROOT.mkdir(parents=True, exist_ok=True)
    _state.update(phase="exporting", total=len(chats))
    for c in chats:
        u = str(c.get("username") or "")
        try:
            if not u:
                raise ValueError("缺少会话标识")
            res = export_one(db_dir, u)
            if res.get("status") != "complete":
                raise ValueError(res.get("reason") or "导出失败")
            jf = Path(str(res.get("json_file") or ""))
            if not jf.is_file():
                raise ValueError("未找到导出文件")
            r = import_file(jf)
            if r.get("skipped") and r["skipped"] != "无可用正文":
                raise ValueError(r["skipped"])
            _state["imported"] += r["imported"]
        except Exception as exc:
            _state["failed"] += 1
            _state["message"] = f"{c.get('name') or u}: {exc}"
        finally:
            _state["done"] += 1
    return {"ok": True, **{k: _state[k] for k in ("total", "done", "failed", "imported")}, "db_dir": db_dir}


def start_sync(db_dir: str = "", only: str = "") -> dict:
    if _state["running"]:
        return {"ok": False, "error": "已经有一个同步在跑", "job": dict(_state)}
    if not _lock.acquire(blocking=False):
        return {"ok": False, "error": "同步线程忙"}

    _state.update(running=True, phase="preparing", total=0, done=0, failed=0,
                  imported=0, message="", started_at=datetime.now().isoformat(timespec="seconds"),
                  finished_at="")
    initial = dict(_state)

    def _worker():
        try:
            result = sync_all(db_dir, only)
            if not result["ok"]:
                _state.update(phase="error", message=result["error"])
            else:
                _state["phase"] = "partial" if _state["failed"] else "complete"
        except Exception as exc:
            _state.update(phase="error", message=str(exc))
        finally:
            _state.update(running=False, finished_at=datetime.now().isoformat(timespec="seconds"))
            _lock.release()

    try:
        threading.Thread(target=_worker, name="wechat-sync", daemon=True).start()
    except RuntimeError as exc:
        _state.update(running=False, phase="error", message=str(exc))
        _lock.release()
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "started": True, "job": initial}
