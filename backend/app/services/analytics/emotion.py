"""粉丝情绪洞察：词典法 + 语境规则，区分「建设性批评」与「明显不满」。"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import datetime

from .lexicons import (
    CONFLICT_MARKERS,
    INTENSIFIERS,
    NEGATIVE_WORDS,
    POSITIVE_WORDS,
    QUESTION_MARKERS,
    SUGGESTION_MARKERS,
    URGE_MARKERS,
)

LABELS = {
    "positive": "正面反馈",
    "neutral": "中性讨论",
    "constructive": "建设性批评",
    "negative": "明显不满",
}

_NEGATION = re.compile(r"(不|没|别|无|未)(太|很|怎么)?$")
_LAUGH = re.compile(r"(哈{2,}|hhh+|233+|awsl|xswl|草)")


def classify(text: str) -> dict:
    """对单条消息做情绪判定，返回 {label, score, pos, neg, signals}. 纯算法，可解释。"""
    t = (text or "").strip()
    if not t:
        return {"label": "neutral", "score": 0.0, "pos": 0, "neg": 0, "signals": []}
    pos = neg = 0
    signals: list[str] = []
    for w in POSITIVE_WORDS:
        if w in t:
            pos += 1
            if len(signals) < 4:
                signals.append(f"+{w}")
    for w in NEGATIVE_WORDS:
        if w in t:
            idx = t.find(w)
            neg += 1
            if len(signals) < 4:
                signals.append(f"-{w}")
            if idx > 0 and _NEGATION.search(t[max(0, idx - 2):idx]):
                neg -= 1  # 「不太差」类否定
    if _LAUGH.search(t):
        pos += 1
    for w in INTENSIFIERS:
        if w + "" in t and (pos or neg):
            pos = int(pos * 1.1) if pos else pos
            neg = int(neg * 1.1) if neg else neg
            break

    has_suggestion = any(w in t for w in SUGGESTION_MARKERS)
    has_urge = any(w in t for w in URGE_MARKERS)
    has_question = any(w in t for w in QUESTION_MARKERS)

    score = float(pos - neg)
    if has_suggestion and neg <= pos:
        label = "constructive"
    elif neg > pos:
        label = "negative"
    elif pos > neg:
        label = "positive"
    else:
        label = "neutral"
    if has_urge and label == "neutral":
        label = "constructive"
        signals.append("催更")
    if has_question and label == "neutral" and len(t) > 10:
        signals.append("提问")
    return {"label": label, "score": round(score, 2), "pos": pos, "neg": neg, "signals": signals[:6]}


def aggregate(rows: list[dict]) -> dict:
    """整体情绪分布 + 时间趋势 + 代表性证据。"""
    if not rows:
        return {
            "available": False,
            "reason": "尚无消息数据，导入群聊后即可生成情绪洞察。",
            "distribution": [], "trend": [], "samples": {}, "summary": "",
        }
    counts = Counter(r.get("sentiment") or "neutral" for r in rows)
    total = sum(counts.values()) or 1
    distribution = [
        {
            "key": k,
            "label": LABELS[k],
            "count": counts.get(k, 0),
            "ratio": round(counts.get(k, 0) / total * 100, 1),
        }
        for k in ("positive", "neutral", "constructive", "negative")
    ]

    # 逐日趋势
    by_day: dict[str, Counter] = defaultdict(Counter)
    for r in rows:
        ts = r.get("ts")
        if not isinstance(ts, datetime):
            continue
        key = ts.strftime("%m-%d")
        by_day[key][r.get("sentiment") or "neutral"] += 1
    trend = []
    for day in sorted(by_day.keys()):
        c = by_day[day]
        tot = sum(c.values()) or 1
        trend.append(
            {
                "date": day,
                "positive": c.get("positive", 0),
                "neutral": c.get("neutral", 0),
                "constructive": c.get("constructive", 0),
                "negative": c.get("negative", 0),
                "positive_ratio": round(c.get("positive", 0) / tot * 100, 1),
                "negative_ratio": round((c.get("negative", 0) + c.get("constructive", 0)) / tot * 100, 1),
                "total": tot,
            }
        )

    def _pick(label: str, n: int = 4) -> list[dict]:
        pool = [r for r in rows if (r.get("sentiment") or "neutral") == label and len(r.get("content", "")) >= 6]
        pool.sort(key=lambda r: (-abs(float(r.get("sentiment_score") or 0)), -len(r.get("content", ""))))
        return [
            {
                "id": r.get("id"),
                "anon": r.get("anon_name"),
                "ts": r["ts"].strftime("%m-%d %H:%M") if isinstance(r.get("ts"), datetime) else "",
                "content": (r.get("content") or "")[:110],
                "signals": classify(r.get("content") or "")["signals"],
            }
            for r in pool[:n]
        ]

    pos_ratio = counts.get("positive", 0) / total * 100
    neg_ratio = counts.get("negative", 0) / total * 100
    con_ratio = counts.get("constructive", 0) / total * 100
    if pos_ratio >= 45:
        mood = "整体情绪偏积极，粉丝表达欲与好感度都不错。"
    elif neg_ratio >= 15:
        mood = "群内存在较集中的不满情绪，建议优先查看下方负面证据。"
    elif con_ratio >= 18:
        mood = "群内讨论以建议和期待为主，情绪平稳，是采纳反馈的好时机。"
    else:
        mood = "情绪以中性讨论为主，没有明显情绪极值。"
    summary = (
        f"正面反馈占 {pos_ratio:.1f}%，中性讨论占 "
        f"{counts.get('neutral', 0) / total * 100:.1f}%，建设性批评占 {con_ratio:.1f}%，"
        f"明显不满占 {neg_ratio:.1f}%。{mood}"
    )

    # 争议信号
    conflict_hits = [r for r in rows if any(w in (r.get("content") or "") for w in CONFLICT_MARKERS)]
    controversy = {
        "conflict_messages": len(conflict_hits),
        "ratio": round(len(conflict_hits) / total * 100, 1),
        "examples": [
            {
                "anon": r.get("anon_name"),
                "ts": r["ts"].strftime("%m-%d %H:%M") if isinstance(r.get("ts"), datetime) else "",
                "content": (r.get("content") or "")[:110],
            }
            for r in conflict_hits[:4]
        ],
    }

    return {
        "available": True,
        "distribution": distribution,
        "trend": trend,
        "samples": {
            "positive": _pick("positive"),
            "negative": _pick("negative"),
            "constructive": _pick("constructive"),
        },
        "controversy": controversy,
        "summary": summary,
        "totals": {
            "positive": counts.get("positive", 0),
            "neutral": counts.get("neutral", 0),
            "constructive": counts.get("constructive", 0),
            "negative": counts.get("negative", 0),
        },
    }
