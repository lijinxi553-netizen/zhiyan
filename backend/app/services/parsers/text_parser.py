"""纯文本聊天记录解析器。

覆盖 QQ 客户端「消息管理器 → 导出消息记录(.txt)」、QQ 群文件 txt、手动整理文本等
常见排版。核心思路：先用多套表头正则识别「时间 + 发送者」行，未命中的行视为
上一条消息的续行（多行消息）。
"""
from __future__ import annotations

import re

from .base import (
    DATE_RE,
    TIME_RE,
    ParseResult,
    RawMessage,
    clean_sender,
    detect_msg_type,
    is_valid_sender,
    parse_datetime,
)

# Unix 秒/毫秒级时间戳 + 发送者（部分第三方导出工具用这种排版）
TIMESTAMP_RE = r"\d{10}(?:\d{3})?"

# (正则, 说明) —— 按优先级依次尝试
HEADER_PATTERNS: list[tuple[re.Pattern, str]] = [
    # 1683882151 张三: 内容（时间戳必须排在日期正则前，避免被短日期规则吃掉）
    (re.compile(rf"^\s*(?P<stamp>{TIMESTAMP_RE})\s+(?P<sender>[^:：]{{1,40}})\s*[:：]\s*(?P<content>.*)$"), "timestamp_sender_content"),
    # 1683882151 张三 （正文在下一行）
    (re.compile(rf"^\s*(?P<stamp>{TIMESTAMP_RE})\s+(?P<sender>[^:：]{{1,40}})\s*$"), "timestamp_sender"),
    # 2023-05-12 14:22:31 张三: 内容（必须排在纯 sender 之前，否则整行会被当成发送者）
    (re.compile(rf"^\s*(?P<date>{DATE_RE})\s+(?P<time>{TIME_RE})\s+(?P<sender>[^:：]{{1,40}})\s*[:：]\s*(?P<content>.*)$"), "date_time_sender_content"),
    # 2023-05-12 14:22:31 张三(123456789)
    (re.compile(rf"^\s*(?P<date>{DATE_RE})\s+(?P<time>{TIME_RE})\s+(?P<sender>.{{1,48}}?)\s*$"), "date_time_sender"),
    # 张三 2023-05-12 14:22:31
    (re.compile(rf"^\s*(?P<sender>[^\s]{{1,40}})\s+(?P<date>{DATE_RE})\s+(?P<time>{TIME_RE})\s*$"), "sender_date_time"),
    # [2023-05-12 14:22:31] 张三: 内容
    (re.compile(rf"^\s*[\[【](?P<date>{DATE_RE})\s+(?P<time>{TIME_RE})[\]】]\s*(?P<sender>[^:：]{{1,40}})\s*[:：]?\s*(?P<content>.*)$"), "bracket"),
    # 2023-05-12 14:22:31 张三(123456789) <内容同一行>
    (re.compile(rf"^\s*(?P<date>{DATE_RE})\s+(?P<time>{TIME_RE})\s+(?P<sender>\S.{{0,40}}?[\)）>])\s+(?P<content>.+)$"), "date_time_sender_paren_content"),
    # 14:22:31 张三: 内容    （无日期，靠日期分隔行；带冒号正文）
    (re.compile(rf"^\s*(?P<time>{TIME_RE})\s+(?P<sender>[^:：]{{1,40}})\s*[:：]\s*(?P<content>.*)$"), "time_sender_content"),
    # 14:22:31 张三          （无日期，靠日期分隔行）
    (re.compile(rf"^\s*(?P<time>{TIME_RE})\s+(?P<sender>[^\s]{{1,40}})\s*$"), "time_sender"),
    # 张三 14:22:31
    (re.compile(rf"^\s*(?P<sender>[^\s]{{1,40}})\s+(?P<time>{TIME_RE})\s*$"), "sender_time"),
]

DATE_SEP = re.compile(
    r"^\s*(?:[-=*#]{0,8}\s*)?(\d{4})[-/.年]\s?(\d{1,2})[-/.月]\s?(\d{1,2})日?\s*(?:[-=*#]{0,8})?\s*$"
)
# 行首序号："1. " / "1、" / "1) " / "[1] " / "1 " / "1｜"，只在原行匹配失败时才尝试剥离。
# 标点可选以兼容纯空格分隔；限定 1~4 位数字，且后面必须紧跟空白，
# 因此不会误伤 "2023-05-12..."（后接 -）、"05-12..." 或 10 位时间戳。
INDEX_PREFIX = re.compile(r"^\s*(?:\[\s*\d{1,4}\s*\]|\d{1,4}\s*[.、)）｜|]?)\s+")
NOISE_PATTERNS = [
    re.compile(r"^消息记录（?.*$"),
    re.compile(r"^消息分组[:：]?"),
    re.compile(r"^消息对象[:：]?"),
    re.compile(r"^导出时间[:：]?"),
    re.compile(r"^={3,}$"),
    re.compile(r"^-{3,}$"),
    re.compile(r"^\*{3,}$"),
    re.compile(r"^={2,}\s*.+?\s*={2,}$"),
    re.compile(r"^(?:QQ|qq)\s*[:：]\s*\d+$"),
    re.compile(r"^第\s*\d+\s*页"),
    re.compile(r"^\s*$"),
]


