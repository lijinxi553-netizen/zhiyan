"""热点话题识别：关键词聚类 + 热度/趋势/情绪倾向/代表性观点。"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime

from .keywords import keyword_docs
from .lexicons import STOPWORDS

SENTIMENT_LABEL = {
    "positive": "正面",
    "neutral": "中性",
    "constructive": "建议",
    "negative": "负面",
}


def _jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def build_topics(rows: list[dict], max_topics: int = 8, min_messages: int = 2) -> list[dict]:
    text_rows = [
        r for r in rows
        if (r.get("msg_type") or "text") == "text" and len((r.get("content") or "").strip()) >= 4
    ]
    if len(text_rows) < 3:
        return []
    contents = [r.get("content") or "" for r in text_rows]
    words, index = keyword_docs(contents, top_k=36)

    # ---- 聚类：关键词共享大量消息时合并为同一话题 ----
    clusters: list[dict] = []
    for w in words:
        if w["doc_count"] < min_messages:
            continue
        docs = index.get(w["word"], set())
        merged = False
        for cl in clusters:
            sim = _jaccard(docs, cl["docs"])
            if sim >= 0.55 or (sim >= 0.42 and w["word"] in cl["word"]):
                cl["aliases"].append(w["word"])
                cl["docs"] |= docs
                merged = True
                break
        if not merged:
            clusters.append({"word": w["word"], "aliases": [w["word"]], "docs": set(docs), "score": w["score"]})

    clusters.sort(key=lambda c: -len(c["docs"]))
    clusters = clusters[:max_topics]

    stamps = [r["ts"] for r in rows if isinstance(r.get("ts"), datetime)]
    mid = None
    if stamps:
        start, end = min(stamps), max(stamps)
        mid = start + (end - start) / 2

    topics: list[dict] = []
    for cl in clusters:
        idxs = sorted(cl["docs"])
        msgs = [text_rows[i] for i in idxs]
        if len(msgs) < min_messages:
            continue
        participants = {m.get("anon_name") for m in msgs}
        sentiments = Counter(m.get("sentiment") or "neutral" for m in msgs)
        dominant = sentiments.most_common(1)[0][0]

        # 热度趋势：前后半段对比
        trend_label, trend_pct = "平稳", 0.0
        if mid is not None and len(msgs) >= 4:
            first = sum(1 for m in msgs if m["ts"] < mid)
            second = len(msgs) - first
            if first > 0:
                trend_pct = round((second - first) / first * 100, 1)
                if trend_pct >= 30:
                    trend_label = "升温"
                elif trend_pct <= -30:
                    trend_label = "降温"

        # 逐日热度
        by_day = Counter()
        for m in msgs:
            if isinstance(m.get("ts"), datetime):
                by_day[m["ts"].strftime("%m-%d")] += 1

        # 代表观点：按「有情绪 + 信息量」排序
        def _rank(m):
            label = m.get("sentiment") or "neutral"
            bonus = 2 if label in ("positive", "negative", "constructive") else 1
            return -(bonus * 10 + min(len(m.get("content") or ""), 80) / 20)

        views = []
        used_anon = set()
        for m in sorted(msgs, key=_rank):
            if len(views) >= 3:
                break
            if m.get("anon_name") in used_anon:
                continue
            used_anon.add(m.get("anon_name"))
            views.append(
                {
                    "id": m.get("id"),
                    "anon": m.get("anon_name"),
                    "ts": m["ts"].strftime("%m-%d %H:%M") if isinstance(m.get("ts"), datetime) else "",
                    "content": (m.get("content") or "")[:110],
                    "sentiment": SENTIMENT_LABEL.get(m.get("sentiment") or "neutral", "中性"),
                }
            )

        heat = len(msgs) * 1.0 + len(participants) * 1.6 + (10 if trend_label == "升温" else 0)
        topics.append(
            {
                "name": cl["word"],
                "aliases": [a for a in dict.fromkeys(cl["aliases"]) if a != cl["word"]][:4],
                "count": len(msgs),
                "participants": len(participants),
                "heat": round(heat, 1),
                "trend": trend_label,
                "trend_pct": trend_pct,
                "sentiment": SENTIMENT_LABEL.get(dominant, "中性"),
                "sentiment_dist": {SENTIMENT_LABEL[k]: v for k, v in sentiments.items()},
                "daily": [{"date": d, "count": c} for d, c in sorted(by_day.items())],
                "views": views,
                "message_ids": [m.get("id") for m in msgs[:60]],
            }
        )

    topics.sort(key=lambda t: -t["heat"])
    return topics
