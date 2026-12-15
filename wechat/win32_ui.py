# -*- coding: utf-8 -*-
"""纯 Win32 交互层：完全不依赖 UIAutomation 控件树。

微信 4.x 主窗口是 Qt 自绘，未开启「讲述人」时 UIA 树是空的（只有一层 Window），
此时任何 *Control(Depth=..) 的定位方式都失效。本模块只用 Win32 API：

    EnumWindows / GetWindowRect      → 找窗口、算相对坐标
    ShowWindow / SetForegroundWindow → 还原并置前
    SetCursorPos + mouse_event       → 点击（比例坐标）
    keybd_event                      → Ctrl+A / Ctrl+C / Ctrl+V / Enter
    CF_UNICODETEXT / CF_HDROP        → 文本与文件剪贴板

它和 uia_locate.py 是两条互补的路径：控件树可用时走结构定位（快、能列出联系人），
控件树为空时走本模块（慢一点，但跨版本、跨分辨率稳定）。
"""
from __future__ import annotations

import ctypes
import os
import time
from ctypes import wintypes as wt

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

# 关键：开启 DPI 感知。进程默认是"DPI 不感知"的，在 125%/150% 缩放下
# GetWindowRect 返回的是被虚拟化的坐标，而 SetCursorPos 用的是物理像素，
# 两者不一致会导致点击整体偏移 —— 这是自动化"点了没反应"最常见的原因。
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PER_MONITOR_DPI_AWARE
except Exception:
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass

SW_RESTORE = 9
SW_SHOW = 5
VK_CONTROL = 0x11
VK_SHIFT = 0x10
VK_RETURN = 0x0D
VK_ESCAPE = 0x1B
VK_A = 0x41
VK_C = 0x43
VK_V = 0x56
VK_DELETE = 0x2E
KEYEVENTF_KEYUP = 0x0002
CF_UNICODETEXT = 13
CF_HDROP = 15
GMEM_MOVEABLE = 0x0002

PROCESS_NAMES = ("Weixin.exe", "WeChat.exe")
AUX_TITLES = ("Weixin", "WxTrayIconMessageWindow", "WeChat")
AUX_CLASS_HINTS = ("TrayIcon", "MessageWindow", "ToolTip", "Shadow", "IME")


class RECT(ctypes.Structure):
    _fields_ = [("left", wt.LONG), ("top", wt.LONG), ("right", wt.LONG), ("bottom", wt.LONG)]


class DROPFILES(ctypes.Structure):
    _fields_ = [("pFiles", wt.DWORD), ("pt", wt.POINT), ("fNC", wt.BOOL), ("fWide", wt.BOOL)]


# ------------------------------------------------------------------ 显式声明原型
# 64 位下句柄是 8 字节，不声明 restype 会被截断成 int32，导致快照/剪贴板句柄失效。
kernel32.CreateToolhelp32Snapshot.restype = wt.HANDLE
kernel32.CreateToolhelp32Snapshot.argtypes = (wt.DWORD, wt.DWORD)
kernel32.Process32First.restype = wt.BOOL
kernel32.Process32First.argtypes = (wt.HANDLE, ctypes.c_void_p)
kernel32.Process32Next.restype = wt.BOOL
kernel32.Process32Next.argtypes = (wt.HANDLE, ctypes.c_void_p)
kernel32.CloseHandle.argtypes = (wt.HANDLE,)
kernel32.GlobalAlloc.restype = wt.HGLOBAL
kernel32.GlobalAlloc.argtypes = (wt.UINT, ctypes.c_size_t)
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalLock.argtypes = (wt.HGLOBAL,)
kernel32.GlobalUnlock.argtypes = (wt.HGLOBAL,)

