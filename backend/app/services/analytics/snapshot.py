"""基础数据快照：不依赖分析结果也能立刻展示的统计视图。"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...models import Analysis, Group, ImportLog, Member, Message
from .keywords import word_cloud
from .lexicons import NEED_CATEGORIES

WEEKDAY_LABELS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def load_rows(db: Session, group_id: int, days: int = 0) -> list[dict]:
    """取出分析所需的消息字典列表。days=0 表示全部。"""
    stmt = select(
        Message.id,
        Message.anon_name,
        Message.ts,
        Message.content,
        Message.sentiment,
        Message.sentiment_score,
        Message.msg_type,
    ).where(Message.group_id == group_id)
    if days and days > 0:
        since = datetime.now() - timedelta(days=days)
        stmt = stmt.where(Message.ts >= since)
    stmt = stmt.order_by(Message.ts.asc())
    rows = []
    for r in db.execute(stmt):
        rows.append(
            {
                "id": r[0],
                "anon_name": r[1],
                "ts": r[2],
                "content": r[3],
                "sentiment": r[4],
                "sentiment_score": r[5],
                "msg_type": r[6],
            }
        )
    return rows


def compute_snapshot(db: Session, group: Group, days: int = 0) -> dict:
    rows = load_rows(db, group.id, days)
    if not rows:
        return {
            "available": False,
            "reason": "该社群还没有导入任何聊天记录。请先导入 QQ 群聊记录，或加载演示数据。",
            "group": {"id": group.id, "name": group.name},
            "days": days,
        }

    stamps = [r["ts"] for r in rows if isinstance(r["ts"], datetime)]
    start, end = min(stamps), max(stamps)
    span = max((end.date() - start.date()).days + 1, 1)

    text_rows = [r for r in rows if (r.get("msg_type") or "text") == "text"]

    daily_map: dict[str, dict] = defaultdict(lambda: {"count": 0, "members": set(), "positive": 0, "negative": 0, "constructive": 0})
    hourly = Counter()
    weekday_hour: Counter = Counter()
    type_counter = Counter()
    member_counter = Counter()
    for r in rows:
        ts = r["ts"]
        if not isinstance(ts, datetime):
            continue
        key = ts.strftime("%Y-%m-%d")
        d = daily_map[key]
        d["count"] += 1
        d["members"].add(r["anon_name"])
        s = r.get("sentiment") or "neutral"
        if s in ("positive", "negative", "constructive"):
            d[s] += 1
        hourly[ts.hour] += 1
        weekday_hour[(ts.weekday(), ts.hour)] += 1
        type_counter[r.get("msg_type") or "text"] += 1
        member_counter[r["anon_name"]] += 1

    daily = [
        {
            "date": k,
            "label": k[5:],
            "count": v["count"],
            "members": len(v["members"]),
            "positive": v["positive"],
            "constructive": v["constructive"],
            "negative": v["negative"],
        }
        for k, v in sorted(daily_map.items())
    ]

    last7 = sum(d["count"] for d in daily[-7:])
    prev7 = sum(d["count"] for d in daily[-14:-7])
    wow = round((last7 - prev7) / prev7 * 100, 1) if prev7 else None

    member_count = db.scalar(select(func.count(Member.id)).where(Member.group_id == group.id)) or 0
    top_members = []
    for r in db.execute(
        select(Member.anon_name, Member.display_name, Member.msg_count)
        .where(Member.group_id == group.id)
        .order_by(Member.msg_count.desc())
        .limit(8)
    ):
        top_members.append({"anon": r[0], "display": r[1], "count": r[2]})

    words = word_cloud([r["content"] for r in text_rows], top_k=60)
    keywords = word_cloud([r["content"] for r in text_rows], top_k=14)

    dup = db.scalar(
        select(func.count(Message.id)).where(Message.group_id == group.id, Message.is_duplicate.is_(True))
    ) or 0
    imports = []
    for r in db.scalars(
        select(ImportLog).where(ImportLog.group_id == group.id).order_by(ImportLog.created_at.desc()).limit(5)
    ):
        imports.append(
            {
                "id": r.id,
                "filename": r.filename,
                "format": r.file_format,
                "imported": r.imported_rows,
                "skipped": r.skipped_rows,
                "duplicate": r.duplicate_rows,
                "status": r.status,
                "created_at": r.created_at.strftime("%Y-%m-%d %H:%M"),
            }
        )

    latest_analysis = db.scalars(
        select(Analysis).where(Analysis.group_id == group.id).order_by(Analysis.id.desc()).limit(1)
    ).first()

    need_hint = []
    for key, cat in NEED_CATEGORIES.items():
        hits = sum(1 for r in text_rows if any(w in (r["content"] or "") for w in cat["words"]))
        need_hint.append({"key": key, "label": cat["label"], "hits": hits})

    return {
        "available": True,
        "group": {
            "id": group.id,
            "name": group.name,
            "platform": group.platform,
            "is_demo": group.is_demo,
            "description": group.description,
        },
        "days": days,
        "range": {"start": start.strftime("%Y-%m-%d"), "end": end.strftime("%Y-%m-%d"), "days": span},
        "stats": {
            "msg_count": len(rows),
            "member_count": member_count,
            "active_members": len(member_counter),
            "day_count": span,
            "per_day": round(len(rows) / span, 1),
            "last7": last7,
            "prev7": prev7,
            "wow": wow,
            "peak_hour": max(hourly.items(), key=lambda x: x[1])[0] if hourly else 0,
            "avg_len": round(sum(len(r["content"] or "") for r in text_rows) / max(len(text_rows), 1), 1),
            "duplicate": dup,
            "dup_rate": round(dup / max(len(rows), 1) * 100, 2),
        },
        "daily": daily,
        "hourly": [{"hour": h, "count": hourly.get(h, 0)} for h in range(24)],
        "heatmap": [
            {"weekday": w, "label": WEEKDAY_LABELS[w], "hour": h, "value": weekday_hour.get((w, h), 0)}
            for w in range(7)
            for h in range(24)
        ],
        "msg_types": [{"key": k, "count": c} for k, c in type_counter.most_common()],
        "top_members": top_members,
        "wordcloud": words,
        "keywords": keywords,
        "need_hint": need_hint,
        "imports": imports,
        "latest_analysis": (
            {
                "id": latest_analysis.id,
                "status": latest_analysis.status,
                "mode": latest_analysis.mode,
                "depth": latest_analysis.depth,
                "created_at": latest_analysis.created_at.strftime("%Y-%m-%d %H:%M"),
                "progress": latest_analysis.progress,
            }
            if latest_analysis
            else None
        ),
    }
