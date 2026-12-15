"""微信 PC 自动化（基于 auto-wechat 的 UI Automation 封装）。

提供：群发 / 单发、定时发送、关键词+LLM 自动回复、联系人/群聊导出。
依赖 Windows 微信桌面端（需已登录），并需要开启「讲述人」才能读取控件树。
"""
from __future__ import annotations

import importlib
import json
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

from ..config import DATA_DIR, PROJECT_DIR

ROOT = PROJECT_DIR / 'wechat'
CONFIG_FILE = DATA_DIR / 'wechat_auto.json'
MEMORY_FILE = DATA_DIR / 'wechat_llm_memory.json'

WEIXIN_CANDIDATES = [
    r'C:\Program Files\Tencent\Weixin\Weixin.exe',
    r'C:\Program Files (x86)\Tencent\Weixin\Weixin.exe',
    r'C:\Program Files\Tencent\WeChat\WeChat.exe',
    r'C:\Program Files (x86)\Tencent\WeChat\WeChat.exe',
]

_lock = threading.RLock()
_engine = None
_engine_label = None
_state = {
    'status': '未启动', 'last_error': '', 'auto_reply': False,
    'schedule': False, 'wechat_running': False, 'version': '',
}
_config: dict = {}
_auto_thread = None
_clock_thread = None
_last_seen: dict = {}
_last_reply: dict = {}
_logs: list = []
_adapt_cache: tuple | None = None


# --------------------------------------------------------------------------- 基础
def _log(text: str):
    with _lock:
        _logs.append({'time': datetime.now().strftime('%H:%M:%S'), 'text': str(text)[:300]})
        if len(_logs) > 200:
            del _logs[:-200]


def weixin_path() -> str:
    for p in WEIXIN_CANDIDATES:
        if Path(p).is_file():
            return p
    return ''


def _load_config() -> dict:
    global _config
    try:
        _config = json.loads(CONFIG_FILE.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        _config = {}
    _config.setdefault('version', '')
    _config.setdefault('locale', 'zh-CN')
    _config.setdefault('users', [])
    _config.setdefault('contents', [])
    _config.setdefault('clocks', [])
    _config.setdefault('rules', [])
    _config.setdefault('llm', {})
    _config.setdefault('poll_interval', 3.0)
    _config.setdefault('cooldown', 60.0)
    _config.setdefault('search_wait', [0.5, 1.0])
    # 版本标签归一化：旧配置里可能写着已下线的版本号或乱码，统一回落到默认引擎
    try:
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        import versions
        labels = versions.get_version_labels()
        if _config.get('version') not in labels:
            _config['version'] = labels[0]
        # 一次性迁移：历史配置里锁死了某个具体版本号的，切到「自动适配（全版本）」
        elif not _config.get('auto_engine_defaulted'):
            _config['version'] = labels[0]
            _config['auto_engine_defaulted'] = True
            try:
                CONFIG_FILE.write_text(json.dumps(_config, ensure_ascii=False, indent=2), encoding='utf-8')
            except OSError:
                pass
    except Exception:
        pass
    return _config


def _save_config():
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(_config, ensure_ascii=False, indent=2), encoding='utf-8')


