# -*- coding: utf-8 -*-
"""结构性控件定位器 —— 不依赖 Depth、不依赖版本号。

为什么需要它
------------
微信桌面端（4.1.x / 4.2.x / 4.3.x）每次小版本更新，最常变化的是控件的
层级深度（Depth）。旧版适配文件里满屏的 ``auto.ButtonControl(Depth=21)``
一旦版本一变就全部失效，只能一个个手工改。

本模块把定位方式换成"结构特征"，同一份逻辑可以跨版本复用：

1. 控件类型（EditControl / ButtonControl / ListControl / ListItemControl…）
2. ClassName 特征（``mmui::XTabBarItem`` / ``mmui::XTableCell`` / ``Qt…``）
3. 本地化 Name（搜索 / 发送 / 聊天 / 通讯录 …，由 WeChatLocale 提供）
4. 结构关系（子项最多的那个列表、窗口内最靠下的输入框、最靠左的竖向导航）

匹配不到时由调用方逐级降级到"相对坐标点击"与"键盘快捷键"，
因此不会因为某个版本改了控件类名就整体不可用。

自检（用于适配新版本时取证）::

    cd wechat
    python uia_locate.py            # 打印微信窗口结构 + 关键锚点解析结果
    python uia_locate.py --dump out.txt   # 把整棵树写到文件里
"""
from __future__ import annotations

import argparse
import re
import sys
import threading
import time
from collections import deque

try:  # uiautomation 只存在于 Windows
    import uiautomation as auto
except Exception:  # pragma: no cover - 非 Windows 环境
    auto = None


# ------------------------------------------------------------------ 线程安全
# uiautomation / COM 必须"一个线程一份初始化"。在 FastAPI 的线程池线程、
# 或自动回复工作线程里直接调用，会因为没有 CoInitialize 而触发
# 0xC0000005 访问冲突（表现为 python.exe 应用程序错误、进程直接消失）。
_thread_local = threading.local()
_init_lock = threading.Lock()


def ensure_thread_uia() -> bool:
    """确保当前线程已经初始化过 UIA/COM；重复调用无副作用。"""
    if auto is None:
        return False
    if getattr(_thread_local, "ready", False):
        return True
    with _init_lock:
        if getattr(_thread_local, "ready", False):
            return True
        holder = None
        try:
            holder = auto.UIAutomationInitializerInThread(debug=False)
            holder.__enter__()          # 只进不出：生命周期跟随线程
            _thread_local.holder = holder
        except Exception:
            holder = None
        try:
            auto.SetGlobalSearchTimeout(1.0)
        except Exception:
            pass
        _thread_local.ready = True
        return True


# ------------------------------------------------------------------ 基础工具
WINDOW_CLASS_HINTS = ("mmui", "Qt", "WeChat", "Weixin")
WINDOW_TITLE_HINTS = ("微信", "Weixin", "WeChat")
AUX_WINDOW_HINTS = ("TrayIcon", "MessageWindow", "ToolTip", "Shadow", "IME")

# 老版本（3.x / 部分 4.x 皮肤）会暴露真正的控件树，类名以这些开头。
# 微信 4.x 主界面是 Qt 自绘，窗口类名形如 Qt51514QWindowIcon —— 这种窗口
# 不要交给 UIA 去枚举，枚举本身就有崩溃风险，而且必然枚举不到东西。
LEGACY_UIA_CLASS_HINTS = ("mmui", "WeChatMainWndForPC", "WeChatLoginWndForPC")