user32.GetWindowThreadProcessId.argtypes = (wt.HWND, ctypes.POINTER(wt.DWORD))
user32.GetWindowTextLengthW.argtypes = (wt.HWND,)
user32.GetWindowTextW.argtypes = (wt.HWND, wt.LPWSTR, ctypes.c_int)
user32.GetClassNameW.argtypes = (wt.HWND, wt.LPWSTR, ctypes.c_int)
user32.GetWindowRect.argtypes = (wt.HWND, ctypes.POINTER(RECT))
user32.IsWindowVisible.argtypes = (wt.HWND,)
user32.IsIconic.argtypes = (wt.HWND,)
user32.ShowWindow.argtypes = (wt.HWND, ctypes.c_int)
user32.SetForegroundWindow.argtypes = (wt.HWND,)
user32.GetForegroundWindow.restype = wt.HWND
user32.OpenClipboard.argtypes = (wt.HWND,)
user32.SetClipboardData.restype = wt.HANDLE
user32.SetClipboardData.argtypes = (wt.UINT, wt.HANDLE)
user32.GetClipboardData.restype = wt.HANDLE
user32.GetClipboardData.argtypes = (wt.UINT,)


# ------------------------------------------------------------------ 进程 / 窗口
def _pids() -> set[int]:
    TH32CS_SNAPPROCESS = 0x00000002

    class PROCESSENTRY32(ctypes.Structure):
        _fields_ = [
            ("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
            ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)), ("th32ModuleID", wt.DWORD),
            ("cntThreads", wt.DWORD), ("th32ParentProcessID", wt.DWORD),
            ("pcPriClassBase", ctypes.c_long), ("dwFlags", wt.DWORD),
            ("szExeFile", ctypes.c_char * 260),
        ]

    pids: set[int] = set()
    try:
        snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if snap in (0, -1):
            return pids
        entry = PROCESSENTRY32()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32)
        ok = kernel32.Process32First(snap, ctypes.byref(entry))
        while ok:
            raw = bytes(entry.szExeFile).split(b"\x00", 1)[0]
            name = raw.decode("mbcs", "ignore")
            if name in PROCESS_NAMES:
                pids.add(int(entry.th32ProcessID))
            ok = kernel32.Process32Next(snap, ctypes.byref(entry))
        kernel32.CloseHandle(snap)
    except Exception:
        pass
    return pids


def get_rect(hwnd: int) -> list[int]:
    r = RECT()
    user32.GetWindowRect(wt.HWND(hwnd), ctypes.byref(r))
    return [int(r.left), int(r.top), int(r.right), int(r.bottom)]


def _looks_like_wechat(title: str, cls: str, pid: int, pids: set[int]) -> bool:
    """只有明确的微信特征才算，避免把其它 Qt 程序（远程桌面等）当成微信。"""
    if title.strip() in ("微信", "Weixin", "WeChat"):
        return True
    if "mmui" in cls.lower():
        return True
    if pid in pids and "XWindowIcon" in cls:
        return True
    return False


def list_windows(only_wechat: bool = True) -> list[dict]:
    """枚举顶层窗口。

    注意：不按进程过滤。某些环境下（受保护进程 / 不同会话）Toolhelp 快照里
    看不到微信主进程，但窗口本身是可见的，因此以「窗口类 + 标题」识别更稳。
    """
    pids = _pids() if only_wechat else set()
    found: list[dict] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def _cb(hwnd, _lparam):
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        n = user32.GetWindowTextLengthW(hwnd)
        title = ""
        if n > 0:
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            title = buf.value
        cls_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls_buf, 256)
        cls = cls_buf.value
        if only_wechat and not _looks_like_wechat(title, cls, int(pid.value), pids):
            return True
        rect = get_rect(int(hwnd))
        found.append({
            "hwnd": int(hwnd),
            "pid": int(pid.value),
            "title": title,
            "cls": cls,
            "rect": rect,
            "visible": bool(user32.IsWindowVisible(hwnd)),
            "minimized": bool(user32.IsIconic(hwnd)),
            # 最小化/托盘隐藏时矩形会跑到屏幕外（-32000），单独标记
            "offscreen": bool(rect[2] <= rect[0] or rect[3] <= rect[1]
                              or rect[0] < -10000 or rect[1] < -10000),
        })
        return True

    user32.EnumWindows(_cb, 0)
    return found


