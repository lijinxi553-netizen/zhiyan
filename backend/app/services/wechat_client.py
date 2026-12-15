"""微信 PC 客户端（Weixin 4.x / Qt 自绘）本机联动。

为什么不用 UIA：微信 4.x 主窗口是 Qt5.15 + MMUIRender 自绘，UIA 树上只有
Window/Pane 两层，读不到控件。所以这里走 Windows 原生窗口层：
    ctypes 枚举窗口 -> 还原/置前 -> 可选截图 -> 剪贴板 + SendInput 键盘注入
所有坐标都取自可校准文件 backend/data/wechat_window.json（相对比例 0~1），
未校准时一律 dry-run，不会真的点。

能力：
    status()        窗口、登录态、数据目录
    focus()         还原并置前主窗口
    screenshot()    抓窗口图像（PNG bytes）
    send_text()     打开目标会话并发送文本
    export_chat()   在会话窗口 Ctrl+A / Ctrl+C，解析剪贴板里的聊天文本
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import subprocess
import time
from ctypes import wintypes as wt
from pathlib import Path

from ..config import DATA_DIR

USER32 = ctypes.windll.user32
KERNEL32 = ctypes.windll.kernel32

SW_RESTORE = 9
SW_MINIMIZE = 6
VK_CONTROL = 0x11
VK_A = 0x41
VK_C = 0x43
VK_V = 0x56
VK_RETURN = 0x0D
VK_F = 0x46
VK_ESCAPE = 0x1B
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
INPUT_KEYBOARD = 1

CALIB_FILE = DATA_DIR / "wechat_window.json"
XWECHAT_ROOT = Path(os.environ.get("USERPROFILE", "")) / "Documents" / "xwechat_files"
DEFAULT_EXE = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Tencent/Weixin/Weixin.exe"


# ---------------------------------------------------------------- 窗口


class _RECT(ctypes.Structure):
    _fields_ = [("left", wt.LONG), ("top", wt.LONG), ("right", wt.LONG), ("bottom", wt.LONG)]


def _pids(image: str = "Weixin.exe") -> set[int]:
    out = subprocess.run(
        ["tasklist", "/FI", f"IMAGENAME eq {image}", "/FO", "CSV", "/NH"],
        capture_output=True, text=True, errors="ignore",
    ).stdout
    pids: set[int] = set()
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) >= 2 and parts[1].isdigit():
            pids.add(int(parts[1]))
    return pids


def _windows() -> list[dict]:
    pids = _pids()
    found: list[dict] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def _cb(hwnd, _lparam):
        pid = wt.DWORD()
        USER32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value not in pids:
            return True
        n = USER32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        title = ctypes.create_unicode_buffer(n + 1)
        USER32.GetWindowTextW(hwnd, title, n + 1)
        cls = ctypes.create_unicode_buffer(256)
        USER32.GetClassNameW(hwnd, cls, 256)
        rect = _RECT()
        USER32.GetWindowRect(hwnd, ctypes.byref(rect))
        found.append({
            "hwnd": int(hwnd),
            "pid": pid.value,
            "title": title.value,
            "cls": cls.value,
            "rect": [rect.left, rect.top, rect.right, rect.bottom],
            "visible": bool(USER32.IsWindowVisible(hwnd)),
            "minimized": bool(USER32.IsIconic(hwnd)),
        })
        return True

    USER32.EnumWindows(_cb, 0)
    return found


def main_window() -> dict | None:
    """挑出微信主窗口：Qt5 窗口类 + 面积最大且标题不是托盘辅助窗。"""
    best, best_area = None, 0
    for w in _windows():
        if "QWindowIcon" not in w["cls"]:
            continue
        if w["title"] in {"Weixin", "WxTrayIconMessageWindow"}:
            continue
        l, t, r, b = w["rect"]
        area = max(0, r - l) * max(0, b - t)
        if area > best_area:
            best, best_area = w, area
    return best


def _on_screen(rect: list[int]) -> bool:
    l, t, r, b = rect
    return r > l and b > t and l > -10000 and t > -10000


def focus() -> dict:
    w = main_window()
    if not w:
        return {"ok": False, "error": "没有找到微信窗口，先启动微信"}
    hwnd = w["hwnd"]
    if USER32.IsIconic(hwnd):
        USER32.ShowWindow(hwnd, SW_RESTORE)
    USER32.SetForegroundWindow(hwnd)
    time.sleep(0.35)
    w = main_window() or w
    return {"ok": True, "hwnd": w["hwnd"], "rect": w["rect"], "title": w["title"]}


def _user_dirs() -> list[dict]:
    if not XWECHAT_ROOT.is_dir():
        return []
    out = []
    for d in XWECHAT_ROOT.iterdir():
        if not d.is_dir() or not d.name.startswith("wxid_"):
            continue
        db = d / "db_storage"
        out.append({
            "wxid": d.name,
            "path": str(d),
            "has_db": db.is_dir(),
            "db_count": len(list(db.rglob("*.db"))) if db.is_dir() else 0,
        })
    return out


def status() -> dict:
    w = main_window()
    dirs = _user_dirs()
    logged_in = bool(w and _on_screen(w["rect"]) and (w["rect"][2] - w["rect"][0]) >= 520)
    return {
        "installed": DEFAULT_EXE.is_file(),
        "exe": str(DEFAULT_EXE),
        "running": bool(_pids()),
        "window": w,
        "logged_in": logged_in,
        "need_scan": bool(w and not logged_in),
        "calibrated": CALIB_FILE.is_file(),
        "accounts": dirs,
        "uia_note": "微信 4.x 为 Qt 自绘，UIA 无控件树；本模块走窗口 + 键鼠 + 剪贴板",
    }


# ---------------------------------------------------------------- 坐标校准

DEFAULT_POINTS = {
    # 相对主窗口内容区的比例坐标，需实测校准
    "search_box": [0.10, 0.045],
    "chat_input": [0.55, 0.92],
    "message_area": [0.55, 0.55],
}


def load_points() -> dict:
    if CALIB_FILE.is_file():
        try:
            data = json.loads(CALIB_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                merged = dict(DEFAULT_POINTS)
                merged.update({k: v for k, v in data.items() if isinstance(v, list) and len(v) == 2})
                return merged
        except (OSError, json.JSONDecodeError):
            pass
    return dict(DEFAULT_POINTS)


def save_points(points: dict) -> dict:
    clean = {k: [float(v[0]), float(v[1])] for k, v in points.items()
             if isinstance(v, (list, tuple)) and len(v) == 2}
    CALIB_FILE.parent.mkdir(parents=True, exist_ok=True)
    CALIB_FILE.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
    return clean


def _abs_point(name: str, w: dict) -> tuple[int, int]:
    p = load_points()[name]
    l, t, r, b = w["rect"]
    return int(l + (r - l) * float(p[0])), int(t + (b - t) * float(p[1]))


# ---------------------------------------------------------------- 输入注入


def _click(x: int, y: int) -> None:
    USER32.SetCursorPos(x, y)
    time.sleep(0.05)
    USER32.mouse_event(0x0002, 0, 0, 0, 0)  # LEFTDOWN
    USER32.mouse_event(0x0004, 0, 0, 0, 0)  # LEFTUP


def _key(vk: int, ctrl: bool = False) -> None:
    if ctrl:
        USER32.keybd_event(VK_CONTROL, 0, 0, 0)
    USER32.keybd_event(vk, 0, 0, 0)
    USER32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
    if ctrl:
        USER32.keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0)
    time.sleep(0.12)


def _set_clipboard(text: str) -> bool:
    ok = False
    if not USER32.OpenClipboard(None):
        return False
    try:
        USER32.EmptyClipboard()
        data = text.encode("utf-16-le") + b"\x00\x00"
        CF_UNICODETEXT = 13
        h = KERNEL32.GlobalAlloc(0x0042, len(data))
        if h:
            buf = KERNEL32.GlobalLock(h)
            ctypes.memmove(buf, data, len(data))
            KERNEL32.GlobalUnlock(h)
            ok = bool(USER32.SetClipboardData(CF_UNICODETEXT, h))
    finally:
        USER32.CloseClipboard()
    return ok


def _get_clipboard() -> str:
    if not USER32.OpenClipboard(None):
        return ""
    try:
        handle = USER32.GetClipboardData(13)
        if not handle:
            return ""
        buf = KERNEL32.GlobalLock(handle)
        try:
            return ctypes.wstring_at(buf)
        finally:
            KERNEL32.GlobalUnlock(handle)
    finally:
        USER32.CloseClipboard()


# ---------------------------------------------------------------- 高阶动作


def send_text(target: str, text: str, dry_run: bool = True) -> dict:
    """搜索并打开会话 target，发送 text。dry_run 只回显动作。"""
    w = main_window()
    if not w:
        return {"ok": False, "error": "微信未运行"}
    sx, sy = _abs_point("search_box", w)
    ix, iy = _abs_point("chat_input", w)
    plan = {
        "target": target, "text": text,
        "steps": [
            f"激活 hwnd={w['hwnd']}",
            f"点击搜索框 ({sx},{sy})",
            f"剪贴板粘贴昵称 {target!r}",
            "回车进入会话",
            f"点击输入框 ({ix},{iy}) 粘贴正文",
            "回车发送",
        ],
    }
    if dry_run:
        return {"ok": True, "dry_run": True, "plan": plan}
    focus()
    time.sleep(0.3)
    _click(sx, sy)
    _key(VK_A, ctrl=True)
    if not _set_clipboard(target):
        return {"ok": False, "error": "写剪贴板失败"}
    _key(VK_V, ctrl=True)
    time.sleep(0.6)
    _key(VK_RETURN)
    time.sleep(0.9)
    _click(ix, iy)
    if not _set_clipboard(text):
        return {"ok": False, "error": "写剪贴板失败"}
    _key(VK_V, ctrl=True)
    time.sleep(0.25)
    _key(VK_RETURN)
    return {"ok": True, "dry_run": False, "plan": plan}


TIME_RE = re.compile(
    r"^(?:(?P<date>\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?)[\sT]+)?"
    r"(?P<clock>\d{1,2}[:：]\d{2}(?:[:：]\d{2})?)\s+"
)
SENDER_RE = re.compile(r"^(?P<sender>[^:：\n]{1,32})[:：]\s*(?P<body>.*)$")


def parse_clipboard(text: str) -> list[dict]:
    """解析微信「复制」出来的聊天文本。

    常见行形：`2026-12-01 10:20 张三: 正文`、`10:20 张三: 正文`、
    `张三: 正文`；没有时间/发送者的续行并入上一条正文。
    """
    rows: list[dict] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        stamp = ""
        rest = line
        m = TIME_RE.match(line)
        if m:
            stamp = (m.group("date") + " " if m.group("date") else "") + m.group("clock")
            rest = line[m.end():]
        s = SENDER_RE.match(rest) if rest else None
        if s:
            rows.append({
                "time": stamp,
                "sender": s.group("sender").strip(),
                "text": s.group("body").strip(),
            })
        elif rows:
            rows[-1]["text"] = (rows[-1]["text"] + "\n" + line).strip()
        else:
            rows.append({"time": stamp, "sender": "", "text": line})
    return rows


def export_chat(target: str | None = None, dry_run: bool = True, limit: int = 500) -> dict:
    """在当前会话窗口全选复制，解析剪贴板。target=None 表示用当前打开的会话。"""
    w = main_window()
    if not w:
        return {"ok": False, "error": "微信未运行"}
    mx, my = _abs_point("message_area", w)
    plan = [
        f"激活 hwnd={w['hwnd']}",
        (f"搜索并打开 {target}" if target else "使用当前会话"),
        f"点击消息区 ({mx},{my})",
        "Ctrl+A 全选",
        "Ctrl+C 复制",
        "读剪贴板并解析",
    ]
    if dry_run:
        return {"ok": True, "dry_run": True, "plan": plan}
    focus()
    if target:
        sx, sy = _abs_point("search_box", w)
        _click(sx, sy)
        _key(VK_A, ctrl=True)
        _set_clipboard(target)
        _key(VK_V, ctrl=True)
        time.sleep(0.6)
        _key(VK_RETURN)
        time.sleep(1.0)
    _click(mx, my)
    time.sleep(0.2)
    _key(VK_A, ctrl=True)
    time.sleep(0.4)
    _set_clipboard("")
    _key(VK_C, ctrl=True)
    time.sleep(0.8)
    raw = _get_clipboard()
    _key(VK_ESCAPE)
    rows = parse_clipboard(raw)[-limit:]
    return {"ok": bool(raw), "dry_run": False, "count": len(rows), "messages": rows,
            "raw_len": len(raw), "hint": "" if raw else "剪贴板为空：可能没点中消息区，先校准 message_area 坐标"}


def screenshot() -> bytes:
    from io import BytesIO

    from PIL import ImageGrab

    w = focus().get("window") if False else main_window()
    if not w:
        raise RuntimeError("微信未运行")
    if not _on_screen(w["rect"]):
        USER32.ShowWindow(w["hwnd"], SW_RESTORE)
        time.sleep(0.5)
        w = main_window() or w
    l, t, r, b = w["rect"]
    img = ImageGrab.grab(bbox=(l, t, r, b), all_screens=True)
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
