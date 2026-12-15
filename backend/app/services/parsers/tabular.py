"""表格类（CSV / Excel / JSON）聊天记录解析器 + 字段自动识别。"""
from __future__ import annotations

import csv
import io
import json
import re
from datetime import datetime

from .base import (
    ParseResult,
    RawMessage,
    clean_sender,
    detect_msg_type,
    is_valid_sender,
    parse_datetime,
)

TIME_KEYS = [
    "时间", "发送时间", "消息时间", "日期", "发送日期", "时间戳", "记录时间", "聊天时间",
    "time", "datetime", "date", "timestamp", "msg_time", "send_time", "created_at",
]
SENDER_KEYS = [
    "发送者", "发送人", "发送者昵称", "昵称", "群昵称", "群名片", "用户名", "用户", "发言人",
    "成员", "成员昵称", "sender", "nickname", "nick", "user", "username", "from", "name",
    "send_user", "speaker",
]
CONTENT_KEYS = [
    "内容", "消息", "消息内容", "正文", "文本", "聊天内容", "消息正文", "文本内容",
    "content", "message", "text", "msg", "body", "msg_content",
]
TYPE_KEYS = ["类型", "消息类型", "消息种类", "type", "msg_type", "message_type", "kind"]


def _norm(col: str) -> str:
    return re.sub(r"[\s_\-:：()（）\[\]]", "", str(col)).strip().lower()


def _match_column(columns: list[str], keys: list[str]) -> str | None:
    norm_cols = {c: _norm(c) for c in columns}
    # 1) 完全相等
    for key in keys:
        k = _norm(key)
        for c, nc in norm_cols.items():
            if nc == k:
                return c
    # 2) 包含
    for key in keys:
        k = _norm(key)
        for c, nc in norm_cols.items():
            if k and (k in nc or nc in k) and len(nc) <= len(k) + 6:
                return c
    return None


def detect_mapping(columns: list[str]) -> dict:
    mapping = {
        "time": _match_column(columns, TIME_KEYS),
        "sender": _match_column(columns, SENDER_KEYS),
        "content": _match_column(columns, CONTENT_KEYS),
        "type": _match_column(columns, TYPE_KEYS),
    }
    # 内容列与发送者列撞车时，改用"最长的文本列"
    if mapping["content"] and mapping["content"] in (mapping["sender"], mapping["time"]):
        mapping["content"] = None
    # ID 类列不是消息内容
    if mapping["content"]:
        nc = _norm(mapping["content"])
        if nc.endswith("id") or nc in ("id", "messageid", "msgid", "uin", "qq"):
            mapping["content"] = None
    # 内容列不能同时被当成"消息类型"列：模糊匹配会把 message/msg 误认成 type。
    # 类型列必须是明确含"类型/种类/type"字样的列，且不与时间/发送者/内容列撞车。
    tc = mapping.get("type")
    if tc:
        nc = _norm(tc)
        if tc in (mapping["time"], mapping["sender"], mapping["content"]):
            mapping["type"] = None
        elif not (nc.endswith("type") or "类型" in tc or "种类" in tc or nc == "kind"):
            mapping["type"] = None
    return mapping


def _rows_to_messages(rows: list[dict], mapping: dict, ref: datetime | None = None) -> tuple[list[RawMessage], int, list[str]]:
    msgs: list[RawMessage] = []
    skipped = 0
    warnings: list[str] = []
    tcol, scol, ccol, tycol = mapping.get("time"), mapping.get("sender"), mapping.get("content"), mapping.get("type")
    bad_time = 0
    for i, row in enumerate(rows):
        content = str(row.get(ccol) if ccol else "").strip()
        if content.lower() in ("nan", "none"):
            content = ""
        sender_raw = str(row.get(scol) if scol else "").strip()
        if sender_raw.lower() in ("nan", "none"):
            sender_raw = ""
        sender = clean_sender(sender_raw) or "未知成员"
        ts = parse_datetime(row.get(tcol), ref_date=ref) if tcol else None
        if ts is None:
            # 时间与内容可能合并在同一列
            if content:
                m = re.search(r"(\d{4}[-/.年]\s?\d{1,2}[-/.月]\s?\d{1,2}日?\s*\d{1,2}:\d{2}(?::\d{2})?)", content)
                if m:
                    ts = parse_datetime(m.group(1))
                    content = content.replace(m.group(1), "").strip(" -:|　")
        if ts is None:
            bad_time += 1
            skipped += 1
            continue
        if not content:
            skipped += 1
            continue
        if not is_valid_sender(sender):
            sender = "未知成员"
        mtype = detect_msg_type(sender, content)
        if tycol:
            raw_type = str(row.get(tycol) or "").strip().lower()
            if raw_type and raw_type not in ("nan", "none"):
                mtype = _map_type(raw_type) or mtype
        msgs.append(RawMessage(ts=ts, sender=sender, content=content, msg_type=mtype, line_no=i + 2, raw=content))
    if bad_time:
        warnings.append(f"有 {bad_time} 行时间无法识别，已跳过。")
    return msgs, skipped, warnings


