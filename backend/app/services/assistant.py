"""AI 群主助手：基于已导入数据的检索增强问答。绝不凭空生成聊天内容。"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from ..models import Group
from .analytics import (
    aggregate_emotion,
    build_health,
    build_needs,
    build_topics,
    compute_snapshot,
    load_rows,
)
from .analytics.keywords import tokenize
from .analytics.lexicons import (
    CONFLICT_MARKERS,
    LIVE_MARKERS,
    MERCH_MARKERS,
    NEGATIVE_WORDS,
    URGE_MARKERS,
)
from .llm import LLMError, chat
from .report_builder import latest_result

INTENT_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("inactive", ("为什么少", "冷清", "不活跃", "没人说话", "安静", "活跃度下降", "讨论少了", "没什么人")),
    ("live", ("直播", "开播", "连麦")),
    ("video", ("选题", "下一期", "做什么视频", "拍什么", "内容建议", "视频灵感", "做什么内容")),
    ("controversy", ("争议", "吵", "不满", "负面", "翻车", "骂", "对立")),
    ("merch", ("周边", "谷子", "立牌", "徽章")),
    ("needs", ("需求", "希望", "想要", "期待", "催更", "建议我")),
    ("emotion", ("情绪", "评价", "怎么看", "反馈", "满意", "喜欢我", "口碑")),
    ("topics", ("聊什么", "话题", "在讨论", "热点", "关心什么")),
    ("action", ("怎么做", "怎么办", "建议", "如何改善", "运营")),
    ("summary", ("总结", "概括", "概览", "整体", "最近怎么样", "情况")),
]

INTENT_LABEL = {
    "summary": "群聊总结",
    "emotion": "粉丝评价与情绪",
    "needs": "粉丝需求",
    "topics": "热点话题",
    "video": "内容选题",
    "live": "直播相关",
    "merch": "周边相关",
    "inactive": "活跃度诊断",
    "controversy": "争议与风险",
    "action": "运营建议",
    "general": "综合问答",
}


def detect_intent(question: str) -> str:
    q = question or ""
    best, best_hits = "general", 0
    for intent, words in INTENT_RULES:
        hits = sum(1 for w in words if w in q)
        if hits > best_hits:
            best, best_hits = intent, hits
    return best


def retrieve(rows: list[dict], question: str, limit: int = 12) -> list[dict]:
    tokens = [t for t in tokenize(question) if len(t) >= 2]
    if not tokens:
        tokens = [question.strip()] if len(question.strip()) >= 2 else []
    scored = []
    for r in rows:
        if (r.get("msg_type") or "text") != "text":
            continue
        content = r.get("content") or ""
        score = 0
        for t in tokens:
            if t and t in content:
                score += 3
        if not score:
            continue
        ts = r.get("ts")
        if isinstance(ts, datetime):
            age_days = max((datetime.now() - ts).days, 0)
            score += max(0, 2 - age_days / 10)
        if (r.get("sentiment") or "") in ("negative", "constructive", "positive"):
            score += 0.5
        scored.append((score, r))
    scored.sort(key=lambda x: -x[0])
    picked = [r for _, r in scored[:limit]]
    picked.sort(key=lambda r: r.get("ts") or datetime.min)
    return [
        {
            "id": r.get("id"),
            "anon": r.get("anon_name"),
            "ts": r["ts"].strftime("%m-%d %H:%M") if isinstance(r.get("ts"), datetime) else "",
            "content": (r.get("content") or "")[:160],
            "sentiment": r.get("sentiment") or "neutral",
        }
        for r in picked
    ]


def fallback_evidence(rows: list[dict], limit: int = 6) -> list[dict]:
    """问题里没有可检索关键词时，用高信息量消息兜底（仍全部来自真实数据）。"""
    text_rows = [r for r in rows if (r.get("msg_type") or "text") == "text" and len(r.get("content") or "") >= 10]
    text_rows.sort(
        key=lambda r: -(
            (3 if (r.get("sentiment") or "") in ("negative", "constructive", "positive") else 1) * 10
            + min(len(r.get("content") or ""), 100) / 12
        )
    )
    picked = text_rows[:limit]
    picked.sort(key=lambda r: r.get("ts") or datetime.min)
    return [
        {
            "id": r.get("id"),
            "anon": r.get("anon_name"),
            "ts": r["ts"].strftime("%m-%d %H:%M") if isinstance(r.get("ts"), datetime) else "",
            "content": (r.get("content") or "")[:160],
            "sentiment": r.get("sentiment") or "neutral",
        }
        for r in picked
    ]


def _fmt_evidence(items: list[dict], n: int = 3) -> str:
    parts = []
    for e in items[:n]:
        parts.append(f"{e['anon']}（{e['ts']}）：“{e['content'][:60]}”")
    return "；".join(parts) if parts else "（本次没有检索到直接相关的原话）"


def answer(db: Session, group: Group, question: str, *, use_llm: bool = True, days: int = 0) -> dict:
    from .llm import get_llm_config

    cfg = get_llm_config(db)
    rows = load_rows(db, group.id, days)
    if not rows:
        return {
            "answer": "这个社群还没有导入聊天记录，我无法回答。请先在「群聊导入」里上传 QQ 聊天记录，或者在工作台加载演示数据。",
            "mode": "basic",
            "intent": "general",
            "intent_label": INTENT_LABEL["general"],
            "evidence": [],
            "used_llm": False,
        }

    intent = detect_intent(question)
    snapshot = compute_snapshot(db, group, days)
    stats = snapshot.get("stats", {}) or {}
    evidence = retrieve(rows, question)
    if not evidence:
        evidence = fallback_evidence(rows)
        no_direct_hit = True
    else:
        no_direct_hit = False
    latest = latest_result(db, group.id) or {}

    facts: list[str] = []
    facts.append(
        f"社群「{group.name}」共有 {stats.get('msg_count')} 条消息、{stats.get('active_members')} 位发言成员，"
        f"时间范围 {snapshot.get('range', {}).get('start')} 至 {snapshot.get('range', {}).get('end')}。"
    )
    sections: list[str] = []

    if intent == "inactive":
        last7 = stats.get("last7", 0)
        prev7 = stats.get("prev7", 0)
        daily = snapshot.get("daily", [])
        weakest = sorted(daily, key=lambda d: d["count"])[:3]
        wow = stats.get("wow")
        sections.append(
            f"最近 7 天消息 {last7} 条，上一周期 {prev7} 条"
            + (f"，环比变化 {wow}%。" if wow is not None else "。")
        )
        if weakest:
            sections.append(
                "消息最少的日期：" + "、".join(f"{d['date']}（{d['count']} 条）" for d in weakest) + "。"
            )
        health = build_health(rows, stats.get("member_count", 0))
        if health.get("available"):
            weak = sorted(health["scores"], key=lambda s: s["score"])[:2]
            sections.append(
                f"健康度 {health['score']} 分（{health['grade_label']}），薄弱环节是"
                + "、".join(f"{w['label']}（{w['score']}分）" for w in weak) + "。"
            )
            sections.extend(health.get("suggestions", [])[:1])

    elif intent in ("emotion", "controversy"):
        emotion = latest.get("emotion") or aggregate_emotion(rows)
        if emotion.get("available"):
            d = {x["key"]: x for x in emotion["distribution"]}
            sections.append(
                f"情绪分布：正面 {d['positive']['count']} 条（{d['positive']['ratio']}%）、"
                f"中性 {d['neutral']['count']} 条、建设性批评 {d['constructive']['count']} 条"
                f"（{d['constructive']['ratio']}%）、明显不满 {d['negative']['count']} 条"
                f"（{d['negative']['ratio']}%）。"
            )
            if intent == "controversy":
                neg = (emotion.get("samples") or {}).get("negative") or []
                if neg:
                    sections.append("负面情绪的具体表现：" + _fmt_evidence(neg, 2))
                cont = latest.get("controversies") or []
                if cont:
                    sections.append("争议焦点：" + "；".join(f"{c.get('topic')}——{c.get('summary')}" for c in cont[:2]))
            else:
                pos = (emotion.get("samples") or {}).get("positive") or []
                if pos:
                    sections.append("正面评价的代表性原话：" + _fmt_evidence(pos, 2))
                con = (emotion.get("samples") or {}).get("constructive") or []
                if con:
                    sections.append("粉丝提出的改进建议：" + _fmt_evidence(con, 2))

    elif intent == "needs":
        needs = latest.get("needs") or build_needs(rows)
        if needs:
            sections.append(f"共识别到 {len(needs)} 条反复出现的需求，按证据强度排序：")
            for n in needs[:4]:
                sections.append(
                    f"· {n['title']}（{n['category_label']}，提及 {n['hits']} 次、{n['participants']} 人参与，"
                    f"置信度 {int(n['confidence'] * 100)}%）"
                )
            examples = needs[0].get("examples") or []
            if examples:
                sections.append("最高频需求的原话：" + _fmt_evidence(examples, 2))

    elif intent == "topics":
        topics = latest.get("topics") or build_topics(rows)
        if topics:
            sections.append("群内讨论最集中的话题：")
            for t in topics[:5]:
                sections.append(
                    f"· {t['name']}：{t['count']} 条讨论、{t['participants']} 人参与，热度 {t['heat']}，趋势「{t['trend']}」，情绪偏「{t['sentiment']}」"
                )
            views = topics[0].get("views") or []
            if views:
                sections.append("代表观点：" + "；".join(f"{v['anon']}：“{v['content'][:50]}”" for v in views[:2]))

    elif intent == "video":
        ideas = latest.get("ideas") or []
        if ideas:
            sections.append("根据群内讨论，推荐的内容方向：")
            for i in ideas[:4]:
                sections.append(f"· {i.get('title')}——依据：{i.get('reason')}")
        else:
            topics = build_topics(rows)
            if topics:
                sections.append("群内讨论最集中的话题可作为选题：" + "、".join(t["name"] for t in topics[:5]) + "。")

    elif intent == "live":
        live_rows = [r for r in rows if any(w in (r.get("content") or "") for w in LIVE_MARKERS)]
        sections.append(f"共有 {len(live_rows)} 条消息提到直播相关内容。")
        if live_rows:
            sample = [
                {
                    "anon": r.get("anon_name"),
                    "ts": r["ts"].strftime("%m-%d %H:%M") if isinstance(r.get("ts"), datetime) else "",
                    "content": r.get("content") or "",
                }
                for r in live_rows[:4]
            ]
            sections.append("粉丝对直播的具体表达：" + _fmt_evidence(sample, 3))
            need_kw = Counter()
            for r in live_rows:
                for t in tokenize(r.get("content") or ""):
                    need_kw[t] += 1
            top = [w for w, _ in need_kw.most_common(5) if len(w) >= 2]
            if top:
                sections.append("直播讨论的高频词：" + "、".join(top))
        else:
            sections.append("目前群里没有关于直播的讨论，可以考虑主动发起一次直播话题。")

    elif intent == "merch":
        merch_rows = [r for r in rows if any(w in (r.get("content") or "") for w in MERCH_MARKERS)]
        sections.append(f"共有 {len(merch_rows)} 条消息涉及周边话题。")
        if merch_rows:
            sample = [
                {
                    "anon": r.get("anon_name"),
                    "ts": r["ts"].strftime("%m-%d %H:%M") if isinstance(r.get("ts"), datetime) else "",
                    "content": r.get("content") or "",
                }
                for r in merch_rows[:4]
            ]
            sections.append("粉丝原话：" + _fmt_evidence(sample, 3))

    elif intent == "action":
        actions = latest.get("actions") or []
        if actions:
            sections.append("当前最值得优先执行的动作：")
            for a in actions[:4]:
                sections.append(f"· {a['title']}——{a.get('detail')}（依据：{a.get('evidence')}）")
        else:
            sections.append("建议先执行一次深度分析，我可以基于分析结果给出带数据依据的动作清单。")

    else:  # summary / general
        summary = latest.get("summary") or {}
        if summary.get("paragraphs"):
            sections.extend(summary["paragraphs"][:4])
        else:
            topics = build_topics(rows)
            needs = build_needs(rows)
            sections.append(
                f"群内共有 {stats.get('msg_count')} 条消息，日均 {stats.get('per_day')} 条，"
                f"日均高峰时段在 {stats.get('peak_hour')} 点。"
            )
            if topics:
                sections.append("讨论最多的话题：" + "、".join(f"{t['name']}（{t['count']} 条）" for t in topics[:3]))
            if needs:
                sections.append("最明确的诉求：" + "、".join(n["keyword"] for n in needs[:3]))

    if evidence and not no_direct_hit:
        sections.append("与你的问题最相关的群聊原话：" + _fmt_evidence(evidence, 3))
    elif evidence:
        sections.append("你的问题里没有可以直接匹配的关键词，下面是与当前社群状态最相关的群聊原话：" + _fmt_evidence(evidence, 3))
    else:
        sections.append("本次没有检索到与你问题直接相关的群聊原话，以上结论基于整体统计。")

    basic_answer = "\n".join(sections)
    used_llm = False
    mode = "basic"

    if use_llm and cfg.usable:
        system = (
            "你是「知言」的群主 AI 助手。你只能基于给定的统计数据与群聊证据回答，"
            "不允许编造消息、成员或数据。成员以匿名代号出现。回答用简洁中文，分点作答，"
            "最后用一行「依据」说明你使用的数据。不要输出 Markdown 标题，不要输出表格。"
        )
        context_lines = [
            f"社群：{group.name}",
            f"统计：{stats.get('msg_count')} 条消息 / {stats.get('active_members')} 位发言成员 / "
            f"{snapshot.get('range', {}).get('start')} ~ {snapshot.get('range', {}).get('end')}",
            "",
            "以下是系统基于真实数据计算出的结论（可作为事实依据）：",
            basic_answer,
            "",
            "相关群聊原文（匿名）：",
        ] + [f"{e['ts']} {e['anon']}: {e['content']}" for e in evidence[:10]]
        try:
            res = chat(cfg, system, f"群主的问题：{question}\n\n" + "\n".join(context_lines), max_tokens=1200)
            text = (res.get("content") or "").strip()
            if text:
                basic_answer = text
                used_llm = True
                mode = "llm"
        except LLMError as exc:
            basic_answer += f"\n\n（说明：大模型调用失败，以上为本地算法结论。原因：{exc}）"

    return {
        "answer": basic_answer,
        "mode": mode,
        "mode_label": "大模型增强模式" if used_llm else "基础分析模式（未启用大语言模型）",
        "intent": intent,
        "intent_label": INTENT_LABEL.get(intent, "综合问答"),
        "evidence": evidence[:8],
        "used_llm": used_llm,
        "suggestions": [
            "最近大家在聊什么？",
            "粉丝对我最新的内容评价怎么样？",
            "粉丝最希望我更新什么内容？",
            "帮我总结最近一周的群聊",
            "最近有没有什么值得我关注的事？",
            "大家对直播有什么建议？",
            "群里最近为什么讨论少了？",
        ],
        "stats": {
            "messages": stats.get("msg_count"),
            "members": stats.get("active_members"),
            "range": snapshot.get("range"),
        },
    }