def main_window() -> dict | None:
    """取微信主窗口：优先标题就是「微信」，其次面积最大、非托盘/提示窗。

    注意：微信按 Esc 会「隐藏到托盘」，此时窗口仍然存在但不可见，
    所以这里不要求 visible，交给 focus() 去 ShowWindow 还原。
    """
    best, best_score = None, -1.0
    for w in list_windows():
        left, top, right, bottom = w["rect"]
        width, height = right - left, bottom - top
        minimized = w["minimized"] or w["offscreen"]
        # 最小化/隐藏时 Windows 给的是无意义的小矩形，不能按尺寸过滤
        if not minimized and (width < 300 or height < 200):
            continue
        if "TrayIcon" in w["cls"] or "Shadow" in w["cls"] or "ToolTip" in w["cls"]:
            continue
        score = float(max(width, 0) * max(height, 0))
        if w["title"].strip() in ("微信", "Weixin", "WeChat"):
            score += 1e12
        if not w["visible"]:
            score -= 1e11
        if w["minimized"] or w["offscreen"]:
            score -= 1e11
        if score > best_score:
            best, best_score = w, score
    return best


# 布局锚点：微信左侧会话栏宽度是固定的（约 355px），所以用"像素偏移"比比例更稳，
# 窗口拉宽时比例会漂，像素偏移不会。
def point(hwnd: int, name: str) -> tuple[int, int]:
    """返回窗口内某个操作点的屏幕物理坐标。

    微信 4.x 有两种列表布局（带文字的正常列表 / 只有头像的紧凑列表），
    两边的「左侧竖栏」都是固定约 100px，所以锚点统一按"左边界 + 固定像素偏移"
    计算 —— 这样两种布局、任意窗口宽度都能命中。
    """
    left, top, right, bottom = get_rect(hwnd)
    height = bottom - top
    if name == "search_box":          # 搜索框/搜索图标（紧凑模式下是图标）
        return left + 150, top + 80
    if name == "first_chat":          # 会话列表第一行
        return left + 150, top + 155
    if name == "search_result":       # 搜索结果下拉里的行
        return left + 260, top + int(height * 0.50)
    if name == "message_area":        # 消息区
        return left + 500, top + int(height * 0.45)
    if name == "chat_input":          # 输入框
        return left + 600, bottom - 126
    if name == "send_button":
        return right - 80, bottom - 58
    return (left + right) // 2, (top + bottom) // 2


def wait_window(timeout: float = 3.0, restore: bool = True) -> dict | None:
    """等微信主窗口出现；最小化/隐藏（移到 -32000）时会自动还原。"""
    deadline = time.time() + timeout
    while True:
        w = main_window()
        if w is not None:
            if restore and (w["minimized"] or w["offscreen"] or not w["visible"]):
                ensure_visible(w["hwnd"])
                w = main_window() or w
            return w
        if time.time() >= deadline:
            return None
        time.sleep(0.2)


def ensure_visible(hwnd: int) -> bool:
    """把窗口从最小化/托盘隐藏状态还原出来，并返回是否已可见。"""
    if not hwnd:
        return False
    try:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
            time.sleep(0.35)
        if not user32.IsWindowVisible(hwnd):
            user32.ShowWindow(hwnd, SW_SHOW)
            time.sleep(0.25)
        w = main_window()
        if w and w["offscreen"]:
            # 被移到屏幕外：搬回主屏再显示
            left, top, right, bottom = w["rect"]
            user32.ShowWindow(hwnd, SW_RESTORE)
            user32.SetWindowPos(hwnd, 0, 40, 40, max(800, right - left),
                                max(600, bottom - top), SWP_SHOWWINDOW)
            time.sleep(0.3)
            w = main_window()
        return bool(w and w["visible"] and not w["offscreen"])
    except Exception:
        return False


HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_SHOWWINDOW = 0x0040

user32.SetWindowPos.argtypes = (wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wt.UINT)
user32.AttachThreadInput.argtypes = (wt.DWORD, wt.DWORD, wt.BOOL)
kernel32.GetCurrentThreadId.restype = wt.DWORD