def _is_noise(line: str) -> bool:
    return any(p.match(line) for p in NOISE_PATTERNS)


def parse_text(text: str, source_name: str = "") -> ParseResult:
    result = ParseResult(ok=False, fmt="txt")
    lines = text.splitlines()
    if not lines:
        result.error = "文件内容为空。"
        return result

    messages: list[RawMessage] = []
    current: RawMessage | None = None
    current_date: tuple[int, int, int] | None = None
    skipped = 0
    matched_headers = 0

    for idx, line in enumerate(lines, start=1):
        raw_line = line.rstrip("\r\n")
        line = raw_line.strip("\u200b\ufeff ")

        if _is_noise(line):
            continue

        m_sep = DATE_SEP.match(line)
        if m_sep and not re.search(TIME_RE, line):
            try:
                current_date = (int(m_sep.group(1)), int(m_sep.group(2)), int(m_sep.group(3)))
            except ValueError:
                pass
            continue

        # 原行匹配失败时，再试一次剥离行首序号的行；不改动噪声/日期分隔判断
        candidates = [line]
        stripped = INDEX_PREFIX.sub("", line, count=1)
        if stripped != line and stripped.strip():
            candidates.append(stripped)

        matched = False
        for candidate in candidates:
            for pattern, kind in HEADER_PATTERNS:
                m = pattern.match(candidate)
                if not m:
                    continue
                groups = m.groupdict()
                sender = clean_sender(groups.get("sender", ""))
                if not is_valid_sender(sender):
                    continue
                date_str = groups.get("date")
                time_str = groups.get("time")
                stamp_str = groups.get("stamp")
                if stamp_str:
                    ts = parse_datetime(stamp_str)
                elif date_str:
                    if current_date and not re.match(r"^\d{4}", date_str.strip()):
                        date_str = f"{current_date[0]}-{current_date[1]}-{current_date[2]} {date_str}"
                    ts = parse_datetime(f"{date_str} {time_str}")
                elif current_date:
                    ts = parse_datetime(
                        f"{current_date[0]}-{current_date[1]}-{current_date[2]} {time_str}"
                    )
                else:
                    ts = None
                if ts is None:
                    continue
                sender = re.sub(r"[\(（]\s*\d{4,12}\s*[\)）]$", "", sender).strip() or sender
                content = (groups.get("content") or "").strip()
                current = RawMessage(
                    ts=ts, sender=sender, content=content, line_no=idx, raw=raw_line
                )
                current.msg_type = detect_msg_type(sender, content)
                messages.append(current)
                result.header_kinds[kind] = result.header_kinds.get(kind, 0) + 1
                matched = True
                matched_headers += 1
                break
            if matched:
                break

        if matched:
            continue

        # 续行
        if current is not None:
            add = line
            if not add:
                continue
            current.content = (current.content + "\n" + add).strip() if current.content else add
            current.msg_type = detect_msg_type(current.sender, current.content)
        else:
            skipped += 1

    if not messages:
        result.error = (
            "未能从文本中识别出对话结构。请确认文件是聊天记录导出文件（每行包含时间与发言人），"
            "或在下一步手动指定字段映射。"
        )
        result.skipped = skipped
        result.needs_mapping = True
        return result

    # 时间缺失的消息统一剔除
    clean_msgs = [m for m in messages if m.ts is not None]
    result.ok = True
    result.fmt = "txt"
    result.messages = clean_msgs
    result.skipped = skipped + (len(messages) - len(clean_msgs))
    if matched_headers and skipped > matched_headers * 3:
        result.warnings.append(
            f"有 {skipped} 行无法归入任何消息（可能包含群公告、系统提示或格式差异），已忽略。"
        )
    result.mapping = {"time": "行内时间", "sender": "行内发言人", "content": "行内正文"}
    return result


def parse_plain_blocks(text: str) -> ParseResult:
    """兜底：形如 `[时间] 发言人：内容` 的自由格式。"""
    result = ParseResult(ok=False, fmt="txt")
    msgs: list[RawMessage] = []
    for idx, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        m = re.match(rf"^[\[\(]?(?P<date>{DATE_RE})\s*(?P<time>{TIME_RE})?[\]\)]?\s*(?P<sender>[^:：]{{1,32}})[:：]\s*(?P<content>.+)$", line)
        if not m:
            continue
        ts = parse_datetime(f"{m.group('date')} {m.group('time') or '00:00:00'}")
        if not ts:
            continue
        sender = clean_sender(m.group("sender"))
        if not is_valid_sender(sender):
            continue
        content = m.group("content").strip()
        msgs.append(RawMessage(ts=ts, sender=sender, content=content, msg_type=detect_msg_type(sender, content), line_no=idx, raw=line))
    if msgs:
        result.ok = True
        result.messages = msgs
    else:
        result.error = "未能解析出任何消息。"
    return result