class EngineProxy:
    """把引擎调用转发到独立的工作进程（wechat/worker.py）。

    关键动机：uiautomation / COM 在没初始化的线程里调用会触发 0xC0000005
    访问冲突，直接弹「python.exe - 应用程序错误」把进程干掉——Web 服务也
    一起没了。把自动化放进子进程后，子进程崩了只要重启它，服务和页面都不受影响。
    """

    def __init__(self, python: str, workdir: Path, env_extra: dict | None = None):
        self.python = python
        self.workdir = workdir
        self.env_extra = env_extra or {}
        self.proc = None
        self.lock = threading.RLock()
        self.last_error = ""
        self.crashes = 0

    # ---------------------------------------------------------------- 进程管理
    def _spawn(self):
        import os
        import subprocess

        env = os.environ.copy()
        env.setdefault("PYTHONUTF8", "1")
        env.setdefault("PYTHONIOENCODING", "utf-8")
        env.update({k: str(v) for k, v in self.env_extra.items() if v})
        creation = 0
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            creation = subprocess.CREATE_NO_WINDOW
        self.proc = subprocess.Popen(
            [self.python, "-u", "worker.py"],
            cwd=str(self.workdir),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace",
            env=env, creationflags=creation,
        )
        return self.proc

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self) -> None:
        with self.lock:
            if not self.alive():
                self._spawn()

    def stop(self) -> None:
        with self.lock:
            proc, self.proc = self.proc, None
            if proc and proc.poll() is None:
                try:
                    proc.kill()
                except Exception:
                    pass

    def _restart(self) -> None:
        self.crashes += 1
        proc, self.proc = self.proc, None
        if proc and proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                pass
        self._spawn()

    # ---------------------------------------------------------------- 调用
    def call(self, method: str, *args, timeout: float = 30.0, **kwargs):
        import json as _json

        with self.lock:
            for attempt in (1, 2):
                if not self.alive():
                    self._spawn()
                assert self.proc is not None
                payload = _json.dumps({"id": 1, "cmd": "call", "method": method,
                                       "args": list(args), "kwargs": kwargs},
                                      ensure_ascii=False)
                try:
                    self.proc.stdin.write(payload + "\n")
                    self.proc.stdin.flush()
                    line = self._read_line(timeout)
                except Exception as exc:
                    self.last_error = "工作进程通信失败: %s" % exc
                    self._restart()
                    if attempt == 2:
                        raise RuntimeError(self.last_error) from exc
                    continue
                if line is None:
                    self.last_error = "工作进程无响应（可能已崩溃）"
                    self._restart()
                    if attempt == 2:
                        raise RuntimeError(self.last_error)
                    continue
                try:
                    out = _json.loads(line)
                except Exception as exc:
                    self.last_error = "响应解析失败: %s" % exc
                    self._restart()
                    if attempt == 2:
                        raise RuntimeError(self.last_error) from exc
                    continue
                if out.get("ok"):
                    self.last_error = ""
                    return out.get("result")
                self.last_error = out.get("error") or "未知错误"
                raise RuntimeError(self.last_error)
        raise RuntimeError(self.last_error or "工作进程不可用")

    def _read_line(self, timeout: float):
        """带超时地读一行（Windows 的管道没有 select，用线程兜底）。"""
        box = {}

        def reader():
            try:
                box["line"] = self.proc.stdout.readline()
            except Exception:
                box["line"] = None

        t = threading.Thread(target=reader, daemon=True)
        t.start()
        t.join(timeout)
        if t.is_alive():
            return None
        return box.get("line") or None

    # ---------------------------------------------------------------- 便捷方法
    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)

        def _fn(*args, **kwargs):
            return self.call(name, *args, **kwargs)

        return _fn


_WORKER: EngineProxy | None = None


def get_worker() -> EngineProxy:
    """取（必要时启动）微信自动化工作进程。"""
    global _WORKER, _engine_label
    with _lock:
        if _WORKER is None:
            cfg = _load_config()
            label = cfg.get('version') or ''
            if str(ROOT) not in sys.path:
                sys.path.insert(0, str(ROOT))
            try:
                import versions
                labels = versions.get_version_labels()
            except Exception:
                labels = []
            if not label or label not in labels:
                label = labels[0] if labels else '自动适配（全版本）'
            _WORKER = EngineProxy(
                python=sys.executable or 'python',
                workdir=ROOT,
                env_extra={'WECHAT_EXE': weixin_path()},
            )
            _WORKER.start()
            _engine_label = label
            _state.update(version=label)   # 不要动 status：运行中状态不能被这里覆盖
        return _WORKER


def get_engine(label: str = '', locale: str = ''):
    """兼容旧调用：返回工作进程代理，接口与引擎一致。"""
    return get_worker()