def focus(hwnd: int, settle: float = 0.35) -> bool:
    """把窗口强制拉到前台。

    Windows 有"前台锁"：后台程序调用 SetForegroundWindow 会静默失败。
    这里用 topmost 切换 + AttachThreadInput 两条常见解法，最后用
    GetForegroundWindow 校验，返回真实结果（调用方据此决定是否继续点）。
    """
    if not hwnd:
        return False
    if not user32.IsWindowVisible(hwnd):
        user32.ShowWindow(hwnd, SW_SHOW)   # 微信按 Esc 会隐藏到托盘
        time.sleep(0.2)
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
        time.sleep(0.25)
    if user32.GetForegroundWindow() != hwnd:
        # 1) 置顶再取消置顶，绕开前台锁
        user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                            SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
        user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0,
                            SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
        user32.SetForegroundWindow(hwnd)
    if user32.GetForegroundWindow() != hwnd:
        # 2) 挂到当前前台线程的输入队列上再抢
        fg = user32.GetForegroundWindow()
        fg_tid = user32.GetWindowThreadProcessId(fg, None)
        cur_tid = kernel32.GetCurrentThreadId()
        attached = False
        try:
            attached = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
            user32.SetForegroundWindow(hwnd)
        finally:
            if attached:
                user32.AttachThreadInput(cur_tid, fg_tid, False)
    time.sleep(settle)
    return user32.GetForegroundWindow() == hwnd


# ------------------------------------------------------------------ 鼠标 / 键盘
def click(x: int, y: int, wait: float = 0.2):
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.05)
    user32.mouse_event(0x0002, 0, 0, 0, 0)  # LEFTDOWN
    user32.mouse_event(0x0004, 0, 0, 0, 0)  # LEFTUP
    time.sleep(wait)


def click_rel(hwnd: int, rx: float, ry: float, wait: float = 0.25):
    left, top, right, bottom = get_rect(hwnd)
    x = int(left + (right - left) * rx)
    y = int(top + (bottom - top) * ry)
    click(x, y, wait)
    return x, y


def key(vk: int, ctrl: bool = False, shift: bool = False, wait: float = 0.12):
    if ctrl:
        user32.keybd_event(VK_CONTROL, 0, 0, 0)
    if shift:
        user32.keybd_event(VK_SHIFT, 0, 0, 0)
    user32.keybd_event(vk, 0, 0, 0)
    user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
    if shift:
        user32.keybd_event(VK_SHIFT, 0, KEYEVENTF_KEYUP, 0)
    if ctrl:
        user32.keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0)
    time.sleep(wait)


def enter(wait: float = 0.2):
    key(VK_RETURN, wait=wait)


def select_all():
    key(VK_A, ctrl=True)


def copy():
    key(VK_C, ctrl=True)


def paste():
    key(VK_V, ctrl=True)


def clear_input():
    key(VK_A, ctrl=True)
    key(VK_DELETE)


# ------------------------------------------------------------------ 剪贴板
def _open_clipboard(retries: int = 12) -> bool:
    for _ in range(retries):
        if user32.OpenClipboard(None):
            return True
        time.sleep(0.06)
    return False


def set_clipboard_text(text: str) -> bool:
    if not _open_clipboard():
        return False
    try:
        user32.EmptyClipboard()
        data = text.encode("utf-16-le") + b"\x00\x00"
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not handle:
            return False
        ptr = kernel32.GlobalLock(handle)
        # GlobalLock 失败会返回 NULL；直接 memmove 到 NULL 会造成
        # 0xC0000005 访问冲突（进程弹「应用程序错误」后直接消失）。
        if not ptr:
            kernel32.GlobalFree(handle)
            return False
        ctypes.memmove(ctypes.c_void_p(ptr), data, len(data))
        kernel32.GlobalUnlock(handle)
        return bool(user32.SetClipboardData(CF_UNICODETEXT, handle))
    finally:
        user32.CloseClipboard()


