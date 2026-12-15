"""导入落库：清洗 → 去重 → 匿名化 → 情绪标注 → 统计更新。"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Group, ImportLog, Member, Message
from .analytics.emotion import classify
from .parsers.base import ParseResult, mask_name, name_hash

MAX_FUTURE_DAYS = 1
MIN_YEAR = 2005


def _norm_content(text: str) -> str:
    t = re.sub(r"[\u200b\ufeff]", "", text or "")
    t = re.sub(r"[ \t]+", " ", t)
    return t.strip()


def _content_key(text: str) -> str:
    return hashlib.md5(_norm_content(text).lower().encode("utf-8")).hexdigest()[:16]


def preprocess(parsed: ParseResult) -> tuple[list[dict], dict]:
    """清洗与去重（导入前预览与正式导入共用）。"""
    now = datetime.now()
    min_dt = datetime(MIN_YEAR, 1, 1)
    max_dt = now + timedelta(days=MAX_FUTURE_DAYS)

    dropped = Counter()
    seen: set[tuple] = set()
    cleaned: list[dict] = []

    for m in parsed.messages:
        content = _norm_content(m.content)
        if not content:
            dropped["empty"] += 1
            continue
        if m.ts is None:
            dropped["no_time"] += 1
            continue
        if m.ts < min_dt or m.ts > max_dt:
            dropped["bad_time"] += 1
            continue
        if len(content) > 4000:
            content = content[:4000]
        key = (m.ts.strftime("%Y-%m-%d %H:%M"), m.sender, _content_key(content))
        if key in seen:
            dropped["duplicate"] += 1
            continue
        seen.add(key)
        cleaned.append(
            {
                "ts": m.ts,
                "sender": m.sender,
                "content": content,
                "msg_type": m.msg_type,
            }
        )

    cleaned.sort(key=lambda r: r["ts"])
    info = {
        "total": len(parsed.messages),
        "cleaned": len(cleaned),
        "dropped": dict(dropped),
        "parse_skipped": parsed.skipped,
    }
    return cleaned, info


def apply_import(
    db: Session,
    group: Group,
    parsed: ParseResult,
    *,
    filename: str,
    stored_path: str = "",
    mapping: dict | None = None,
) -> dict:
    cleaned, info = preprocess(parsed)
    if not cleaned:
        log = ImportLog(
            group_id=group.id,
            filename=filename,
            file_format=parsed.fmt,
            stored_path=stored_path,
            status="failed",
            total_rows=info["total"],
            imported_rows=0,
            skipped_rows=info["total"],
            duplicate_rows=info["dropped"].get("duplicate", 0),
            mapping_json=json.dumps(mapping or parsed.mapping, ensure_ascii=False),
            warnings_json=json.dumps(parsed.warnings, ensure_ascii=False),
            error="清洗后没有可入库的有效消息。",
        )
        db.add(log)
        db.commit()
        raise ValueError("清洗后没有可入库的有效消息。请检查文件内容或字段映射。")

    # ---- 成员映射（按 name_hash 复用，保证多次导入同一人不会被拆成两人）----
    existing_members = {
        m.name_hash: m
        for m in db.scalars(select(Member).where(Member.group_id == group.id)).all()
    }
    next_idx = len(existing_members) + 1
    member_cache: dict[str, Member] = {}
    new_members: list[Member] = []

    # ---- 跨批次去重 ----
    ts_min = min(r["ts"] for r in cleaned)
    ts_max = max(r["ts"] for r in cleaned)
    existing_keys: set[tuple] = set()
    for row in db.execute(
        select(Message.ts, Message.anon_name, Message.content).where(
            Message.group_id == group.id, Message.ts >= ts_min, Message.ts <= ts_max
        )
    ):
        existing_keys.add((row[0].strftime("%Y-%m-%d %H:%M"), row[1], _content_key(row[2])))

    inserted: list[Message] = []
    dup_cross = 0
    member_msg_count: Counter = Counter()
    member_char_count: Counter = Counter()
    member_first: dict[str, datetime] = {}
    member_last: dict[str, datetime] = {}

    for row in cleaned:
        h = name_hash(row["sender"])
        member = member_cache.get(h) or existing_members.get(h)
        if member is None:
            member = Member(
                group_id=group.id,
                anon_name=f"成员{next_idx:03d}",
                display_name=mask_name(row["sender"]),
                name_hash=h,
            )
            next_idx += 1
            new_members.append(member)
            db.add(member)
            db.flush()
        member_cache[h] = member

        key = (row["ts"].strftime("%Y-%m-%d %H:%M"), member.anon_name, _content_key(row["content"]))
        if key in existing_keys:
            dup_cross += 1
            continue
        existing_keys.add(key)

        sent = classify(row["content"])
        msg = Message(
            group_id=group.id,
            member_id=member.id,
            anon_name=member.anon_name,
            ts=row["ts"],
            content=row["content"],
            msg_type=row["msg_type"],
            sentiment=sent["label"],
            sentiment_score=sent["score"],
            char_len=len(row["content"]),
            hour=row["ts"].hour,
            weekday=row["ts"].weekday(),
            is_duplicate=False,
        )
        inserted.append(msg)
        member_msg_count[member.anon_name] += 1
        member_char_count[member.anon_name] += 1
        member_first[member.anon_name] = min(member_first.get(member.anon_name, row["ts"]), row["ts"])
        member_last[member.anon_name] = max(member_last.get(member.anon_name, row["ts"]), row["ts"])

    if not inserted:
        db.rollback()
        return {
            'import_id': None, 'group_id': group.id, 'imported': 0,
            'skipped': info['total'], 'duplicate': dup_cross + info['dropped'].get('duplicate', 0),
            'members': len(member_cache), 'days': max((ts_max.date()-ts_min.date()).days+1, 1),
            'range': {'start': ts_min.strftime('%Y-%m-%d'), 'end': ts_max.strftime('%Y-%m-%d')},
            'message': '这些聊天记录已导入，已自动跳过重复消息，没有重复计数。',
            'warnings': list(parsed.warnings), 'format': parsed.fmt,
            'file_stats': parsed.file_stats, 'mapping': mapping or parsed.mapping or {},
        }

    db.bulk_save_objects(inserted)
    db.flush()

    # ---- 成员统计 ----
    anon_to_member = {m.anon_name: m for m in member_cache.values()}
    for anon, cnt in member_msg_count.items():
        m = anon_to_member[anon]
        m.msg_count = (m.msg_count or 0) + cnt
        m.char_count = (m.char_count or 0) + member_char_count[anon]
        m.first_at = min([d for d in [m.first_at, member_first.get(anon)] if d], default=None)
        m.last_at = max([d for d in [m.last_at, member_last.get(anon)] if d], default=None)
    for m in new_members:
        if not m.first_at:
            m.first_at = member_first.get(m.anon_name)
        if not m.last_at:
            m.last_at = member_last.get(m.anon_name)

    # ---- 群体统计 ----
    total_msgs = db.scalar(select(func.count(Message.id)).where(Message.group_id == group.id)) or 0
    total_members = db.scalar(select(func.count(Member.id)).where(Member.group_id == group.id)) or 0
    first_at = db.scalar(select(func.min(Message.ts)).where(Message.group_id == group.id))
    last_at = db.scalar(select(func.max(Message.ts)).where(Message.group_id == group.id))
    group.msg_count = total_msgs
    group.member_count = total_members
    group.first_msg_at = first_at
    group.last_msg_at = last_at
    group.day_count = (
        max((last_at.date() - first_at.date()).days + 1, 1) if first_at and last_at else 0
    )

    # 核心成员标记（发言量前 20% 且 >=5 条）
    core_threshold = max(int(total_msgs * 0.02), 5)
    for m in db.scalars(select(Member).where(Member.group_id == group.id)).all():
        m.is_core = (m.msg_count or 0) >= core_threshold

    log = ImportLog(
        group_id=group.id,
        filename=filename,
        file_format=parsed.fmt,
        stored_path=stored_path,
        status="success" if dup_cross == 0 else "partial",
        total_rows=info["total"],
        imported_rows=len(inserted),
        skipped_rows=info["total"] - len(inserted),
        duplicate_rows=dup_cross + info["dropped"].get("duplicate", 0),
        member_count=len({m.anon_name for m in inserted}),
        day_count=(
            (max(r["ts"] for r in cleaned).date() - min(r["ts"] for r in cleaned).date()).days + 1
        ),
        mapping_json=json.dumps(mapping or parsed.mapping or {}, ensure_ascii=False),
        warnings_json=json.dumps(parsed.warnings, ensure_ascii=False),
        error="",
    )
    db.add(log)
    db.commit()

    warnings = list(parsed.warnings)
    if dup_cross:
        warnings.append(f"有 {dup_cross} 条消息与已有记录重复，已自动跳过（不会重复计数）。")
    if info["dropped"].get("empty"):
        warnings.append(f"跳过 {info['dropped']['empty']} 条空消息。")
    if info["dropped"].get("bad_time"):
        warnings.append(f"跳过 {info['dropped']['bad_time']} 条时间异常的消息（早于 2005 年或晚于今天）。")

    return {
        "import_id": log.id,
        "group_id": group.id,
        "imported": len(inserted),
        "skipped": info["total"] - len(inserted),
        "duplicate": dup_cross + info["dropped"].get("duplicate", 0),
        "members": len({m.anon_name for m in inserted}),
        "days": log.day_count,
        "range": {
            "start": min(r["ts"] for r in cleaned).strftime("%Y-%m-%d"),
            "end": max(r["ts"] for r in cleaned).strftime("%Y-%m-%d"),
        },
        "message": (
            f"成功导入 {len(inserted):,} 条消息，识别到 {log.member_count} 位发言成员，"
            f"覆盖 {log.day_count} 天。"
        ),
        "warnings": warnings,
        "format": parsed.fmt,
        "file_stats": parsed.file_stats,
        "mapping": mapping or parsed.mapping or {},
    }