def _wechat_running() -> bool:
    # 优先用 ctypes 枚举进程（tasklist 在部分环境下看不到全部进程）
    try:
        import ctypes
        from ctypes import wintypes
        TH32CS_SNAPPROCESS = 0x00000002

        class PROCESSENTRY32(ctypes.Structure):
            _fields_ = [('dwSize', wintypes.DWORD), ('cntUsage', wintypes.DWORD),
                        ('th32ProcessID', wintypes.DWORD), ('th32DefaultHeapID', ctypes.POINTER(ctypes.c_ulong)),
                        ('th32ModuleID', wintypes.DWORD), ('cntThreads', wintypes.DWORD),
                        ('th32ParentProcessID', wintypes.DWORD), ('pcPriClassBase', ctypes.c_long),
                        ('dwFlags', wintypes.DWORD), ('szExeFile', ctypes.c_char * 260)]

        k32 = ctypes.windll.kernel32
        snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if snap in (0, -1):
            raise OSError('snapshot failed')
        e = PROCESSENTRY32()
        e.dwSize = ctypes.sizeof(PROCESSENTRY32)
        ok = k32.Process32First(snap, ctypes.byref(e))
        found = False
        while ok:
            try:
                if b'Weixin.exe' in e.szExeFile or b'WeChat.exe' in e.szExeFile:
                    found = True
                    break
            except Exception:
                pass
            ok = k32.Process32Next(snap, ctypes.byref(e))
        k32.CloseHandle(snap)
        if found:
            return True
    except Exception:
        pass
    try:
        import subprocess
        out = subprocess.run(['tasklist', '/NH'], capture_output=True, text=True, timeout=10).stdout
        return 'Weixin.exe' in out or 'WeChat.exe' in out
    except Exception:
        return False


_probe_cache = {'at': 0.0, 'data': None}


def _probe(force: bool = False, ttl: float = 8.0) -> dict:
    """探测微信窗口的控件树是否可读。

    注意：UIA 枚举是跨进程 COM 调用，单次可能上百毫秒到数秒，页面每 8 秒轮询
    一次状态，因此这里做短 TTL 缓存，避免把接口拖慢。
    """
    now = time.time()
    if not force and _probe_cache['data'] is not None and (now - _probe_cache['at']) < ttl:
        return _probe_cache['data']
    data = _probe_once()
    _probe_cache.update(at=now, data=data)
    return data


def _probe_once() -> dict:
    try:
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))

        # 第一步：只用 Win32 判断窗口在不在、是不是 Qt 自绘界面。
        # 这一步完全不碰 COM/UIA，绝不会把进程弄崩。
        win_cls, win_hwnd, win_size = '', 0, [0, 0]
        try:
            import win32_ui as _wu

            mw = _wu.main_window()
            if mw:
                win_cls = mw.get('cls') or ''
                win_hwnd = mw.get('hwnd') or 0
                l, t, r, b = mw['rect']
                win_size = [r - l, b - t]
        except Exception:
            pass

        legacy = any(win_cls.startswith(h) for h in
                     ('mmui', 'WeChatMainWndForPC', 'WeChatLoginWndForPC'))
        if win_cls and not legacy:
            # 微信 4.x 的 Qt 自绘界面：明确告知走 Win32 后端，连 UIA 都不加载
            return {
                'found': True, 'accessible': False, 'class': win_cls,
                'hwnd': win_hwnd, 'size': win_size, 'backend': 'win32', 'children': 0,
                'message': '微信 4.x 的界面是 Qt 自绘，不提供无障碍控件树（这是微信本身的限制）：'
                           '自动回复已自动切换为「窗口截图找未读红点 + 键鼠注入」模式，'
                           '可以发送消息/文件、可以检测未读并回复固定内容，但读不到消息正文。'
            }

        import uiautomation as auto
        import uia_locate as locator

        locator.ensure_thread_uia()
        auto.SetGlobalSearchTimeout(1.0)
        win = None
        try:
            win = locator.get_wechat_window(timeout=0.6)
        except Exception:
            win = None
        if win is None:
            return {'found': False, 'accessible': False, 'class': '', 'children': 0,
                    'message': '未找到微信窗口，请先登录并打开微信（窗口不要最小化）'}

        kids = win.GetChildren()

        def scan(ctrl, depth=0, budget=None):
            """找微信自己的控件（ClassName 以 mmui 开头，或 XTabBarItem/XTableCell）。

            只看"子控件数量"是不够的：微信 4.x 会挂一个内嵌 Chrome 窗口（搜一搜），
            那也有子控件，但不是微信主界面。必须见到 mmui 系列类名才算结构可用。
            """
            if budget is None:
                budget = [1200]
            if budget[0] <= 0 or depth > 6:
                return False, 0
            try:
                ch = ctrl.GetChildren()
            except Exception:
                return False, 0
            budget[0] -= len(ch)
            total = len(ch)
            hit = False
            for c in ch:
                try:
                    cls = c.ClassName or ''
                except Exception:
                    cls = ''
                if cls.startswith('mmui') or 'XTabBarItem' in cls or 'XTableCell' in cls:
                    hit = True
                sub_hit, sub_n = scan(c, depth + 1, budget)
                hit = hit or sub_hit
                total += sub_n
            return hit, total

        hit, deep = scan(win)
        ok = bool(hit)
        return {'found': True, 'accessible': ok, 'class': win.ClassName, 'children': deep,
                'message': '控件树可读，结构定位可用' if ok
                else '微信 4.x 的界面是 Qt 自绘，不提供无障碍控件树（这是微信本身的限制）：'
                     '自动回复已自动切换为「窗口截图找未读红点 + 键鼠注入」模式，'
                     '可以发送消息/文件、可以检测未读并回复固定内容，但读不到消息正文。'}
    except Exception as exc:
        return {'found': False, 'accessible': False, 'class': '', 'children': 0,
                'message': '控件探测失败：' + str(exc)[:150]}