def get_clipboard_text() -> str:
    if not _open_clipboard():
        return ""
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ctypes.c_void_p(ptr))
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def set_clipboard_files(paths: list[str]) -> bool:
    """CF_HDROP：把文件列表放进剪贴板，粘进微信即为发送文件。"""
    files = [os.path.abspath(p).replace("/", "\\") for p in paths if p]
    if not files:
        return False
    payload = ("\0".join(files) + "\0\0").encode("utf-16-le")
    drop = DROPFILES()
    drop.pFiles = ctypes.sizeof(DROPFILES)
    drop.fWide = True
    blob = bytes(drop) + payload
    if not _open_clipboard():
        return False
    try:
        user32.EmptyClipboard()
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(blob))
        if not handle:
            return False
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            kernel32.GlobalFree(handle)
            return False
        ctypes.memmove(ctypes.c_void_p(ptr), blob, len(blob))
        kernel32.GlobalUnlock(handle)
        return bool(user32.SetClipboardData(CF_HDROP, handle))
    finally:
        user32.CloseClipboard()


def type_text(text: str, wait: float = 0.25) -> bool:
    """走剪贴板粘贴，中文不会受输入法影响。"""
    if not set_clipboard_text(text):
        return False
    time.sleep(0.06)
    paste()
    time.sleep(wait)
    return True


def capture(hwnd: int):
    """截取窗口区域，返回 numpy 数组（RGB）。"""
    from PIL import ImageGrab

    left, top, right, bottom = get_rect(hwnd)
    img = ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True)
    return img, (left, top, right, bottom)


def unread_rows(hwnd: int) -> list[dict]:
    """用截图找会话列表里的未读红点。

    微信 4.x 把未读数画成头像右上角的小红点/数字，位置固定在列表列 x≈110..175、
    每行顶部往下十几像素处。这只依赖颜色，不依赖控件树，也不依赖版本号，
    所以微信怎么升级都不会失效。

    返回 [{"y": 红点中心(窗口坐标), "click": (x, y) 屏幕坐标}]。
    """
    try:
        import numpy as np

        img, (left, top, right, bottom) = capture(hwnd)
        arr = np.asarray(img.convert("RGB")).astype(int)
        zone = arr[:, 110:178]
        red = (zone[:, :, 0] > 190) & (zone[:, :, 1] < 110) & (zone[:, :, 2] < 110)
        ys = np.where(red.any(axis=1))[0]
        if not len(ys):
            return []
        clusters, start, prev = [], int(ys[0]), int(ys[0])
        for y in ys[1:]:
            y = int(y)
            if y - prev > 8:
                clusters.append((start, prev))
                start = y
            prev = y
        clusters.append((start, prev))

        rows = []
        list_top = int((bottom - top) * 0.09)
        for y0, y1 in clusters:
            height = y1 - y0
            if height < 14 or height > 28 or y0 < list_top:
                continue
            band = red[y0:y1 + 1]
            xs = np.where(band.any(axis=0))[0]
            if not len(xs):
                continue
            width = int(xs.max() - xs.min()) + 1
            if not (0.5 <= width / max(1, height) <= 2.2):
                continue
            if band.sum() < 0.28 * max(1, height * width):
                continue
            center = (y0 + y1) // 2
            rows.append({
                "y": center,
                "row_center": top + center + 12,
                "click": (left + 270, top + center + 12),
            })
        return rows
    except Exception:
        return []


def window_info() -> dict:
    w = main_window()
    if not w:
        return {"found": False, "running": bool(_pids())}
    left, top, right, bottom = w["rect"]
    offscreen = right <= left or bottom <= top or left < -10000 or top < -10000
    return {
        "found": bool(w["visible"] and not offscreen and not w["minimized"]),
        "running": True,
        "hwnd": w["hwnd"],
        "cls": w["cls"],
        "title": w["title"],
        "rect": w["rect"],
        "size": [max(0, right - left), max(0, bottom - top)],
        "minimized": w["minimized"],
        "offscreen": offscreen,
        "hint": "" if not (w["minimized"] or offscreen) else "窗口已最小化/隐藏，可用 ensure_visible() 还原",
    }


if __name__ == "__main__":
    import json
    import sys

    print(json.dumps(window_info(), ensure_ascii=False, indent=2))
    info = window_info()
    if info.get("found"):
        print("相对坐标自检：窗口", info["size"])
        print("搜索框约 (%d,%d)" % (
            int(info["rect"][0] + (info["rect"][2] - info["rect"][0]) * 0.10),
            int(info["rect"][1] + (info["rect"][3] - info["rect"][1]) * 0.045)))
    sys.exit(0)