def _map_type(raw: str) -> str | None:
    table = {
        "text": "text", "文本": "text", "消息": "text", "普通消息": "text",
        "image": "image", "图片": "image", "照片": "image",
        "emoji": "emoji", "表情": "emoji", "动画表情": "emoji",
        "voice": "voice", "语音": "voice", "音频": "voice",
        "video": "video", "视频": "video",
        "file": "file", "文件": "file",
        "system": "system", "系统": "system", "系统消息": "system",
    }
    return table.get(raw)


# ----------------------------------------------------------------------------- CSV


def read_text_auto(data: bytes) -> tuple[str, str]:
    """带回退的编码探测。"""
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk", "big5", "utf-16"):
        try:
            return data.decode(enc), enc
        except UnicodeDecodeError:
            continue
    try:
        from charset_normalizer import from_bytes

        best = from_bytes(data).best()
        if best:
            return str(best), best.encoding or "unknown"
    except Exception:  # pragma: no cover
        pass
    return data.decode("utf-8", errors="replace"), "utf-8(replace)"


def _sniff_delimiter(sample: str) -> str:
    try:
        dialect = csv.Sniffer().sniff(sample[:8000], delimiters=",;\t|")
        return dialect.delimiter
    except Exception:
        counts = {d: sample[:8000].count(d) for d in [",", ";", "\t", "|"]}
        best = max(counts, key=counts.get)
        return best if counts[best] > 0 else ","


def parse_csv(data: bytes, mapping: dict | None = None) -> ParseResult:
    result = ParseResult(ok=False, fmt="csv")
    text, encoding = read_text_auto(data)
    result.encoding = encoding
    if not text.strip():
        result.error = "CSV 文件为空。"
        return result
    delim = _sniff_delimiter(text)
    reader = csv.DictReader(io.StringIO(text), delimiter=delim)
    columns = [c for c in (reader.fieldnames or []) if c is not None]
    rows = list(reader)
    if not columns or not rows:
        result.error = "CSV 结构无法识别：缺少表头或数据行。"
        result.needs_mapping = True
        return result
    result.columns = columns
    used_mapping = mapping or detect_mapping(columns)
    result.mapping = used_mapping
    missing = [k for k in ("time", "content") if not used_mapping.get(k)]
    if missing:
        result.needs_mapping = True
        result.preview = _preview(columns, rows)
        result.error = "未能自动识别时间列或内容列，请手动指定字段映射。"
        return result
    msgs, skipped, warnings = _rows_to_messages(rows, used_mapping)
    result.warnings.extend(warnings)
    result.skipped = skipped
    if not msgs:
        result.needs_mapping = True
        result.preview = _preview(columns, rows)
        result.error = "识别到表头但没有任何一行的数据可用，请检查时间列与内容列。"
        return result
    result.ok = True
    result.messages = msgs
    return result


def _preview(columns: list[str], rows: list[dict], n: int = 6) -> list[dict]:
    out = []
    for r in rows[:n]:
        out.append({c: ("" if r.get(c) is None else str(r.get(c))[:120]) for c in columns[:8]})
    return out


# ----------------------------------------------------------------------------- Excel


def parse_excel(data: bytes, mapping: dict | None = None) -> ParseResult:
    result = ParseResult(ok=False, fmt="xlsx")
    try:
        import pandas as pd
    except ImportError:  # pragma: no cover
        result.error = "服务端缺少 pandas/openpyxl，无法解析 Excel。请执行 pip install -r requirements.txt。"
        return result
    try:
        sheets = pd.read_excel(io.BytesIO(data), sheet_name=None, dtype=str)
    except Exception as exc:  # noqa: BLE001
        result.error = f"Excel 解析失败：{exc}。若文件为旧版 .xls，请另存为 .xlsx 后重试。"
        return result
    if not sheets:
        result.error = "Excel 中没有工作表。"
        return result
    # 选择非空行最多的工作表
    best_name, best_df = None, None
    for name, df in sheets.items():
        if df is None or df.empty:
            continue
        if best_df is None or len(df) > len(best_df):
            best_name, best_df = name, df
    if best_df is None:
        result.error = "Excel 工作表均为空。"
        return result
    df = best_df.dropna(how="all")
    columns = [str(c).strip() for c in df.columns]
    df.columns = columns
    result.columns = columns
    result.warnings.append(f"已读取工作表「{best_name}」，共 {len(df)} 行。")
    used_mapping = mapping or detect_mapping(columns)
    result.mapping = used_mapping
    rows = df.fillna("").to_dict(orient="records")
    if not used_mapping.get("time") or not used_mapping.get("content"):
        result.needs_mapping = True
        result.preview = _preview(columns, rows)
        result.error = "未能自动识别时间列或内容列，请手动指定字段映射。"
        return result
    msgs, skipped, warnings = _rows_to_messages(rows, used_mapping)
    result.warnings.extend(warnings)
    result.skipped = skipped
    if not msgs:
        result.needs_mapping = True
        result.preview = _preview(columns, rows)
        result.error = "没有可用数据行，请检查字段映射是否正确。"
        return result
    result.ok = True
    result.messages = msgs
    return result


# ----------------------------------------------------------------------------- JSON