def _adapt_cached() -> dict:
    """诊断结果带 TTL 缓存：页面频繁刷新时不用每次都去截屏。"""
    global _adapt_cache
    now = time.time()
    with _lock:
        if _adapt_cache and now - _adapt_cache[0] < 6.0:
            return _adapt_cache[1]
        adapt = _adapt_now()
        _adapt_cache = (now, adapt)
        return adapt


def _adapt_now() -> dict:
    probe = _probe()
    if _WORKER is not None and _WORKER.alive():
        try:
            return _WORKER.call('diagnose', timeout=25.0) or {}
        except Exception as exc:
            return {'engine': 'generic', 'backend': 'win32', 'window': probe.get('found'),
                    'can_send': bool(probe.get('found')), 'error': str(exc)[:150]}
    if probe.get('found'):
        # 工作进程还没起，也先给出可用的适配信息，页面 chip 不至于一片空白
        accessible = bool(probe.get('accessible'))
        return {
            'engine': 'generic',
            'backend': 'uia' if accessible else 'win32',
            'widget_version': '',
            'window': True,
            'uia_tree': accessible,
            'search_box': True,
            'chat_input': True,
            'chat_list': True,
            'send_button': True,
            'can_send': True,
            'can_send_file': True,
            'can_open_chat': True,
            'can_read_text': accessible,
            'can_list_contacts': accessible,
            'notes': ['控件树可读（结构定位）' if accessible
                      else '微信 Qt 自绘界面：使用窗口截图 + 键鼠注入，可发消息、可检测未读红点'],
            'error': '',
        }
    return {'engine': 'generic', 'backend': '', 'window': False,
            'uia_tree': False, 'error': '未检测到微信窗口'}


def status() -> dict:
    with _lock:
        _load_config()
        probe = _probe()
        running = _wechat_running() or bool(probe.get('found'))
        _state['wechat_running'] = running
        if not probe.get('accessible'):
            _state['last_error'] = probe.get('message', '')
        adapt = _adapt_cached()
        return {
            'versions': _versions(),
            'version': _engine_label or _config.get('version', ''),
            'locale': _config.get('locale', 'zh-CN'),
            'wechat_running': running,
            'weixin_path': weixin_path(),
            'engine_ready': bool(_WORKER is not None and _WORKER.alive()),
            'probe': probe,
            'adapt': adapt,
            'status': _state['status'],
            'last_error': _state['last_error'],
            'auto_reply': bool(_state['auto_reply']),
            'schedule': bool(_state['schedule']),
            'poll_interval': _config.get('poll_interval', 3.0),
            'cooldown': _config.get('cooldown', 60.0),
            'rules': _config.get('rules', []),
            'clocks': _config.get('clocks', []),
            'llm': _llm_summary(),
            'log': list(_logs)[-40:],
        }


def _versions() -> list:
    try:
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        import versions
        return versions.get_version_labels()
    except Exception:
        return []


