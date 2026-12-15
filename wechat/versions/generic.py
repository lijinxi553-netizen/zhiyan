# -*- coding: utf-8 -*-
"""全版本适配的微信自动化引擎（通用适配层）。

两条互补的执行后端，自动切换
----------------------------
A. **UIA 结构后端**（控件树可读时，例如开启了 Windows「讲述人」）
   用控件类型 + ClassName 特征 + 本地化 Name + 结构关系（"子项最多的列表"、
   "最靠下的输入框"）定位，不写死 Depth，所以小版本升级一般不受影响。

B. **Win32 原生后端**（微信 4.x 默认 Qt 自绘、控件树为空时）
   完全不碰控件树：EnumWindows 找窗口 → 比例坐标点击 → Ctrl+A/Ctrl+C/Ctrl+V
   /Enter 键鼠注入 → 剪贴板读写。这条路跟控件结构、深度、版本号都无关，
   只与窗口布局比例有关，因此天然跨版本。

自动回复的轮询顺序
------------------
1. 结构扫描会话列表（后端 A 可用时，快，一次拿到全部会话）；
2. 结构不可用时，只对**配置了规则的联系人**逐个打开会话、复制聊天记录、
   取最后一行做比对（后端 B，慢一点但几乎不会因版本失效）。

坐标可以通过 ``backend/data/wechat_window.json`` 覆盖（与网页端校准文件共用）::

    {"search_box": [0.10, 0.045], "chat_input": [0.55, 0.92], "message_area": [0.55, 0.55]}

命令行自检::

    cd wechat
    python -m versions.generic            # 版本号 + 后端 + 锚点 + 会话列表
    python -m versions.generic --send 文件传输助手 "自检消息"   # 真发一条
"""
from __future__ import annotations

import ctypes
import json
import os
import random
import re
import sys
import time
from pathlib import Path
from typing import List

try:
    import uiautomation as auto
except Exception:  # pragma: no cover
    auto = None

try:
    import pandas as pd
except Exception:  # pragma: no cover
    pd = None

import uia_locate as L
import win32_ui as W
from wechat_locale import WeChatLocale

try:
    from clipboard import setClipboardFiles as _legacy_set_clipboard_files
except Exception:  # pragma: no cover
    _legacy_set_clipboard_files = None


# 比例坐标（窗口内相对位置，分辨率无关）
# 实测自微信 4.2.1.52 / 150% 缩放的 1446×1016 窗口：搜索框在左上、输入框在右下、
# 消息区在中间。不同分辨率下比例基本一致，个别皮肤可在 wechat_window.json 覆盖。
DEFAULT_POINTS = {
    "search_box": [0.173, 0.082],
    "chat_input": [0.653, 0.876],
    "message_area": [0.650, 0.440],
    "send_button": [0.944, 0.943],
}
REL_CHAT_TAB = (0.026, 0.16)
REL_CONTACTS_TAB = (0.026, 0.24)

_UNREAD_HINTS = ("badge", "red", "unread", "dot", "count")
_TIME_RE = re.compile(
    r"^(?:(?P<date>\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?)[\sT]+)?"
    r"(?P<clock>\d{1,2}[:：]\d{2}(?::\d{2})?)\s*"
)
_SENDER_RE = re.compile(r"^(?P<sender>[^:：\n]{1,32})[:：]\s*(?P<body>.*)$")


def detect_wechat_version(path: str = "") -> str:
    """读取 Weixin.exe 的文件版本（不启动进程、不依赖界面）。"""
    if not path or not os.path.isfile(path):
        return ""
    try:
        from ctypes import wintypes

        class VS_FIXEDFILEINFO(ctypes.Structure):
            _fields_ = [
                ("dwSignature", wintypes.DWORD),
                ("dwStrucVersion", wintypes.DWORD),
                ("dwFileVersionMS", wintypes.DWORD),
                ("dwFileVersionLS", wintypes.DWORD),
                ("dwProductVersionMS", wintypes.DWORD),
                ("dwProductVersionLS", wintypes.DWORD),
                ("dwFileFlagsMask", wintypes.DWORD),
                ("dwFileFlags", wintypes.DWORD),
                ("dwFileOS", wintypes.DWORD),
                ("dwFileType", wintypes.DWORD),
                ("dwFileSubtype", wintypes.DWORD),
                ("dwFileDateMS", wintypes.DWORD),
                ("dwFileDateLS", wintypes.DWORD),
            ]

        ver = ctypes.WinDLL("version")
        size = ver.GetFileVersionInfoSizeW(path, None)
        if not size:
            return ""
        buf = ctypes.create_string_buffer(size)
        if not ver.GetFileVersionInfoW(path, 0, size, buf):
            return ""
        ptr = ctypes.c_void_p()
        length = wintypes.UINT()
        if not ver.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(length)):
            return ""
        info = ctypes.cast(ptr, ctypes.POINTER(VS_FIXEDFILEINFO)).contents
        ms, ls = info.dwFileVersionMS, info.dwFileVersionLS
        return "%d.%d.%d.%d" % (ms >> 16, ms & 0xFFFF, ls >> 16, ls & 0xFFFF)
    except Exception:
        return ""


