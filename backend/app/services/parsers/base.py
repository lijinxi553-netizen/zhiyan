"""解析器基础设施：数据结构、时间/发送者归一化、消息类型识别。"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

# ----------------------------------------------------------------------------- 数据结构


@dataclass
class RawMessage:
    """解析器输出的原始消息。"""

    ts: datetime | None
    sender: str
    content: str
    msg_type: str = "text"
    line_no: int = 0
    raw: str = ""


@dataclass
class ParseResult:
    ok: bool
    fmt: str = ""
    messages: list[RawMessage] = field(default_factory=list)
    skipped: int = 0
    warnings: list[str] = field(default_factory=list)
    error: str = ""
    mapping: dict = field(default_factory=dict)
    columns: list[str] = field(default_factory=list)
    preview: list[dict] = field(default_factory=list)
    needs_mapping: bool = False
    file_stats: list[dict] = field(default_factory=list)
    encoding: str = ""
    # 命中的排版类型 -> 条数，供预览页展示"识别到了哪种导出格式"
    header_kinds: dict = field(default_factory=dict)


# ----------------------------------------------------------------------------- 常量

DATE_RE = r"(?:\d{4}[-/.年]\s?\d{1,2}[-/.月]\s?\d{1,2}日?|\d{1,2}[-/.]\d{1,2})"
TIME_RE = r"\d{1,2}:\d{2}(?::\d{2})?"

SYSTEM_SENDERS = {"系统消息", "群系统消息", "系统", "QQ系统消息", "群助手", "QQ群管家", "群通知"}

TYPE_TAGS = {
    "image": ("[图片]", "[image]", "[图片消息]", "<img", "[photo]", "[动画表情]", "[表情]", "[emoji]", "[贴图]"),
    "voice": ("[语音]", "[voice]", "[音频]", "[video]", "[视频]"),
    "video": ("[视频]", "[video]", "[小视频]"),
    "file": ("[文件]", "[file]", "[离线文件]", "[群文件]"),
    "location": ("[位置]", "[location]"),
    "card": ("[名片]", "[card]", "[链接]", "[分享]"),
    "system": ("[系统消息]", "[system]", "撤回了一条消息", "加入了群聊", "邀请", "退出了群聊", "被禁言", "修改了群名", "群公告"),
}


def detect_msg_type(sender: str, content: str) -> str:
    c = (content or "").strip()
    if sender in SYSTEM_SENDERS:
        return "system"
    low = c.lower()
    for mtype in ("voice", "video", "image", "file", "location", "card"):
        for tag in TYPE_TAGS[mtype]:
            if tag.lower() in low:
                if tag in ("[动画表情]", "[表情]", "[emoji]"):
                    return "emoji"
                if mtype == "voice" and tag in ("[video]", "[视频]"):
                    continue
                return mtype
    if len(c) <= 12 and re.fullmatch(r"[\[【][^\]】]{1,10}[\]】]", c):
        return "emoji"
    for tag in TYPE_TAGS["system"]:
        if tag in c and len(c) < 80:
            return "system"
    return "text"


# ----------------------------------------------------------------------------- 时间解析

_DT_PATTERNS = [
    # 2023-05-12 14:22:31 / 2023/5/12 14:22 / 2023年5月12日 14:22:31
    (re.compile(r"(\d{4})[-/.年]\s?(\d{1,2})[-/.月]\s?(\d{1,2})日?[\sT]+(\d{1,2}):(\d{2})(?::(\d{2}))?"), "ymdhms"),
    # 2023-05-12
    (re.compile(r"^(\d{4})[-/.年]\s?(\d{1,2})[-/.月]\s?(\d{1,2})日?$"), "ymd"),
    # 05-12 14:22  (无年份)
    (re.compile(r"^(\d{1,2})[-/.](\d{1,2})[\s]+(\d{1,2}):(\d{2})(?::(\d{2}))?$"), "mdhms"),
    # 14:22:31
    (re.compile(r"^(\d{1,2}):(\d{2})(?::(\d{2}))?$"), "hms"),
    # 20230512 14:22
    (re.compile(r"^(\d{4})(\d{2})(\d{2})\s?(\d{1,2}):(\d{2})(?::(\d{2}))?$"), "compact"),
]


def parse_datetime(value, default_year: int | None = None, ref_date: datetime | None = None) -> datetime | None:
    """尽最大努力把任意常见写法解析成 datetime。失败返回 None。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(microsecond=0)
    if hasattr(value, "to_pydatetime"):  # pandas.Timestamp
        try:
            return value.to_pydatetime().replace(microsecond=0)
        except Exception:  # pragma: no cover
            return None
    if isinstance(value, str) and re.fullmatch(r"\d{10}(\d{3})?", value.strip()):
        value = int(value.strip())
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        # 秒级 / 毫秒级时间戳（QQ 导出工具常见）
        try:
            v = float(value)
            if v > 1_000_000_000:
                if v > 1_000_000_000_000:
                    v = v / 1000
                return datetime.fromtimestamp(v).replace(microsecond=0)
            if 20000 < v < 60000:  # Excel 序列日期
                return (datetime(1899, 12, 30) + timedelta(days=v)).replace(microsecond=0)
        except Exception:  # pragma: no cover
            return None
    s = str(value).strip()
    if not s:
        return None
    s = s.replace("上午", "AM").replace("下午", "PM").replace("　", " ")
    s = re.sub(r"\s+", " ", s)
    pm = "PM" in s.upper()
    s_clean = re.sub(r"(AM|PM)", "", s, flags=re.I).strip()

    for rx, kind in _DT_PATTERNS:
        m = rx.search(s_clean)
        if not m:
            continue
        g = m.groups()
        try:
            if kind == "ymdhms":
                y, mo, d, hh, mi, ss = g[0], g[1], g[2], g[3], g[4], g[5]
            elif kind == "ymd":
                return datetime(int(g[0]), int(g[1]), int(g[2]))
            elif kind == "mdhms":
                year = default_year or (ref_date.year if ref_date else datetime.now().year)
                y, mo, d, hh, mi, ss = year, g[0], g[1], g[2], g[3], g[4]
            elif kind == "hms":
                base = ref_date or datetime.now()
                return base.replace(
                    hour=int(g[0]) % 24, minute=int(g[1]), second=int(g[2] or 0), microsecond=0
                )
            else:  # compact
                y, mo, d, hh, mi, ss = g[0], g[1], g[2], g[3], g[4], g[5]
            hh = int(hh)
            if pm and hh < 12:
                hh += 12
            return datetime(int(y), int(mo), int(d), hh % 24, int(mi), int(ss or 0))
        except (ValueError, TypeError):
            continue
    return None