def _llm_summary() -> dict:
    cfg = _config.get('llm') or {}
    return {
        'enabled': bool(cfg.get('enabled')),
        'base_url': cfg.get('base_url', ''),
        'model': cfg.get('model', ''),
        'has_key': bool(cfg.get('api_key')),
        'system_prompt': cfg.get('system_prompt', ''),
        'temperature': cfg.get('temperature', 0.8),
        'max_tokens': cfg.get('max_tokens', 300),
        'memory_enabled': bool(cfg.get('memory_enabled')),
    }


# --------------------------------------------------------------------------- 发送
def send_text(name: str, text: str, at_names=None) -> dict:
    with _lock:
        try:
            wc = get_engine()
            ok = wc.send_msg(name, at_names or [], text, search_user=True)
            _log(f"发送 {'成功' if ok else '失败(未找到联系人)'}: {name} <- {str(text)[:40]}")
            return {'ok': bool(ok), 'message': '已发送' if ok else '未找到该联系人/群聊'}
        except Exception as exc:
            _state.update(last_error=str(exc)[:200])
            _log(f"发送异常: {exc}")
            return {'ok': False, 'message': str(exc)[:200]}


def send_file(name: str, path: str) -> dict:
    with _lock:
        try:
            wc = get_engine()
            wc.send_file(name, path, search_user=True)
            _log(f"发送文件: {name} <- {path}")
            return {'ok': True, 'message': '已发送文件'}
        except Exception as exc:
            _state.update(last_error=str(exc)[:200])
            _log(f"发送文件异常: {exc}")
            return {'ok': False, 'message': str(exc)[:200]}


def send_batch(users: list, contents: list) -> dict:
    """按用户顺序群发：每个用户发一遍 contents 里匹配的内容。"""
    results = []
    for idx, user in enumerate(users):
        for c in contents:
            targets = str(c.get('targets') or '').strip()
            if targets and str(idx + 1) not in [x.strip() for x in targets.split(',') if x.strip()]:
                continue
            text = c.get('text') or ''
            if not text:
                continue
            at = [x for x in str(c.get('at') or '').split(',') if x.strip()]
            results.append(send_text(str(user), text, at))
            time.sleep(1.2)
    return {'ok': True, 'total': len(results), 'results': results}


def contacts() -> dict:
    with _lock:
        try:
            wc = get_engine()
            data = wc.find_all_contacts()
            if isinstance(data, list):
                rows = data
            elif hasattr(data, 'to_dict'):
                rows = data.to_dict('records')
            elif isinstance(data, dict):
                rows = list(data.values())
            else:
                rows = []
            return {'ok': True, 'items': rows[:500], 'total': len(rows)}
        except Exception as exc:
            return {'ok': False, 'message': str(exc)[:200], 'items': []}


def groups() -> dict:
    with _lock:
        try:
            wc = get_engine()
            rows = wc.find_all_groups()
            return {'ok': True, 'items': list(rows)[:500], 'total': len(rows)}
        except Exception as exc:
            return {'ok': False, 'message': str(exc)[:200], 'items': []}


def new_messages() -> dict:
    with _lock:
        try:
            wc = get_engine()
            rows = wc.find_new_messages()
            return {'ok': True, 'items': [{'name': n, 'last': m} for n, m in rows]}
        except Exception as exc:
            return {'ok': False, 'message': str(exc)[:200], 'items': []}


def diagnose() -> dict:
    """引擎自检：当前引擎能否定位到各组件的结构锚点。"""
    with _lock:
        try:
            wc = get_engine()
        except Exception as exc:
            return {'ok': False, 'message': '引擎加载失败：' + str(exc)[:200], 'adapt': {}}
        probe = getattr(wc, 'diagnose', None)
        if not callable(probe):
            return {'ok': False, 'message': '当前引擎不支持自检（请切到「自动适配（全版本）」）', 'adapt': {}}
        try:
            return {'ok': True, 'adapt': probe()}
        except Exception as exc:
            return {'ok': False, 'message': str(exc)[:200], 'adapt': {}}


