"""解析器注册与调度：按扩展名/内容自动识别格式，ZIP 自动解包逐个解析并合并。"""
from __future__ import annotations

import io
import zipfile
from pathlib import Path

from .base import ParseResult
from .tabular import parse_csv, parse_excel, parse_json, read_text_auto
from .text_parser import parse_plain_blocks, parse_text

SUPPORTED_EXTS = {".txt", ".csv", ".xlsx", ".xls", ".json", ".log"}
MAX_ZIP_ENTRIES = 60
MAX_ZIP_UNCOMPRESSED = 200 * 1024 * 1024


def detect_format(filename: str, data: bytes) -> str:
    ext = Path(filename or "").suffix.lower()
    if ext in (".txt", ".log"):
        return "txt"
    if ext == ".csv":
        return "csv"
    if ext in (".xlsx", ".xls"):
        return "xlsx"
    if ext == ".json":
        return "json"
    if ext == ".zip":
        return "zip"
    # 无扩展名时按内容猜
    head = data[:8]
    if head.startswith(b"PK\x03\x04"):
        return "zip"
    if head.startswith(b"\xd0\xcf\x11\xe0"):
        return "xlsx"
    text, _ = read_text_auto(data[:4096])
    if text.lstrip().startswith(("{", "[")):
        return "json"
    if ("," in text or "\t" in text) and len(text.splitlines()) > 1:
        first = text.splitlines()[0]
        if first.count(",") >= 2 or first.count("\t") >= 2:
            return "csv"
    return "txt"


def parse_file(filename: str, data: bytes, mapping: dict | None = None) -> ParseResult:
    fmt = detect_format(filename, data)
    if fmt == "zip":
        return parse_zip(filename, data, mapping)
    return parse_bytes(fmt, filename, data, mapping)


def parse_bytes(fmt: str, filename: str, data: bytes, mapping: dict | None = None) -> ParseResult:
    if fmt == "txt":
        text, encoding = read_text_auto(data)
        res = parse_text(text, filename)
        res.encoding = encoding
        if not res.ok:
            alt = parse_plain_blocks(text)
            if alt.ok:
                alt.warnings.append("已使用兜底格式解析（自由文本）。")
                alt.encoding = encoding
                return alt
        return res
    if fmt == "csv":
        return parse_csv(data, mapping)
    if fmt == "xlsx":
        return parse_excel(data, mapping)
    if fmt == "json":
        return parse_json(data, mapping)
    return ParseResult(ok=False, error=f"暂不支持的文件格式：{fmt}")


def parse_zip(filename: str, data: bytes, mapping: dict | None = None) -> ParseResult:
    result = ParseResult(ok=False, fmt="zip")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        result.error = "ZIP 文件损坏或不是有效的压缩包。"
        return result

    entries = [i for i in zf.infolist() if not i.is_dir()]
    if len(entries) > MAX_ZIP_ENTRIES:
        result.error = f"压缩包内文件过多（{len(entries)} 个），最多支持 {MAX_ZIP_ENTRIES} 个。"
        return result
    total_size = sum(i.file_size for i in entries)
    if total_size > MAX_ZIP_UNCOMPRESSED:
        result.error = "压缩包解压后体积过大（超过 200MB），请拆分后再导入。"
        return result

    supported, unsupported = [], []
    for info in entries:
        ext = Path(info.filename).suffix.lower()
        if ext in SUPPORTED_EXTS:
            supported.append(info)
        else:
            unsupported.append(info.filename)

    if not supported:
        result.error = (
            "压缩包内没有找到受支持的聊天记录文件（支持 .txt / .csv / .xlsx / .json）。"
            f"检测到的文件：{', '.join(unsupported[:8]) or '空包'}"
        )
        result.needs_mapping = False
        return result

    all_msgs = []
    file_stats = []
    for info in supported:
        try:
            raw = zf.read(info)
        except Exception as exc:  # noqa: BLE001
            result.warnings.append(f"{info.filename} 读取失败：{exc}")
            continue
        sub = parse_bytes(detect_format(info.filename, raw), info.filename, raw, mapping)
        stat = {
            "file": info.filename,
            "ok": sub.ok,
            "messages": len(sub.messages),
            "skipped": sub.skipped,
            "format": sub.fmt,
            "error": sub.error,
        }
        file_stats.append(stat)
        if sub.ok:
            all_msgs.extend(sub.messages)
            result.warnings.extend([f"{info.filename}: {w}" for w in sub.warnings])
        elif sub.needs_mapping:
            # 单个文件需要映射 → 让整体进入映射流程
            result.needs_mapping = True
            result.columns = sub.columns
            result.preview = sub.preview
            result.mapping = sub.mapping
            result.error = f"压缩包内「{info.filename}」需要手动指定字段映射：{sub.error}"
            result.file_stats = file_stats
            return result
        else:
            result.warnings.append(f"{info.filename} 跳过：{sub.error}")

    result.file_stats = file_stats
    if unsupported:
        result.warnings.append(
            f"已忽略 {len(unsupported)} 个不支持的文件：{', '.join(unsupported[:5])}"
        )
    if not all_msgs:
        result.error = "压缩包内所有聊天记录文件都未能解析出消息。"
        return result

    all_msgs.sort(key=lambda m: (m.ts is None, m.ts))
    result.ok = True
    result.messages = all_msgs
    result.skipped = sum(s["skipped"] for s in file_stats)
    return result