def _safe(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


def legacy_uia_likely() -> bool:
    """微信窗口是否可能暴露真正的控件树（决定要不要用 UIA）。

    只用 Win32 查窗口类名，完全不碰 COM，因此不会有崩溃风险。
    返回 False 时调用方应直接用 win32_ui 的键盘/鼠标后端。
    """
    try:
        import win32_ui as W

        win = W.main_window()
        if not win:
            return False
        cls = (win.get("cls") or "")
        return any(cls.startswith(h) for h in LEGACY_UIA_CLASS_HINTS)
    except Exception:
        return True  # 判断不了时保守放行，交给 get_wechat_window 处理


def name_of(ctrl) -> str:
    return (_safe(lambda: ctrl.Name, "") or "").strip()


def class_of(ctrl) -> str:
    return (_safe(lambda: ctrl.ClassName, "") or "").strip()


def type_of(ctrl) -> str:
    return (_safe(lambda: ctrl.ControlTypeName, "") or "").strip()


def children_of(ctrl) -> list:
    return _safe(lambda: ctrl.GetChildren(), None) or []


def count_descendants(ctrl, max_nodes: int = 400) -> int:
    n = 0
    for _ in walk(ctrl, max_depth=6, max_nodes=max_nodes):
        n += 1
    return n


# ------------------------------------------------------------------ 窗口
def iter_windows():
    """枚举桌面顶层窗口。"""
    root = auto.GetRootControl() if auto else None
    return children_of(root) if root else []


def is_aux_window(ctrl) -> bool:
    cls = class_of(ctrl)
    title = name_of(ctrl)
    if any(h in cls for h in AUX_WINDOW_HINTS):
        return True
    if title.startswith(("Weixin", "WeChat")) and not title.strip() in WINDOW_TITLE_HINTS:
        # 托盘提示窗、扫码登录窗等
        return True
    return False


def get_wechat_window(timeout: float = 3.0):
    """按 ClassName/标题特征取微信主窗口，与版本、Depth 无关。"""
    if auto is None:
        return None
    # 微信 4.x 的 Qt 自绘窗口枚举不出控件，还可能触发 native 崩溃：
    # 直接判定"没有可用的控件树"，让调用方走 Win32 后端。
    if not legacy_uia_likely():
        return None
    ensure_thread_uia()
    deadline = time.time() + max(0.0, timeout)
    while True:
        best = None
        best_area = 0
        for w in iter_windows():
            cls = class_of(w)
            if not any(cls.startswith(h) for h in WINDOW_CLASS_HINTS):
                continue
            if is_aux_window(w):
                continue
            title = name_of(w)
            if title and not any(h in title for h in WINDOW_TITLE_HINTS):
                continue
            rect = _safe(lambda: w.BoundingRectangle, None)
            area = 0
            if rect is not None:
                area = max(0, rect.right - rect.left) * max(0, rect.bottom - rect.top)
            if area >= best_area:
                best, best_area = w, area
        if best is not None:
            return best
        if time.time() >= deadline:
            return None
        time.sleep(0.2)


# ------------------------------------------------------------------ 遍历与匹配
def walk(root, max_depth: int = 40, max_nodes: int = 8000):
    """广度优先遍历。返回 (控件, 深度) 生成器。"""
    if root is None:
        return
    q = deque([(root, 0)])
    seen = 0
    while q and seen < max_nodes:
        ctrl, depth = q.popleft()
        seen += 1
        yield ctrl, depth
        if depth >= max_depth:
            continue
        for ch in children_of(ctrl):
            q.append((ch, depth + 1))


_MISSING = object()


def _as_set(value):
    if value is None:
        return None
    if isinstance(value, (list, tuple, set)):
        return {str(v) for v in value}
    return {str(value)}


def matches(
    ctrl,
    ctrl_type=None,
    name=None,
    name_re=None,
    name_contains=None,
    name_in=None,
    cls=None,
    cls_prefix=None,
    cls_contains=None,
    automation_id=None,
    min_children: int = 0,
    enabled=None,
    allow_empty_name: bool = True,
) -> bool:
    """按结构特征判断一个控件是否符合规格。所有参数均为可选，AND 关系。"""
    if ctrl is None:
        return False

    if ctrl_type:
        t = type_of(ctrl)
        want = _as_set(ctrl_type) or set()
        if not any(t.startswith(w) for w in want):
            return False

    if cls is not None:
        if class_of(ctrl) not in {str(c) for c in _as_set(cls) or []}:
            return False

    if cls_prefix is not None:
        c = class_of(ctrl)
        if not any(c.startswith(p) for p in (_as_set(cls_prefix) or [])):
            return False

    if cls_contains is not None:
        c = class_of(ctrl)
        if not any(p.lower() in c.lower() for p in (_as_set(cls_contains) or [])):
            return False

    if automation_id is not None:
        aid = _safe(lambda: ctrl.AutomationId, "") or ""
        if aid not in (_as_set(automation_id) or set()):
            return False

    nm = name_of(ctrl)
    if name is not None and nm != name:
        return False
    if name_in is not None and nm not in (_as_set(name_in) or set()):
        return False
    if name_contains is not None:
        needles = _as_set(name_contains) or set()
        if not any(str(n).lower() in nm.lower() for n in needles):
            return False
    if name_re is not None:
        if not re.search(name_re, nm):
            return False
    if not allow_empty_name and not nm:
        return False

    if min_children and len(children_of(ctrl)) < int(min_children):
        return False

    if enabled is not None:
        if bool(_safe(lambda: ctrl.IsEnabled, True)) != bool(enabled):
            return False

    return True


def find_all(root, limit: int = 50, max_depth: int = 40, max_nodes: int = 8000, **spec) -> list:
    """在 root 子树里找出所有符合规格的控件（广度优先顺序）。"""
    out = []
    for ctrl, _depth in walk(root, max_depth=max_depth, max_nodes=max_nodes):
        if matches(ctrl, **spec):
            out.append(ctrl)
            if len(out) >= limit:
                break
    return out


def find(root, max_depth: int = 40, max_nodes: int = 8000, **spec):
    """返回第一个匹配的控件，没有则 None。"""
    got = find_all(root, limit=1, max_depth=max_depth, max_nodes=max_nodes, **spec)
    return got[0] if got else None


def find_first_match(root, specs, max_depth: int = 40, max_nodes: int = 8000, **common):
    """按规格列表依次尝试，返回 (控件, 命中的规格序号)。"""
    for idx, spec in enumerate(specs):
        merged = dict(common)
        merged.update(spec or {})
        ctrl = find(root, max_depth=max_depth, max_nodes=max_nodes, **merged)
        if ctrl is not None:
            return ctrl, idx
    return None, -1


def richest_list(root, max_depth: int = 40, max_nodes: int = 8000, min_items: int = 2, ctrl_type="List"):
    """返回子项最多的列表控件 —— 微信里"会话列表/通讯录列表"都能这样找到。"""
    best = None
    best_n = -1
    for ctrl, _depth in walk(root, max_depth=max_depth, max_nodes=max_nodes):
        if ctrl_type and not type_of(ctrl).startswith(ctrl_type):
            continue
        n = len(children_of(ctrl))
        if n > best_n and n >= min_items:
            best, best_n = ctrl, n
    return best


def list_items(list_ctrl) -> list:
    """取列表控件的直接子项（微信会话项是 ListItemControl，个别版本是 PaneControl）。"""
    if list_ctrl is None:
        return []
    kids = children_of(list_ctrl)
    items = [k for k in kids if type_of(k).startswith(("ListItem", "TreeItem"))]
    return items or kids


def rect_of(ctrl):
    r = _safe(lambda: ctrl.BoundingRectangle, None)
    if r is None:
        return None
    return (int(r.left), int(r.top), int(r.right), int(r.bottom))


def center_of(ctrl):
    r = rect_of(ctrl)
    if not r:
        return None
    return ((r[0] + r[2]) // 2, (r[1] + r[3]) // 2)


def click(ctrl, wait: float = 0.12) -> bool:
    """点控件中心（比 Control.Click() 更能兼容自绘控件）。"""
    if ctrl is None:
        return False
    pt = center_of(ctrl)
    if not pt:
        return bool(_safe(lambda: ctrl.Click(), False))
    auto.SetCursorPos(*pt)
    time.sleep(0.05)
    auto.Click(pt[0], pt[1])
    time.sleep(wait)
    return True


def double_click(ctrl) -> bool:
    if ctrl is None:
        return False
    pt = center_of(ctrl)
    if not pt:
        return bool(_safe(lambda: ctrl.DoubleClick(), False))
    auto.SetCursorPos(*pt)
    _safe(lambda: ctrl.DoubleClick())
    time.sleep(0.2)
    return True


# ------------------------------------------------------------------ 取证
def dump_tree(root=None, path: str | None = None, max_depth: int = 14, max_nodes: int = 4000) -> str:
    """把控件树导出成文本，用于适配新版本时对照结构。"""
    root = root if root is not None else get_wechat_window()
    lines = []
    if root is None:
        lines.append("未找到微信窗口（请先登录并保持窗口不最小化）")
    else:
        lines.append("窗口: %s  ClassName=%s" % (name_of(root), class_of(root)))
        for ctrl, depth in walk(root, max_depth=max_depth, max_nodes=max_nodes):
            lines.append(
                "%s[%s] ClassName=%r Name=%r children=%d rect=%s"
                % ("  " * depth, type_of(ctrl), class_of(ctrl), name_of(ctrl)[:40],
                   len(children_of(ctrl)), rect_of(ctrl))
            )
    text = "\n".join(lines)
    if path:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
    return text


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="微信控件结构取证 / 适配自检")
    parser.add_argument("--dump", default="", help="把控件树写入该文件")
    parser.add_argument("--depth", type=int, default=14, help="遍历深度上限")
    args = parser.parse_args(argv)

    if auto is None:
        print("当前环境没有 uiautomation，请在 Windows + 已登录微信的机器上运行。")
        return 2

    win = get_wechat_window(timeout=3.0)
    print("主窗口:", name_of(win) if win else "未找到")
    if win is not None:
        print("ClassName:", class_of(win), " rect:", rect_of(win))
        print("结构：")
        print(dump_tree(win, args.dump or None, max_depth=args.depth))
        if args.dump:
            print("已写入", args.dump)
    return 0


if __name__ == "__main__":
    sys.exit(main())