# --------------------------------------------------------------------------- 配置
def save_config(patch: dict) -> dict:
    with _lock:
        global _engine, _engine_label
        _load_config()
        for key in ('version', 'locale', 'users', 'contents', 'clocks', 'rules', 'llm',
                    'poll_interval', 'cooldown', 'search_wait'):
            if key in patch:
                _config[key] = patch[key]
        if 'version' in patch or 'locale' in patch:
            # 让工作进程用新引擎重启
            if _WORKER is not None:
                try:
                    _WORKER.stop()
                    _WORKER.start()
                except Exception:
                    pass
            _engine_label = None
        _save_config()
        return {'ok': True, 'config': {k: _config.get(k) for k in
                                       ('version', 'locale', 'users', 'contents', 'clocks', 'rules', 'llm',
                                        'poll_interval', 'cooldown', 'search_wait')}}


def get_config() -> dict:
    with _lock:
        return _load_config()


# --------------------------------------------------------------------------- 自动回复
def _call_llm(question: str, contact: str, rule_prompt: str = '') -> str:
    from . import llm
    from ..database import SessionLocal
    cfg = dict(_config.get('llm') or {})
    system = rule_prompt or cfg.get('system_prompt') or '你是一个友善的微信助手，收到消息后给出简短、友好的自动回复。'
    with SessionLocal() as db:
        lc = llm.get_llm_config(db)
        if cfg.get('base_url'):
            lc.base_url = cfg['base_url'].rstrip('/')
        if cfg.get('api_key'):
            lc.api_key = cfg['api_key']
        if cfg.get('model'):
            lc.model = cfg['model']
        lc.enabled = True
        res = llm.chat(lc, system, f'[联系人: {contact}] {question}',
                       max_tokens=int(cfg.get('max_tokens', 300)),
                       temperature=float(cfg.get('temperature', 0.8)))
    return (res.get('content') or '').strip()


def llm_test(sample: str = "在吗？晚点回我一下") -> dict:
    """用当前配置真发一次请求，返回模型回复或具体错误（页面「测试连接」用）。"""
    with _lock:
        _load_config()
    try:
        text = _call_llm(sample, "测试联系人", "")
        if not text:
            return {'ok': False, 'message': '模型返回空内容'}
        return {'ok': True, 'reply': text,
                'model': (_config.get('llm') or {}).get('model', ''),
                'base_url': (_config.get('llm') or {}).get('base_url', '')}
    except Exception as exc:
        return {'ok': False, 'message': f'{type(exc).__name__}: {exc}'[:300]}


def _auto_loop():
    """自动回复主循环。

    微信 4.x 读不到消息正文，只能靠红色未读角标判断"有没有新消息"。
    所以以「一轮未读」为触发单位：角标全部消失 = 这一轮结束、清空已处理集合；
    只有新出现的未读才回复，避免同一条未读被反复回复。
    """
    # 自动化在独立工作进程里跑，本进程不需要任何 COM/UIA 初始化
    baseline_ready = False
    handled = set()
    while _state['auto_reply']:
        try:
            wc = get_engine()
            rule_contacts = [str(r.get('contact', '')).strip() for r in _config.get('rules', [])]
            # 通用适配引擎自带降级：控件树读不到时改用剪贴板轮询
            poll = getattr(wc, 'poll_new_messages', None)
            msgs = poll(rule_contacts) if poll else wc.find_new_messages()
            labels = {str(n) for n, _ in msgs}

            if not labels:
                handled.clear()          # 全部已读：本轮结束
                if not baseline_ready:
                    baseline_ready = True
                    _log('自动回复已就绪：当前没有未读消息')
                time.sleep(float(_config.get('poll_interval', 3.0)))
                continue

            if not baseline_ready:
                handled |= labels
                baseline_ready = True
                _log(f'自动回复基线建立：跳过已有未读 {len(labels)} 个')
                time.sleep(float(_config.get('poll_interval', 3.0)))
                continue

            now = datetime.now()
            for name, last in sorted(msgs, key=lambda x: str(x[0])):
                if not _state['auto_reply']:
                    break
                name = str(name)
                if name in handled:
                    continue
                cooldown = float(_config.get('cooldown', 60.0))
                last_at = _last_reply.get(name)
                if last_at and (now - last_at).total_seconds() < cooldown:
                    continue
                hit = None
                for rule in _config.get('rules', []):
                    if str(rule.get('contact', '')).strip() == name:
                        hit = rule
                        break
                if not hit and name.startswith('会话#'):
                    # 截图策略：只能检测"第几个未读会话"，读不到名字，
                    # 因此用第一条规则的文案回复这个未读会话。
                    rules = _config.get('rules', [])
                    hit = rules[0] if rules else {'reply': '您好，我现在有点忙，稍后回复您～'}
                if not hit:
                    handled.add(name)
                    continue
                reply = str(hit.get('reply', '')).strip()
                try:
                    if reply.lower() == 'llm':
                        question = str(last)
                        if question.startswith('会话#') or '新消息' in question:
                            # 4.x 读不到正文，给模型一个诚实的上下文
                            question = ('对方刚给我发了一条微信消息，我这边只看到未读提示、看不到正文。'
                                        '请回一句自然、得体、能接住话的话，不要提"看不到内容"。')
                        text = _call_llm(question, name, str(hit.get('prompt', '')))
                    else:
                        text = reply
                    if not text:
                        _log(f'跳过 {name}：回复内容为空（规则里既没填固定文案，也没开 LLM）')
                        handled.add(name)
                        continue
                    wc.send_auto_reply(name, text)
                    _last_reply[name] = now
                    handled.add(name)
                    _log(f'自动回复 {name}: {text[:40]}')
                except Exception as exc:
                    _log(f'自动回复 {name} 失败: {exc}')
        except Exception as exc:
            _state.update(last_error=str(exc)[:200])
            _log(f'自动回复线程异常: {exc}')
        time.sleep(float(_config.get('poll_interval', 3.0)))


