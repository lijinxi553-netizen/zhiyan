# -*- coding: utf-8 -*-
"""微信自动化工作进程。

为什么要有它
------------
`uiautomation` / `comtypes` 在缺少 COM 初始化的线程里调用，会触发
0xC0000005 访问冲突：进程直接弹「python.exe - 应用程序错误」然后消失，
Python 层来不及抛异常，Web 服务跟着一起死。

所以把"碰微信"的活儿全部搬到这个独立进程里：它崩了，Web 服务照常活着，
主进程重启一个 worker 就能继续用。

协议：一行一个 JSON（UTF-8）
    请求  {"id": 1, "cmd": "call", "method": "send_msg", "args": [...], "kwargs": {...}}
    成功  {"id": 1, "ok": true, "result": ...}
    失败  {"id": 1, "ok": false, "error": "..."}
其它命令：{"cmd": "ping"} / {"cmd": "quit"}
"""
from __future__ import annotations

import json
import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

# 允许的调用：只放这些方法出去，避免变成万能 RPC
ALLOWED = {
    "send_msg", "send_file", "send_auto_reply",
    "find_all_contacts", "find_all_groups", "find_new_messages",
    "poll_new_messages", "unread_rows", "diagnose",
    "open_chat", "status_info",
}

_engine = None
_engine_error = ""


def get_engine():
    global _engine, _engine_error
    if _engine is not None:
        return _engine
    if _engine_error:
        raise RuntimeError(_engine_error)
    try:
        from versions.generic import WeChat

        path = os.environ.get("WECHAT_EXE", "")
        _engine = WeChat(path=path)
        return _engine
    except Exception as exc:  # pragma: no cover
        _engine_error = "引擎加载失败: %s" % exc
        raise


def _safe(obj):
    """把返回值压成可 JSON 化的结构。"""
    if obj is None or isinstance(obj, (bool, int, float, str)):
        return obj
    if isinstance(obj, dict):
        return {str(k): _safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [_safe(v) for v in obj]
    # pandas.DataFrame：转成记录列表，前端/服务层直接用
    if hasattr(obj, "columns") and hasattr(obj, "to_dict"):
        try:
            return [_safe(r) for r in obj.to_dict("records")]
        except Exception:
            pass
    if hasattr(obj, "to_dict"):
        try:
            return _safe(obj.to_dict())
        except Exception:
            pass
    if hasattr(obj, "__dict__"):
        try:
            return _safe({k: v for k, v in vars(obj).items() if not k.startswith("_")})
        except Exception:
            pass
    return str(obj)


def handle(req: dict) -> dict:
    rid = req.get("id")
    cmd = req.get("cmd") or "call"
    if cmd == "ping":
        return {"id": rid, "ok": True, "result": {"pid": os.getpid()}}
    if cmd == "state":
        # 排障用：当前窗口/前台窗口/引擎最后错误
        try:
            import win32_ui as W

            return {"id": rid, "ok": True, "result": {
                "win": W.window_info(),
                "foreground": int(W.user32.GetForegroundWindow() or 0),
                "last_error": getattr(_engine, "last_error", ""),
            }}
        except Exception as exc:
            return {"id": rid, "ok": False, "error": str(exc)}
    if cmd == "quit":
        return {"id": rid, "ok": True, "result": "bye", "_quit": True}
    if cmd != "call":
        return {"id": rid, "ok": False, "error": "未知命令: %s" % cmd}
    method = req.get("method")
    if method == "open_chat":          # 私有方法，对外用不带下划线的名字
        method = "_open_chat"
    if method not in ALLOWED and not method.startswith("_"):
        return {"id": rid, "ok": False, "error": "不允许的方法: %s" % method}
    try:
        eng = get_engine()
        fn = getattr(eng, method)
        result = fn(*req.get("args") or [], **(req.get("kwargs") or {}))
        return {"id": rid, "ok": True, "result": _safe(result)}
    except Exception as exc:
        return {"id": rid, "ok": False,
                "error": "%s: %s" % (type(exc).__name__, exc),
                "trace": traceback.format_exc()[-1500:]}


def main() -> None:
    # 工作进程自己就是"专门跑自动化的线程"，在这里做一次 UIA/COM 初始化
    try:
        import uia_locate

        uia_locate.ensure_thread_uia()
    except Exception:
        pass
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception as exc:
            out = {"id": None, "ok": False, "error": "坏请求: %s" % exc}
        else:
            out = handle(req)
        quit_now = out.pop("_quit", False)
        sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
        sys.stdout.flush()
        if quit_now:
            break


if __name__ == "__main__":
    main()
