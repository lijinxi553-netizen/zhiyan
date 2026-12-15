"""社群问题发现：高频问题、长期未解决的建议、群管理反馈、风险提示。"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime

from .keywords import tokenize
from .lexicons import (
    CONFLICT_MARKERS,
    MANAGE_MARKERS,
    NEGATIVE_WORDS,
    QUESTION_MARKERS,
    SUGGESTION_MARKERS,
    URGE_MARKERS,
)

RESOLVE_MARKERS = {"已经", "已处理", "安排了", "收到", "知道了", "会安排", "下次", "已加", "搞定了", "解决了"}


def _cluster(msgs: list[dict], min_hits: int = 2, top_kw: int = 8) -> list[dict]:
    """按关键词把相似消息聚成一组。"""
    if not msgs:
        return []
    counter: Counter = Counter()
    for m in msgs:
        for tok in set(tokenize(m.get("content") or "")):
            counter[tok] += 1
    candidates = [w for w, c in counter.most_common(top_kw * 2) if c >= min_hits]
    groups: list[dict] = []
    assigned: set[int] = set()
    for kw in candidates:
        idxs = [i for i, m in enumerate(msgs) if i not in assigned and kw in (m.get("content") or "")]
        if len(idxs) < min_hits:
            continue
        assigned.update(idxs)
        groups.append({"kw": kw, "msgs": [msgs[i] for i in idxs]})
        if len(groups) >= top_kw:
            break
    rest = [m for i, m in enumerate(msgs) if i not in assigned]
    if len(rest) >= max(min_hits, 3):
        groups.append({"kw": "", "msgs": rest})
    return groups


def _fmt(msgs: list[dict], n: int = 4) -> list[dict]:
    out = []
    for m in msgs[:n]:
        out.append(
            {
                "id": m.get("id"),
                "anon": m.get("anon_name"),
                "ts": m["ts"].strftime("%m-%d %H:%M") if isinstance(m.get("ts"), datetime) else "",
                "content": (m.get("content") or "")[:110],
            }
        )
    return out


def build_issues(rows: list[dict]) -> dict:
    text_rows = [
        r for r in rows
        if (r.get("msg_type") or "text") == "text" and len((r.get("content") or "").strip()) >= 4
    ]
    questions = [
        r for r in text_rows
        if any(w in (r.get("content") or "") for w in QUESTION_MARKERS)
        and ("?" in (r.get("content") or "") or "？" in (r.get("content") or "")
             or any(w in (r.get("content") or "") for w in ("什么时候", "为什么", "怎么", "有没有", "能不能", "多久")))
    ]
    suggestions = [r for r in text_rows if any(w in (r.get("content") or "") for w in SUGGESTION_MARKERS)]
    manage = [r for r in text_rows if any(w in (r.get("content") or "") for w in MANAGE_MARKERS)]

    # ---- 高频问题 ----
    faq = []
    for g in _cluster(questions, min_hits=2):
        msgs = g["msgs"]
        participants = {m.get("anon_name") for m in msgs}
        is_rest = not g["kw"]
        faq.append(
            {
                "keyword": g["kw"] or "综合提问",
                "is_rest": is_rest,
                "count": len(msgs),
                "participants": len(participants),
                "title": (
                    f"「{g['kw']}」相关问题被问了 {len(msgs)} 次"
                    if not is_rest
                    else f"另有 {len(msgs)} 条零散提问（未形成重复问题）"
                ),
                "examples": _fmt(msgs),
            }
        )
    # 已聚合的具体问题优先展示，零散提问放最后
    faq.sort(key=lambda x: (x["is_rest"], -x["count"]))

    # ---- 长期未解决的建议 ----
    pending = []
    for g in _cluster(suggestions, min_hits=2):
        msgs = g["msgs"]
        days = {m["ts"].strftime("%Y-%m-%d") for m in msgs if isinstance(m.get("ts"), datetime)}
        participants = {m.get("anon_name") for m in msgs}
        first_ts = min((m["ts"] for m in msgs if isinstance(m.get("ts"), datetime)), default=None)
        resolved = False
        if first_ts:
            for r in text_rows:
                if not isinstance(r.get("ts"), datetime) or r["ts"] < first_ts:
                    continue
                if any(w in (r.get("content") or "") for w in RESOLVE_MARKERS):
                    resolved = True
                    break
        pending.append(
            {
                "keyword": g["kw"] or "综合建议",
                "count": len(msgs),
                "participants": len(participants),
                "span_days": len(days),
                "resolved_signal": resolved,
                "title": (
                    f"「{g['kw']}」相关建议出现 {len(msgs)} 次"
                    + ("，群内暂未看到明确回应" if not resolved else "，群内已有回应迹象")
                ),
                "examples": _fmt(msgs),
            }
        )
    pending.sort(key=lambda x: (-x["count"], -x["span_days"]))

    # ---- 群管理反馈 ----
    management = []
    for g in _cluster(manage, min_hits=2):
        msgs = g["msgs"]
        management.append(
            {
                "keyword": g["kw"] or "综合管理问题",
                "count": len(msgs),
                "participants": len({m.get("anon_name") for m in msgs}),
                "title": f"群管理相关反馈 {len(msgs)} 条（关键词：{g['kw'] or '综合'}）",
                "examples": _fmt(msgs),
            }
        )
    management.sort(key=lambda x: -x["count"])

    # ---- 风险 ----
    neg = [r for r in text_rows if (r.get("sentiment") or "") == "negative"]
    conflict = [r for r in text_rows if any(w in (r.get("content") or "") for w in CONFLICT_MARKERS)]
    risks = []
    if neg:
        for g in _cluster(neg, min_hits=2, top_kw=4):
            risks.append(
                {
                    "level": "high" if len(g["msgs"]) >= 5 else "medium",
                    "title": f"「{g['kw'] or '负面情绪'}」存在扩散风险（{len(g['msgs'])} 条负面消息）",
                    "examples": _fmt(g["msgs"], 3),
                }
            )
    if conflict:
        risks.append(
            {
                "level": "medium",
                "title": f"检测到 {len(conflict)} 条带争议/对立色彩的消息",
                "examples": _fmt(conflict, 3),
            }
        )
    urge = [r for r in text_rows if any(w in (r.get("content") or "") for w in URGE_MARKERS)]
    if len(urge) >= 5:
        risks.append(
            {
                "level": "low",
                "title": f"催更情绪累积（{len(urge)} 条），持续无回应可能转为不满",
                "examples": _fmt(urge, 3),
            }
        )

    return {
        "faq": faq[:6],
        "pending": pending[:6],
        "management": management[:5],
        "risks": risks[:5],
        "totals": {
            "questions": len(questions),
            "suggestions": len(suggestions),
            "management": len(manage),
            "negative": len(neg),
            "conflict": len(conflict),
        },
    }


def build_faq_markdown(issues: dict, group_name: str) -> str:
    lines = [f"# {group_name} · 高频问题 FAQ", ""]
    if not issues.get("faq"):
        lines.append("当前数据中没有识别出重复出现的问题。")
        return "\n".join(lines)
    for i, item in enumerate(issues["faq"], 1):
        lines.append(f"## Q{i}. {item['keyword']} 相关问题")
        lines.append(f"出现次数：{item['count']} ｜ 参与成员：{item['participants']} 人")
        lines.append("")
        lines.append("粉丝原始提问（匿名）：")
        for ex in item["examples"]:
            lines.append(f"- {ex['anon']}（{ex['ts']}）：{ex['content']}")
        lines.append("")
        lines.append("**建议回应**：请根据群内实际情况补充官方答复，并在群公告中置顶。")
        lines.append("")
    return "\n".join(lines)