def start_auto_reply() -> dict:
    with _lock:
        if _state['auto_reply']:
            return {'ok': True, 'message': '自动回复已在运行'}
        _state.update(auto_reply=True, status='自动回复运行中')
        global _auto_thread
        _auto_thread = threading.Thread(target=_auto_loop, name='wechat-auto-reply', daemon=True)
        _auto_thread.start()
        _log('自动回复已启动')
        return {'ok': True, 'message': '自动回复已启动'}


def stop_auto_reply() -> dict:
    with _lock:
        _state.update(auto_reply=False, status='自动回复已停止')
        _log('自动回复已停止')
        return {'ok': True, 'message': '自动回复已停止'}


# --------------------------------------------------------------------------- 定时发送
def _clock_loop():
    executed = set()
    while _state['schedule']:
        try:
            now = datetime.now()
            for i, clock in enumerate(_config.get('clocks', [])):
                key = f"{i}:{clock.get('time')}"
                if key in executed:
                    continue
                try:
                    dt = datetime.strptime(str(clock.get('time', '')), '%Y-%m-%d %H:%M')
                except ValueError:
                    continue
                diff = (now - dt).total_seconds()
                if 0 <= diff <= 60:
                    send_batch(clock.get('users', []), clock.get('contents', []))
                    executed.add(key)
                    _log(f'定时任务触发: {clock.get("time")}')
                elif diff > 60:
                    executed.add(key)
        except Exception as exc:
            _log(f'定时线程异常: {exc}')
        time.sleep(20)


def start_schedule() -> dict:
    with _lock:
        if _state['schedule']:
            return {'ok': True, 'message': '定时任务已在运行'}
        _state.update(schedule=True, status='定时任务运行中')
        global _clock_thread
        _clock_thread = threading.Thread(target=_clock_loop, name='wechat-clock', daemon=True)
        _clock_thread.start()
        _log('定时任务已启动')
        return {'ok': True, 'message': '定时任务已启动'}


def stop_schedule() -> dict:
    with _lock:
        _state.update(schedule=False, status='定时任务已停止')
        _log('定时任务已停止')
        return {'ok': True, 'message': '定时任务已停止'}


def start_all() -> dict:
    a = start_auto_reply()
    b = start_schedule()
    return {'ok': a['ok'] and b['ok'], 'auto_reply': a, 'schedule': b}


def stop_all() -> dict:
    a = stop_auto_reply()
    b = stop_schedule()
    return {'ok': True, 'auto_reply': a, 'schedule': b}
