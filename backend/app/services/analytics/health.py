"""社群健康度：多维度打分 + 通俗解释。数据不足时不编造分数。"""
from __future__ import annotations

import math
from collections import Counter, defaultdict
from datetime import datetime, timedelta

from ..analytics.lexicons import STOPWORDS
from .keywords import tokenize

WEIGHTS = {
    "activity": 0.25,      # 消息活跃度
    "participants": 0.25,  # 参与成员广度
    "continuity": 0.20,    # 讨论持续性
    "diversity": 0.15,     # 话题多样性
    "interaction": 0.15,   # 群体互动
}
LABELS = {
    "activity": "消息活跃度",
    "participants": "参与广度",
    "continuity": "讨论持续性",
    "diversity": "话题多样性",
    "interaction": "成员互动度",
}


def _clamp(v: float) -> float:
    return max(0.0, min(100.0, v))


def build_health(rows: list[dict], member_count: int, min_messages: int = 20) -> dict:
    if len(rows) < min_messages:
        return {
            "available": False,
            "reason": f"当前仅有 {len(rows)} 条消息，样本太少（至少需要 {min_messages} 条）才能给出可信的健康度，因此不做估算。请导入更长时间范围的聊天记录。",
            "scores": [],
            "score": None,
        }

    stamps = [r["ts"] for r in rows if isinstance(r.get("ts"), datetime)]
    if not stamps:
        return {"available": False, "reason": "消息时间缺失，无法计算健康度。", "scores": [], "score": None}
    start, end = min(stamps), max(stamps)
    span_days = max((end.date() - start.date()).days + 1, 1)

    # 1) 活跃度：日均消息量，120 条/天视为满分基线
    per_day = len(rows) / span_days
    activity = _clamp(per_day / 120 * 100)

    # 2) 参与广度：日均活跃成员数 / 总成员数，双因子
    day_members: dict[str, set[str]] = defaultdict(set)
    for r in rows:
        if isinstance(r.get("ts"), datetime):
            day_members[r["ts"].strftime("%Y-%m-%d")].add(r.get("anon_name") or "")
    avg_daily_active = sum(len(s) for s in day_members.values()) / max(len(day_members), 1)
    unique_active = len({r.get("anon_name") for r in rows})
    breadth = unique_active / max(member_count or unique_active, 1)
    participants = _clamp((avg_daily_active / 12 * 100) * 0.6 + breadth * 100 * 0.4)

    # 3) 持续性：有实质讨论的天数占比
    active_days = sum(1 for s in day_members.values() if len(s) >= 2)
    continuity = _clamp(active_days / span_days * 100)

    # 4) 多样性：话题词分布熵
    counter: Counter = Counter()
    for r in rows:
        if (r.get("msg_type") or "text") != "text":
            continue
        for tok in set(tokenize(r.get("content") or "")):
            if tok not in STOPWORDS:
                counter[tok] += 1
    total_tok = sum(counter.values())
    if total_tok > 0:
        entropy = -sum((c / total_tok) * math.log(c / total_tok) for c in counter.values() if c > 0)
        max_entropy = math.log(max(len(counter), 2))
        diversity = _clamp(entropy / max_entropy * 100 * 1.25)
    else:
        diversity = 0.0

    # 5) 互动度：与上一句不同发言人且间隔 <=5 分钟的比例
    ordered = sorted(rows, key=lambda r: r["ts"]) if all(isinstance(r.get("ts"), datetime) for r in rows) else rows
    replies = 0
    checked = 0
    prev = None
    for r in ordered:
        if not isinstance(r.get("ts"), datetime):
            continue
        if prev is not None:
            checked += 1
            gap = (r["ts"] - prev["ts"]).total_seconds()
            if prev.get("anon_name") != r.get("anon_name") and 0 <= gap <= 300:
                replies += 1
        prev = r
    interaction = _clamp(replies / max(checked, 1) * 100 * 1.6)

    scores = [
        {"key": k, "label": LABELS[k], "score": round(v, 1), "weight": WEIGHTS[k]}
        for k, v in (
            ("activity", activity),
            ("participants", participants),
            ("continuity", continuity),
            ("diversity", diversity),
            ("interaction", interaction),
        )
    ]
    score = round(sum(s["score"] * WEIGHTS[s["key"]] for s in scores), 1)

    if score >= 78:
        grade, grade_label, color = "A", "活跃健康", "#16a34a"
    elif score >= 62:
        grade, grade_label, color = "B", "状态良好", "#0ea5e9"
    elif score >= 46:
        grade, grade_label, color = "C", "一般运行", "#f59e0b"
    elif score >= 30:
        grade, grade_label, color = "D", "偏冷清", "#f97316"
    else:
        grade, grade_label, color = "E", "接近沉寂", "#dc2626"

    weak = sorted(scores, key=lambda s: s["score"])[:2]
    strong = sorted(scores, key=lambda s: -s["score"])[:2]
    explanation = (
        f"近 {span_days} 天共 {len(rows)} 条消息，日均 {per_day:.1f} 条，"
        f"日均活跃成员约 {avg_daily_active:.1f} 人（累计 {unique_active} 人发言）。"
        f"表现最好的是「{strong[0]['label']}」（{strong[0]['score']}分），"
        f"相对薄弱的是「{weak[0]['label']}」（{weak[0]['score']}分）与「{weak[1]['label']}」（{weak[1]['score']}分）。"
    )
    advice = {
        "activity": "群内日均消息量偏低，可以用「固定话题日」或轻量打卡活动带动讨论。",
        "participants": "发言集中在小部分人手里，可以在群里点名邀请潜水成员参与。",
        "continuity": "讨论存在明显的断层，建议保持稳定的更新与群内分享节奏。",
        "diversity": "大家反复聊的话题比较单一，可以主动抛出新话题拓宽讨论面。",
        "interaction": "成员之间更多是各自表态，缺少互相回应，可以多用提问式发言。",
    }
    return {
        "available": True,
        "score": score,
        "grade": grade,
        "grade_label": grade_label,
        "color": color,
        "scores": scores,
        "explanation": explanation,
        "suggestions": [advice[w["key"]] for w in weak],
        "meta": {
            "days": span_days,
            "messages": len(rows),
            "per_day": round(per_day, 1),
            "avg_daily_active": round(avg_daily_active, 1),
            "unique_active": unique_active,
            "member_count": member_count,
            "active_days": active_days,
        },
        "period": {"start": start.isoformat(), "end": end.isoformat()},
    }