# ----------------------------------------------------------------------------- 发送者归一化

_QQ_TAIL = re.compile(r"[\(（<]\s*(?:QQ[:：]?\s*)?\d{4,12}\s*[\)）>]\s*$")
_AT_PREFIX = re.compile(r"^[\s\*·\-]+")
_BAD_SENDER = re.compile(r"^\d{1,2}:\d{2}(:\d{2})?$")


def clean_sender(raw: str) -> str:
    s = str(raw or "").strip().strip("\u200b ")
    s = _AT_PREFIX.sub("", s)
    s = re.sub(r"^[\[【](.+?)[\]】]$", r"\1", s)  # [张三] / 【张三】 -> 张三
    s = _QQ_TAIL.sub("", s)              # 张三(123456789) -> 张三
    s = re.sub(r"\s*<[^>]{0,60}>$", "", s)   # 张三<xx@qq.com>
    s = s.strip(" \t:：|")
    return s[:64]


def mask_name(name: str) -> str:
    """脱敏展示：保留首字与长度信息。"""
    n = (name or "").strip()
    if not n:
        return "**"
    if len(n) == 1:
        return n + "*"
    if len(n) == 2:
        return n[0] + "*"
    return n[0] + "*" * min(len(n) - 2, 3) + n[-1]


def name_hash(name: str) -> str:
    return hashlib.sha256((name or "").strip().encode("utf-8")).hexdigest()[:24]


def is_valid_sender(name: str) -> bool:
    if not name or len(name) > 40:
        return False
    if _BAD_SENDER.match(name):
        return False
    if name.lower() in {"消息记录", "消息对象", "导出时间", "qq", "内容", "时间"}:
        return False
    return True