def _calibration_file() -> Path:
    return Path(__file__).resolve().parents[2] / "backend" / "data" / "wechat_window.json"


class WeChat:
    """与 versions/wechat_4_x_x_xx.py 完全相同的公开接口。"""

    def __init__(self, path: str = "", locale: str = "zh-CN"):
        self.path = path
        self.app = None
        self.auto_reply_contacts: List[str] = []
        self.auto_reply_msg = "[自动回复]您好，我现在正在忙，稍后会主动联系您，感谢理解。"
        assert locale in WeChatLocale.getSupportedLocales()
        self.lc = WeChatLocale(locale)
        self.search_wait = [0.45, 0.95]
        self.hotkey = "{Ctrl}{Alt}w"

        self.strategy = "idle"
        self.last_error = ""
        self._backend = None          # 'uia' | 'win32'
        self._win = None              # UIA 控件
        self._win_at = 0.0
        self._hwnd = 0                # Win32 句柄
        self.points = self._load_points()

    # ------------------------------------------------------------ 基础设施
    def _load_points(self) -> dict:
        points = {k: list(v) for k, v in DEFAULT_POINTS.items()}
        try:
            data = json.loads(_calibration_file().read_text(encoding="utf-8"))
            for key, value in (data or {}).items():
                if isinstance(value, (list, tuple)) and len(value) == 2:
                    points[key] = [float(value[0]), float(value[1])]
        except Exception:
            pass
        return points

    def _uia_window(self):
        if self._win is not None and (time.time() - self._win_at) < 1.5:
            return self._win
        self._win = L.get_wechat_window(timeout=0.4)
        self._win_at = time.time()
        return self._win

    def uia_ok(self) -> bool:
        """控件树是否"真的可用"。

        微信 4.x 即使能取到窗口，也可能只有一两层空 Pane —— 那种情况下列表、
        输入框全都定位不到。这里要求至少能命中一个锚点，才认为结构后端可用。
        先用 Win32 看窗口类名做一次零风险预判：Qt 自绘窗口直接判否，
        避免对枚举不出控件、还可能触发 native 崩溃的窗口调用 UIA。
        """
        try:
            if not L.legacy_uia_likely():
                return False
        except Exception:
            pass
        win = self._uia_window()
        if win is None:
            return False
        try:
            if not L.children_of(win):
                return False
            if L.find(win, ctrl_type="Edit", name=self.lc.search) is not None:
                return True
            if L.find(win, ctrl_type="Edit", name_contains=("搜索", "Search")) is not None:
                return True
            for lst in L.find_all(win, ctrl_type="List", limit=20, max_nodes=4000):
                if len(L.children_of(lst)) >= 2:
                    return True
            return False
        except Exception:
            return False

    def backend(self) -> str:
        if self._backend is None:
            self._backend = "uia" if self.uia_ok() else "win32"
        return self._backend

    def refresh_backend(self) -> str:
        self._backend = None
        return self.backend()

    def _hwnd_window(self, timeout: float = 0.6):
        win = W.wait_window(timeout)         # 最小化/隐藏会自动还原
        if win is not None:
            self._hwnd = win["hwnd"]
        return win

    def _ensure_hwnd(self) -> int:
        if self._hwnd:
            try:
                W.ensure_visible(self._hwnd)
            except Exception:
                pass
            left, top, right, bottom = W.get_rect(self._hwnd)
            if right > left and bottom > top:
                return self._hwnd
        win = self._hwnd_window(0.8)
        if win is None:
            raise RuntimeError("没有找到微信窗口，请先启动并登录微信（窗口不要最小化）")
        self._hwnd = win["hwnd"]
        return self._hwnd

    def _click_point(self, name: str, wait: float = 0.25):
        hwnd = self._ensure_hwnd()
        x, y = W.point(hwnd, name)
        W.click(x, y, wait=wait)
        return x, y

    def _click_rel(self, rx: float, ry: float, wait: float = 0.25):
        hwnd = self._ensure_hwnd()
        left, top, right, bottom = W.get_rect(hwnd)
        x = int(left + (right - left) * rx)
        y = int(top + (bottom - top) * ry)
        W.click(x, y, wait=wait)
        return x, y

    # ------------------------------------------------------------ 窗口
    def open_wechat(self):
        """确保微信窗口存在并位于前台。返回 UIA 控件或 Win32 窗口字典。"""
        if self.backend() == "uia":
            win = self._uia_window()
            if win is not None:
                hwnd = L._safe(lambda: win.NativeWindowHandle, 0)
                if hwnd:
                    W.focus(hwnd, settle=0.15)
                    self._hwnd = int(hwnd)
                return win
        # win32 后端 / UIA 窗口消失
        win = self._hwnd_window(0.3)
        if win is not None:
            W.focus(win["hwnd"], settle=0.2)
            return win
        for _ in range(5):
            if auto is not None:
                L._safe(lambda: auto.SendKeys(self.hotkey), None)
            time.sleep(0.55)
            win = self._hwnd_window(0.8)
            if win is not None:
                W.focus(win["hwnd"], settle=0.2)
                return win
        raise RuntimeError("无法打开微信窗口，请确认微信已启动并登录，且快捷键可用（默认 Ctrl+Alt+W）")

    def get_current_name(self) -> str:
        if self.backend() == "uia":
            win = self._uia_window()
            return L.name_of(win) if win is not None else ""
        info = W.window_info()
        return info.get("title", "")

    def prevent_offline(self):
        if self.backend() == "uia":
            box = self.search_box()
            if box is not None:
                L.click(box)
                return
        try:
            self._click_point("search_box", wait=0.1)
        except Exception:
            pass

    # ------------------------------------------------------------ UIA 专用锚点
    def search_box(self):
        win = self._uia_window()
        if win is None:
            return None
        box = L.find(win, ctrl_type="Edit", name=self.lc.search)
        if box is not None:
            return box
        box = L.find(win, ctrl_type="Edit", name_contains=("搜索", "Search", "搜尋"))
        if box is not None:
            return box
        edits = [e for e in L.find_all(win, ctrl_type="Edit", limit=12) if L.rect_of(e)]
        edits.sort(key=lambda e: L.rect_of(e)[1])
        return edits[0] if edits else None

    def chat_input(self):
        win = self._uia_window()
        if win is None:
            return None
        box = self.search_box()
        edits = [e for e in L.find_all(win, ctrl_type="Edit", limit=12) if L.rect_of(e)]
        if box is not None:
            box_rect = L.rect_of(box)
            edits = [e for e in edits if L.rect_of(e) != box_rect]
        edits.sort(key=lambda e: L.rect_of(e)[3])
        return edits[-1] if edits else None

    def _chat_list(self):
        win = self._uia_window()
        if win is None:
            return None
        rect = L.rect_of(win)
        width = (rect[2] - rect[0]) if rect else 1000
        best, best_score = None, -1
        for ctrl in L.find_all(win, ctrl_type="List", limit=80, max_nodes=9000):
            kids = L.children_of(ctrl)
            if len(kids) < 2:
                continue
            r = L.rect_of(ctrl)
            if not r or (r[3] - r[1]) < 120:
                continue
            left_ratio = (r[0] - (rect[0] if rect else 0)) / max(1, width)
            score = len(kids)
            if 0.10 <= left_ratio <= 0.45:
                score += 200
            if left_ratio > 0.45:
                score -= 500
            if score > best_score:
                best, best_score = ctrl, score
        return best

    def _ensure_chat_tab(self) -> bool:
        if self.backend() == "uia":
            win = self._uia_window()
            btn = L.find(win, ctrl_type="Button", cls_contains="XTabBarItem") if win else None
            if btn is not None:
                L.click(btn)
                time.sleep(0.25)
                return True
        try:
            self._click_rel(*REL_CHAT_TAB)
            return True
        except Exception:
            return False

    def _ensure_contacts_tab(self) -> bool:
        if self.backend() == "uia":
            win = self._uia_window()
            btn = L.find(win, ctrl_type="Button", name=self.lc.contacts) if win else None
            if btn is not None:
                L.click(btn)
                time.sleep(0.3)
                return True
        try:
            self._click_rel(*REL_CONTACTS_TAB)
            return True
        except Exception:
            return False

    # ------------------------------------------------------------ 打开会话
    def _open_chat(self, name: str) -> bool:
        if self.backend() == "uia":
            if self._open_chat_uia(name):
                return True
            self.refresh_backend()
        return self._open_chat_win32(name)

    def _open_chat_uia(self, name: str) -> bool:
        try:
            win = self.open_wechat()
            if not isinstance(win, dict) and win is None:
                return False
            uia_win = self._uia_window()
            if uia_win is None:
                return False
            box = self.search_box()
            if box is not None:
                L.click(box)
            else:
                self._click_rel(*DEFAULT_POINTS["search_box"])
            if auto is not None:
                auto.SendKeys("{Ctrl}a")
                auto.SendKeys("{Delete}")
            self._paste(name, wait=0.05)
            lo, hi = (self.search_wait + [self.search_wait[-1]])[:2]
            time.sleep(random.uniform(float(lo), float(hi)))
            lst = L.richest_list(uia_win, min_items=1)
            for item in L.list_items(lst):
                if "XTableCell" in L.class_of(item):
                    continue
                target = L.name_of(item)
                if target and name and name not in target:
                    continue
                L.click(item, wait=0.3)
                time.sleep(0.35)
                self._focus_input_uia()
                return True
            return False
        except Exception as exc:
            self.last_error = str(exc)[:200]
            return False

    def _open_chat_win32(self, name: str) -> bool:
        """Win32 后端打开会话：搜索框输入 → 点击结果 → 回车打开。

        注意：**不能按 Enter** —— 微信 4.x 搜索框里按 Enter 会打开右侧「搜一搜」
        网页面板，而不是打开聊天。所以要点击结果行。
        """
        try:
            hwnd = self._ensure_hwnd()
            if not W.focus(hwnd, settle=0.15):
                raise RuntimeError("微信窗口无法切到前台（可能被其它全屏/置顶窗口挡住）")
            # 1) 聚焦搜索框并输入
            x, y = W.point(hwnd, "search_box")
            W.click(x, y, wait=0.2)
            W.clear_input()
            if not W.type_text(name, wait=0.15):
                return False
            lo, hi = (self.search_wait + [self.search_wait[-1]])[:2]
            time.sleep(random.uniform(float(lo), float(hi)))
            # 2) 点结果下拉里的「功能」行（微信 4.x 把联系人放在最后一组）
            hit = self._click_search_result(hwnd, name)
            if not hit:
                return False
            # 3) 打开后输入框通常已获得焦点，直接用即可
            return True
        except Exception as exc:
            self.last_error = str(exc)[:200]
            return False

    def _click_search_result(self, hwnd: int, name: str) -> bool:
        """在下拉结果里点中目标联系人。

        微信 4.x 的搜索下拉：上面是「搜索网络结果」若干条，最后一组「功能」里才是
        真正的联系人。条数随关键词变化，位置不固定，所以用截图找下拉里**最后一行
        文字**（就是「功能」组里的那个联系人），再点它。
        """
        row = self._dropdown_last_row(hwnd)
        if row is None:
            return False
        x, y = row
        W.click(x, y, wait=0.6)
        if self._chat_area_visible(hwnd):
            return True
        # 有时点在了分隔处，上下挪一点再试
        for dy in (-18, 18, -36, 36):
            W.click(x, y + dy, wait=0.5)
            if self._chat_area_visible(hwnd):
                return True
        return False

    def _dropdown_last_row(self, hwnd: int):
        """截图找搜索下拉里最后一行的中心坐标（屏幕坐标）。"""
        try:
            import numpy as _np

            img, (left, top, right, bottom) = W.capture(hwnd)
            arr = _np.asarray(img.convert("L")).astype(int)
            height = arr.shape[0]
            band = arr[int(height * 0.08):int(height * 0.92), 215:560]
            dark = band < 150
            rows = _np.where(dark.sum(axis=1) >= 6)[0]
            if not len(rows):
                return None
            groups, start, prev = [], int(rows[0]), int(rows[0])
            for y in rows[1:]:
                y = int(y)
                if y - prev > 6:
                    groups.append((start, prev))
                    start = y
                prev = y
            groups.append((start, prev))
            groups = [g for g in groups if 6 <= (g[1] - g[0]) <= 34]
            if not groups:
                return None
            y0, y1 = groups[-1]
            center = int(height * 0.08) + (y0 + y1) // 2
            return left + 260, top + center
        except Exception:
            return None

    def _dropdown_bottom(self, hwnd: int) -> int:
        """用截图找搜索下拉面板的下边界（白色面板与浅灰列表的分界）。"""
        try:
            from PIL import ImageGrab
            import numpy as _np

            left, top, right, bottom = W.get_rect(hwnd)
            img = ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True)
            arr = _np.asarray(img.convert("RGB")).astype(int)
            col = arr[:, 260]                       # 下拉面板所在的一列
            white = (col[:, 0] > 244) & (col[:, 1] > 244) & (col[:, 2] > 244)
            start = int((bottom - top) * 0.10)
            y = start
            last = None
            while y < len(white) - 1:
                if white[y]:
                    last = y
                    while y < len(white) - 1 and white[y]:
                        y += 1
                else:
                    y += 1
            if last is None:
                return None
            return top + int(last)
        except Exception:
            return None

    def _chat_area_visible(self, hwnd: int) -> bool:
        """会话是否已经打开：底部输入区出现工具条（表情/文件/截图/语音图标）。

        没打开会话时这块是纯白占位，打开后必然有输入框和工具条，因此用
        "底部区域存在深色像素"作为判据，比找控件/找标题稳。
        """
        try:
            import numpy as _np

            img, (left, top, right, bottom) = W.capture(hwnd)
            arr = _np.asarray(img.convert("L")).astype(int)
            height = arr.shape[0]
            zone = arr[height - 150:height - 40, 210:min(arr.shape[1], 760)]
            if zone.size == 0:
                return False
            dark = (zone < 120).mean()
            return bool(dark > 0.004)
        except Exception:
            return False

    def _focus_input_uia(self):
        panel = self.chat_input()
        if panel is not None:
            L.click(panel)
        else:
            try:
                self._click_point("chat_input")
            except Exception:
                pass

    def _focus_input(self):
        if self.backend() == "uia":
            self._focus_input_uia()
        else:
            try:
                self._click_point("chat_input", wait=0.12)
            except Exception:
                pass

    def get_contact(self, name) -> bool:
        return self._open_chat(name)

    # ------------------------------------------------------------ 输入与发送
    def _paste(self, text: str, wait: float = 0.2) -> bool:
        if auto is not None and self.backend() == "uia":
            try:
                import pyperclip

                pyperclip.copy(text)
                time.sleep(0.05)
                auto.SendKeys("{Ctrl}v")
                time.sleep(wait)
                return True
            except Exception:
                pass
        return W.type_text(text, wait=wait)

    def paste_text(self, text: str) -> None:
        ok = self._paste(text, wait=0.25)
        if not ok:
            raise RuntimeError("写剪贴板失败，无法粘贴文本")

    def press_enter(self) -> bool:
        if self.backend() == "uia":
            win = self._uia_window()
            btn = L.find(win, ctrl_type="Button", name=self.lc.send) if win else None
            if btn is not None:
                L.click(btn)
                return True
        W.enter()
        return True

    def send_msg(self, name, at_names: List[str] = None, text: str = None, search_user: bool = True) -> bool:
        try:
            if search_user and not self._open_chat(name):
                self.last_error = "未找到会话: %s" % name
                return False
            if at_names and self.backend() == "uia" and auto is not None:
                for at_name in at_names:
                    if at_name == "所有人":
                        auto.SendKeys("@{UP}{enter}")
                    elif at_name:
                        auto.SendKeys("@%s" % at_name)
                        time.sleep(0.15)
                        auto.SendKeys("{enter}")
            if text:
                self._focus_input()
                self.paste_text(text)
            self.press_enter()
            self.strategy = "send:ok"
            return True
        except Exception as exc:  # pragma: no cover
            self.last_error = str(exc)[:200]
            return False

    def send_file(self, name: str, path: str, search_user: bool = True) -> bool:
        try:
            if search_user and not self._open_chat(name):
                return False
            ok = W.set_clipboard_files([path])
            if not ok and _legacy_set_clipboard_files is not None:
                try:
                    ok = bool(_legacy_set_clipboard_files([path]))
                except Exception:
                    ok = False
            if ok:
                W.paste()
            else:
                self.paste_text(path)   # 退化为发送路径文本，至少不静默失败
            time.sleep(0.6)
            self.press_enter()
            return True
        except Exception as exc:  # pragma: no cover
            self.last_error = str(exc)[:200]
            return False

    def send_auto_reply(self, contact_name: str, reply_text: str) -> bool:
        """自动回复：名字是「会话#N」时表示当前第 N 个未读会话（截图策略）。"""
        if isinstance(contact_name, str) and contact_name.startswith("会话#"):
            try:
                idx = int(contact_name.split("#", 1)[1])
            except Exception:
                return False
            if not self._open_unread(idx):
                return False
            self.paste_text(reply_text)
            self.press_enter()
            time.sleep(0.4)
            self.strategy = "reply:badge"
            return True
        return self.send_msg(contact_name, [], reply_text, search_user=True)

    def set_auto_reply(self, contacts):
        self.auto_reply_contacts = list(contacts or [])

    def _auto_reply(self, element, text):
        if element is not None and auto is not None:
            L.click(element)
        self.paste_text(text)
        self.press_enter()

    # ------------------------------------------------------------ 通讯录 / 群聊
    def find_all_contacts(self):
        columns = ["昵称", "备注", "标签"]
        rows, seen = [], set()
        if self.backend() != "uia":
            self.last_error = "控件树为空（微信 Qt 自绘），无法枚举通讯录；开启讲述人后可读取"
            return pd.DataFrame(rows, columns=columns) if pd is not None else rows
        try:
            self._ensure_contacts_tab()
            win = self._uia_window()
            entry = L.find(win, ctrl_type="ListItem", name_contains=("通讯录管理", "Manage Contacts"))
            if entry is not None:
                L.click(entry)
                time.sleep(0.5)
            lst = L.richest_list(win, min_items=1)
            if lst is None:
                raise RuntimeError("未找到通讯录列表")
            L._safe(lambda: auto.SetCursorPos(*L.center_of(L.list_items(lst)[0])))
            for _ in range(60):
                before = len(seen)
                for item in L.list_items(lst):
                    nm = L.name_of(item)
                    if not nm or nm in seen:
                        continue
                    seen.add(nm)
                    parts = nm.rsplit(" ", 2)
                    if len(parts) == 3:
                        rows.append(dict(zip(columns, parts)))
                    else:
                        rows.append({"昵称": nm, "备注": "", "标签": ""})
                if len(seen) == before:
                    break
                L._safe(lambda: auto.WheelDown())
                time.sleep(0.35)
        except Exception as exc:
            self.last_error = str(exc)[:200]
        if pd is None:
            return rows
        return pd.DataFrame(rows, columns=columns)

    def find_all_groups(self) -> list:
        groups, seen = [], set()
        if self.backend() != "uia":
            self.last_error = "控件树为空（微信 Qt 自绘），无法枚举群聊；开启讲述人后可读取"
            return groups
        try:
            self._ensure_contacts_tab()
            win = self._uia_window()
            entry = L.find(win, ctrl_type="ListItem", name_contains=("群聊", "Group Chat"))
            if entry is None:
                raise RuntimeError("未找到“群聊”入口")
            L.click(entry)
            time.sleep(0.5)
            lst = L.richest_list(win, min_items=1)
            if lst is None:
                raise RuntimeError("未找到群聊列表")
            L._safe(lambda: auto.SetCursorPos(*L.center_of(L.list_items(lst)[0])))
            for _ in range(60):
                before = len(seen)
                for item in L.list_items(lst):
                    nm = L.name_of(item)
                    if not nm:
                        continue
                    name = re.sub(r"[（(]\d+[)）]\s*$", "", nm).strip()
                    if name and name not in seen:
                        seen.add(name)
                        groups.append(name)
                if len(seen) == before:
                    break
                L._safe(lambda: auto.WheelDown())
                time.sleep(0.35)
        except Exception as exc:
            self.last_error = str(exc)[:200]
        return groups

    # ------------------------------------------------------------ 消息轮询
    def _item_preview(self, item) -> str:
        texts = []
        for ctrl, depth in L.walk(item, max_depth=4, max_nodes=60):
            if ctrl is item or depth == 0:
                continue
            nm = L.name_of(ctrl)
            if nm and nm != L.name_of(item) and nm not in texts:
                texts.append(nm)
        return texts[-1] if texts else ""

    def _is_unread(self, item) -> bool:
        for ctrl, depth in L.walk(item, max_depth=4, max_nodes=60):
            if depth == 0:
                continue
            nm = L.name_of(ctrl)
            if nm and re.fullmatch(r"\d{1,3}", nm):
                return True
            cls = L.class_of(ctrl).lower()
            if any(h in cls for h in _UNREAD_HINTS):
                return True
            if "新消息" in nm:
                return True
        return False

    def find_new_messages(self):
        """结构扫描会话列表；控件树不可用时抛错，由上层切剪贴板策略。"""
        if self.backend() != "uia":
            raise RuntimeError("控件树为空（微信 Qt 自绘），已切换为剪贴板轮询策略")
        try:
            self._ensure_chat_tab()
            lst = self._chat_list()
            if lst is None:
                raise RuntimeError("未找到会话列表")
            rows, seen = [], set()
            for item in L.list_items(lst):
                nm = L.name_of(item)
                if not nm or nm in seen:
                    continue
                seen.add(nm)
                preview = self._item_preview(item)
                if not preview:
                    preview = "【新消息】" if self._is_unread(item) else nm
                rows.append((nm, preview))
            self.strategy = "poll:structure"
            return rows
        except Exception as exc:
            self.last_error = str(exc)[:200]
            raise

    def _last_line_via_clipboard(self) -> str:
        """打开当前会话，复制聊天记录，取最后一条正文。纯键鼠 + 剪贴板。"""
        hwnd = self._ensure_hwnd()
        left, top, right, bottom = W.get_rect(hwnd)
        mx, my = W.point(hwnd, "message_area")
        W.click(mx, my, wait=0.2)
        W.set_clipboard_text("")
        W.select_all()
        time.sleep(0.2)
        W.copy()
        time.sleep(0.5)
        raw = W.get_clipboard_text() or ""
        # 不要按 Esc：微信在会话界面按 Esc 会把整个窗口隐藏到托盘
        lines = [x.strip() for x in raw.splitlines() if x.strip()]
        if not lines:
            return ""
        last = _TIME_RE.sub("", lines[-1])
        m = _SENDER_RE.match(last)
        if m:
            last = m.group("body")
        return last.strip()

    def poll_new_messages(self, rule_contacts=None):
        """自动回复轮询入口。

        · 控件树可用 → 结构扫描会话列表（能拿到会话名，可做关键词规则）
        · 微信 4.x 控件树为空 → 用截图找未读红点，逐个打开会话回复固定内容。
          这条路读不到消息正文，所以规则退化为「有人发消息就回复这条固定内容」。
        """
        if self.backend() == "uia":
            try:
                rows = self.find_new_messages()
                if rows:
                    return rows
            except Exception:
                self.refresh_backend()

        hwnd = self._ensure_hwnd()
        rows = W.unread_rows(hwnd)
        if not rows:
            self.strategy = "poll:badge"
            return []
        self.strategy = "poll:badge"
        return [("会话#%d" % (i + 1), "【新消息】") for i in range(len(rows))]

    def unread_rows(self) -> list:
        try:
            return W.unread_rows(self._ensure_hwnd())
        except Exception:
            return []

    def _open_unread(self, idx: int) -> bool:
        """打开当前第 idx 个未读会话（1 起）。"""
        hwnd = self._ensure_hwnd()
        rows = W.unread_rows(hwnd)
        if idx - 1 >= len(rows):
            return False
        x, y = rows[idx - 1]["click"]
        W.click(x, y, wait=0.6)
        return True

    def check_new_msg(self):
        for name, _last in self.find_new_messages():
            if name in self.auto_reply_contacts:
                self.send_auto_reply(name, self.auto_reply_msg)

    # ------------------------------------------------------------ 聊天记录
    def _parse_clipboard(self, raw: str) -> list:
        rows = []
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            stamp, rest = "", line
            m = _TIME_RE.match(line)
            if m:
                stamp = ((m.group("date") + " ") if m.group("date") else "") + m.group("clock")
                rest = line[m.end():]
            s = _SENDER_RE.match(rest) if rest else None
            if s:
                rows.append((stamp, s.group("sender").strip(), s.group("body").strip()))
            elif rows:
                rows[-1] = (rows[-1][0], rows[-1][1], (rows[-1][2] + "\n" + line).strip())
            else:
                rows.append(("", "", line))
        return rows

    def _copy_chat_text(self) -> str:
        hwnd = self._ensure_hwnd()
        left, top, right, bottom = W.get_rect(hwnd)
        mx, my = W.point(hwnd, "message_area")
        W.click(mx, my, wait=0.2)
        W.set_clipboard_text("")
        W.select_all()
        time.sleep(0.2)
        W.copy()
        time.sleep(0.6)
        raw = W.get_clipboard_text() or ""
        return raw

    def get_dialogs(self, name: str, n_msg: int, search_user: bool = True) -> List:
        if search_user and not self._open_chat(name):
            return []
        raw = self._copy_chat_text()
        parsed = self._parse_clipboard(raw)
        dialogs = [
            ("时间信息" if stamp and not sender and not body else "用户发送", sender, body)
            for stamp, sender, body in parsed
        ]
        return dialogs[-int(n_msg):] if n_msg else dialogs

    def get_dialogs_by_time_blocks(self, name: str, n_time_blocks: int, search_user: bool = True) -> List[List]:
        rows = self.get_dialogs(name, 400, search_user)
        groups, current = [], None
        for kind, sender, body in rows:
            if kind == "时间信息":
                if current:
                    groups.append(current)
                current = [(kind, sender, body)]
            elif current is not None:
                current.append((kind, sender, body))
        if current:
            groups.append(current)
        return groups[-int(n_time_blocks):] if n_time_blocks else groups

    def save_dialog_pictures(self, name: str, num: int, save_dir: str) -> list:
        """图片另存：需要控件树（按图片控件右键复制）。"""
        saved = []
        if self.backend() != "uia":
            self.last_error = "控件树为空，无法批量导出图片；请开启讲述人后重试"
            return saved
        os.makedirs(save_dir, exist_ok=True)
        if not self._open_chat(name):
            return saved
        win = self._uia_window()
        images = L.find_all(win, ctrl_type="Image", limit=max(1, int(num)) * 3)
        for idx, img in enumerate(images[: int(num)], start=1):
            try:
                pt = L.center_of(img)
                if not pt:
                    continue
                auto.SetCursorPos(*pt)
                auto.RightClick(pt[0], pt[1])
                time.sleep(0.3)
                menu = L.find(win, ctrl_type="MenuItem", name=self.lc.copy)
                if menu is None:
                    L._safe(lambda: auto.SendKeys("{Esc}"))
                    continue
                L.click(menu)
                time.sleep(0.35)
                from PIL import ImageGrab

                files = ImageGrab.grabclipboard()
                if files:
                    src = files[0]
                    dst = os.path.join(save_dir, "%d%s" % (idx, os.path.splitext(src)[1] or ".png"))
                    with open(src, "rb") as fh, open(dst, "wb") as out:
                        out.write(fh.read())
                    saved.append(dst)
            except Exception as exc:  # pragma: no cover
                self.last_error = str(exc)[:200]
                continue
        return saved

    # ------------------------------------------------------------ 自检
    def diagnose(self) -> dict:
        info = {
            "engine": "generic",
            "backend": "",
            "widget_version": detect_wechat_version(self.path),
            "strategy": self.strategy,
            "window": False,
            "uia_tree": False,
            "search_box": False,
            "chat_input": False,
            "chat_tab": False,
            "chat_list": False,
            "send_button": False,
            "can_send": False,
            "can_send_file": False,
            "can_open_chat": False,
            "can_read_text": False,
            "can_list_contacts": False,
            "unread": 0,
            "notes": [],
            "points": dict(self.points),
            "error": "",
        }
        try:
            info["uia_tree"] = self.uia_ok()
            info["backend"] = self.backend()
            if info["backend"] == "win32":
                win = self._hwnd_window(0.8)
                if win is None:
                    info["error"] = "没有找到微信窗口：请先启动并登录微信，窗口不要最小化"
                    return info
                left, top, right, bottom = win["rect"]
                rows = W.unread_rows(win["hwnd"])
                info.update({
                    "window": True,
                    "hwnd": win["hwnd"],
                    "size": [right - left, bottom - top],
                    "search_box": True,
                    "chat_input": True,
                    "chat_list": True,
                    "send_button": True,
                    "can_send": True,
                    "can_send_file": True,
                    "can_open_chat": True,
                    "can_read_text": False,
                    "can_list_contacts": False,
                    "unread": len(rows),
                })
                info["notes"].append(
                    "微信 4.x 主界面是 Qt 自绘，不暴露无障碍控件树；当前用窗口截图 + 键鼠注入，"
                    "能读未读红点、能发消息/文件，读不到消息正文。")
                if rows:
                    info["notes"].append("检测到 %d 个未读会话，自动回复会逐个回复固定内容。" % len(rows))
                return info
            win = self._uia_window()
            info["window"] = win is not None
            if win is None:
                return info
            info["search_box"] = self.search_box() is not None
            info["chat_input"] = self.chat_input() is not None
            info["send_button"] = L.find(win, ctrl_type="Button", name=self.lc.send) is not None
            info["chat_tab"] = self._ensure_chat_tab()
            lst = self._chat_list()
            info["chat_list"] = lst is not None
            info["can_send"] = info["send_button"] or info["chat_input"]
            info["can_send_file"] = True
            info["can_open_chat"] = info["search_box"] and lst is not None
            info["can_read_text"] = lst is not None
            info["can_list_contacts"] = lst is not None
            if lst is not None:
                info["unread"] = sum(1 for it in L.list_items(lst) if self._is_unread(it))
            info["strategy"] = self.strategy
        except Exception as exc:  # pragma: no cover
            info["error"] = str(exc)[:200]
        return info