TIME_KEYS_NESTED = {"time", "timestamp", "msgtime", "msg_time", "sendtime", "date", "datetime", "时间"}
SENDER_KEYS_NESTED = ("nickname", "card", "name", "sendername", "sender_name", "nick", "uin", "qq", "昵称", "发送人")
CONTENT_LIST_KEYS = {"elements", "element", "message", "msg", "content", "contents", "segments", "messages"}
TEXT_KEYS = {"text", "content", "data", "msg", "value", "plain"}


def _dig_scalar(obj, keys, depth: int = 0):
    """在嵌套结构里找第一个键名命中且是标量的值。"""
    if depth > 4 or not isinstance(obj, dict):
        return None
    low = {str(k).lower(): v for k, v in obj.items()}
    for k in keys:
        v = low.get(k)
        if v is not None and not isinstance(v, (dict, list)):
            return v
    for v in low.values():
        if isinstance(v, dict):
            r = _dig_scalar(v, keys, depth + 1)
            if r is not None:
                return r
    return None


def _extract_text(obj, depth: int = 0) -> str:
    """把 OneBot / NapCat 风格的 segments 结构拼成纯文本。"""
    if depth > 5 or obj is None:
        return ""
    if isinstance(obj, str):
        return obj
    if isinstance(obj, list):
        return "".join(_extract_text(x, depth + 1) for x in obj)
    if isinstance(obj, dict):
        low = {str(k).lower(): v for k, v in obj.items()}
        for k in ("text", "content", "msg", "plain", "value", "data"):
            v = low.get(k)
            if isinstance(v, str) and v.strip():
                return v
            if isinstance(v, (dict, list)):
                got = _extract_text(v, depth + 1)
                if got.strip():
                    return got
        for k in CONTENT_LIST_KEYS:
            v = low.get(k)
            if isinstance(v, (list, str)):
                got = _extract_text(v, depth + 1)
                if got.strip():
                    return got
        return ""
    return ""


def _try_nested(records: list) -> tuple[list[RawMessage], int]:
    """兜底：自动从嵌套 JSON（如 NapCat / qq-chat-exporter 导出）提取时间、昵称、正文。"""
    msgs: list[RawMessage] = []
    skipped = 0
    for i, rec in enumerate(records):
        if not isinstance(rec, dict):
            skipped += 1
            continue
        ts = parse_datetime(_dig_scalar(rec, TIME_KEYS_NESTED))
        sender = clean_sender(str(_dig_scalar(rec, SENDER_KEYS_NESTED) or "")) or "未知成员"
        content = _extract_text(rec).strip()
        if ts is None or not content:
            skipped += 1
            continue
        msgs.append(
            RawMessage(
                ts=ts,
                sender=sender,
                content=content,
                msg_type=detect_msg_type(sender, content),
                line_no=i + 1,
                raw=content,
            )
        )
    return msgs, skipped


def parse_json(data: bytes, mapping: dict | None = None) -> ParseResult:
    result = ParseResult(ok=False, fmt="json")
    text, encoding = read_text_auto(data)
    result.encoding = encoding
    try:
        payload = json.loads(text)
    except Exception as exc:  # noqa: BLE001
        result.error = f"JSON 解析失败：{exc}"
        return result
    if isinstance(payload, dict):
        for key in ("messages", "data", "list", "records", "items", "message"):
            if isinstance(payload.get(key), list):
                payload = payload[key]
                break
    if not isinstance(payload, list) or not payload:
        result.error = "JSON 需要是消息数组（形如 [{time, sender, content}, ...]）。"
        return result
    first = payload[0]
    if not isinstance(first, dict):
        result.error = "JSON 数组元素需要是对象。"
        return result
    columns = list(first.keys())
    result.columns = columns
    used_mapping = mapping or detect_mapping(columns)
    result.mapping = used_mapping

    flat_ok = bool(used_mapping.get("time")) and bool(used_mapping.get("content"))
    if not flat_ok or mapping:
        # 先按用户/自动映射处理扁平结构
        msgs, skipped, warnings = _rows_to_messages(payload, used_mapping)
        result.warnings.extend(warnings)
        result.skipped = skipped
        if msgs:
            result.ok = True
            result.messages = msgs
            return result

    # 嵌套结构兜底（NapCat / qq-chat-exporter / OneBot 风格导出）
    result.skipped = 0
    nested, skipped_n = _try_nested(payload)
    if nested:
        result.ok = True
        result.messages = nested
        result.skipped += skipped_n
        result.needs_mapping = False
        result.mapping = {
            "time": "自动识别（嵌套字段）",
            "sender": "自动识别（sender.nickname）",
            "content": "自动识别（elements 文本段）",
        }
        result.warnings.insert(0, "检测到嵌套结构的 JSON（常见于 qq-chat-exporter / NapCat 导出），已自动提取时间、昵称与正文。")
        if skipped_n:
            result.warnings.append(f"有 {skipped_n} 条记录缺少时间或正文，已跳过。")
        return result

    result.needs_mapping = True
    result.preview = _preview(columns, payload)
    result.error = "未能自动识别时间或内容字段，请手动指定字段映射。"
    return result