def _find_client() -> str:
    for cand in (
        r"C:\Program Files\Tencent\Weixin\Weixin.exe",
        r"C:\Program Files (x86)\Tencent\Weixin\Weixin.exe",
        r"C:\Program Files\Tencent\WeChat\WeChat.exe",
        r"C:\Program Files (x86)\Tencent\WeChat\WeChat.exe",
    ):
        if os.path.isfile(cand):
            return cand
    return ""


def _main(argv=None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="微信通用适配引擎自检")
    parser.add_argument("--send", nargs=2, metavar=("NAME", "TEXT"), help="向指定会话发送一条消息")
    parser.add_argument("--read", metavar="NAME", help="读取指定会话最近几条消息")
    args = parser.parse_args(argv)

    path = _find_client()
    print("客户端路径:", path or "未找到")
    print("文件版本  :", detect_wechat_version(path) or "未读取到")
    wc = WeChat(path=path, locale="zh-CN")
    info = wc.diagnose()
    for key in ("backend", "uia_tree", "window", "search_box", "chat_input", "chat_list",
                "send_button", "strategy", "size", "error"):
        if key in info:
            print("%-12s %s" % (key, info[key]))

    if args.read:
        rows = wc.get_dialogs(args.read, 5)
        for kind, sender, body in rows:
            print("[%s] %s: %s" % (kind, sender, body[:60]))
    elif args.send:
        name, text = args.send
        ok = wc.send_msg(name, [], text)
        print("发送结果:", ok, wc.last_error)
    else:
        try:
            rows = wc.find_new_messages()
            print("会话列表 %d 项：" % len(rows))
            for nm, last in rows[:15]:
                print("  -", nm, "|", last[:30])
        except Exception as exc:
            print("会话列表读取失败（自动回复将走剪贴板策略）:", exc)
    return 0


if __name__ == "__main__":
    sys.exit(_main())
