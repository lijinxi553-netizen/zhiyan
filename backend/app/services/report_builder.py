"""报告生成：日报 / 周报 / 月报 / 专项分析，支持 快速摘要 / 标准 / 深度 三档。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Analysis, Group
from .analytics import (
    aggregate_emotion,
    build_actions,
    build_health,
    build_ideas,
    build_issues,
    build_needs,
    build_summary,
    build_topics,
    compute_snapshot,
    load_rows,
    needs_by_category,
)

KIND_META = {
    "daily": {"label": "日报", "days": 1},
    "weekly": {"label": "周报", "days": 7},
    "monthly": {"label": "月报", "days": 30},
    "special": {"label": "专项分析报告", "days": 0},
}
DEPTH_META = {
    "brief": {"label": "快速摘要"},
    "standard": {"label": "标准报告"},
    "deep": {"label": "深度报告"},
}


def quick_result(db: Session, group: Group, days: int = 0, focus: str = "") -> dict:
    """不依赖智能体任务，直接计算一份基础分析结果（用于报告兜底与助手问答）。"""
    rows = load_rows(db, group.id, days)
    if not rows:
        return {"available": False, "reason": "该时间范围内没有消息。"}
    snapshot = compute_snapshot(db, group, days)
    health = build_health(rows, snapshot.get("stats", {}).get("member_count", 0))
    emotion = aggregate_emotion(rows)
    topics = build_topics(rows)
    needs = build_needs(rows)
    issues = build_issues(rows)
    actions = build_actions(health, emotion, topics, needs, issues)
    ideas, titles = build_ideas(topics, needs, rows)
    summary = build_summary(group.name, health, emotion, topics, needs, issues, actions, snapshot.get("stats"))
    return {
        "available": True,
        "meta": {"mode": "basic", "mode_label": "基础分析模式（未启用大语言模型）", "focus": focus},
        "group": snapshot.get("group"),
        "snapshot": snapshot,
        "health": health,
        "emotion": emotion,
        "topics": topics,
        "needs": needs,
        "needs_by_category": needs_by_category(needs),
        "issues": issues,
        "actions": actions,
        "ideas": ideas,
        "titles": titles,
        "series": [],
        "summary": summary,
        "key_findings": [],
        "fan_profile": {},
        "next_week_plan": [],
        "rows_count": len(rows),
    }


def latest_result(db: Session, group_id: int) -> dict | None:
    a = db.scalars(
        select(Analysis)
        .where(Analysis.group_id == group_id, Analysis.status == "success")
        .order_by(Analysis.id.desc())
        .limit(1)
    ).first()
    if not a or not a.result_json:
        return None
    try:
        data = json.loads(a.result_json)
        data["_analysis_id"] = a.id
        return data
    except Exception:  # noqa: BLE001
        return None


def _period(group: Group, days: int) -> tuple[datetime, datetime]:
    end = group.last_msg_at or datetime.now()
    if end.hour == 0 and end.minute == 0:
        end = end.replace(hour=23, minute=59, second=59)
    if days <= 0:
        start = group.first_msg_at or (end - timedelta(days=30))
    else:
        start = end - timedelta(days=days - 1)
        start = start.replace(hour=0, minute=0, second=0)
    return start, end


def _filter_rows(rows: list[dict], start: datetime, end: datetime) -> list[dict]:
    return [r for r in rows if isinstance(r.get("ts"), datetime) and start <= r["ts"] <= end]


def build_report(
    db: Session,
    group: Group,
    *,
    kind: str = "weekly",
    depth: str = "standard",
    result: dict | None = None,
    focus: str = "",
) -> dict:
    meta = KIND_META.get(kind, KIND_META["weekly"])
    days = meta["days"]
    start, end = _period(group, days)

    if result is None:
        result = latest_result(db, group.id)
    if result is None:
        result = quick_result(db, group, days, focus)
    if not result.get("available", True):
        raise ValueError(result.get("reason") or "没有可用于生成报告的数据。")

    all_rows = load_rows(db, group.id, 0)
    rows = _filter_rows(all_rows, start, end)
    if not rows:
        rows = all_rows[-200:] if all_rows else []

    health = result.get("health") or {}
    emotion = result.get("emotion") or {}
    topics = result.get("topics") or []
    needs = result.get("needs") or []
    issues = result.get("issues") or {}
    actions = result.get("actions") or []
    ideas = result.get("ideas") or []
    summary = result.get("summary") or {}
    mode_label = (result.get("meta") or {}).get("mode_label", "基础分析模式（未启用大语言模型）")

    title = f"{group.name}｜{meta['label']}（{start.strftime('%Y-%m-%d')} ~ {end.strftime('%Y-%m-%d')}）"
    L: list[str] = []
    L.append(f"# {title}")
    L.append("")
    L.append(f"> 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')} ｜ 报告类型：{meta['label']} ｜ "
             f"深度：{DEPTH_META.get(depth, DEPTH_META['standard'])['label']} ｜ 分析模式：{mode_label}")
    if group.is_demo:
        L.append(">")
        L.append("> ⚠️ 本报告基于**模拟演示数据**生成，仅用于功能演示。")
    L.append("")

    # ---------- 一、快速摘要 ----------
    L.append("## 一、快速摘要")
    L.append("")
    if summary.get("headline"):
        L.append(f"**一句话结论**：{summary['headline']}")
        L.append("")
    for p in (summary.get("paragraphs") or [])[:6]:
        L.append(f"- {p}")
    L.append("")
    L.append("| 指标 | 数值 |")
    L.append("| --- | --- |")
    L.append(f"| 统计区间 | {start.strftime('%Y-%m-%d')} ~ {end.strftime('%Y-%m-%d')} |")
    L.append(f"| 区间内消息数 | {len(rows)} |")
    L.append(f"| 活跃成员数 | {len({r.get('anon_name') for r in rows})} |")
    L.append(f"| 日均消息 | {round(len(rows) / max((end.date() - start.date()).days + 1, 1), 1)} |")
    if health.get("available"):
        L.append(f"| 社群健康度 | {health['score']} 分（{health['grade_label']}） |")
    L.append("")

    if depth == "brief":
        L.extend(_section_actions(actions, limit=4))
        L.extend(_section_needs(needs, limit=3))
        L.append("---")
        L.append("")
        L.append(f"*本报告由知言 Zhiyan 自动生成（{mode_label}）。如需更深入的分析，请在平台内选择「深度报告」。*")
        return {
            "title": title,
            "content_md": "\n".join(L),
            "summary": summary.get("headline", ""),
            "period": {"start": start.isoformat(), "end": end.isoformat()},
            "kind": kind,
            "depth": depth,
            "mode": (result.get("meta") or {}).get("mode", "basic"),
        }

    # ---------- 二、社群健康度 ----------
    L.append("## 二、社群健康度")
    L.append("")
    if health.get("available"):
        L.append(f"**综合评分：{health['score']} / 100（{health['grade_label']}）**")
        L.append("")
        L.append(health.get("explanation", ""))
        L.append("")
        L.append("| 维度 | 得分 | 权重 |")
        L.append("| --- | --- | --- |")
        for s in health.get("scores", []):
            L.append(f"| {s['label']} | {s['score']} | {int(s['weight'] * 100)}% |")
        L.append("")
        if health.get("suggestions"):
            L.append("**改善方向**：")
            for s in health["suggestions"]:
                L.append(f"- {s}")
            L.append("")
    else:
        L.append(f"本次不计算健康度：{health.get('reason', '数据不足')}")
        L.append("")

    # ---------- 三、情绪洞察 ----------
    L.append("## 三、粉丝情绪洞察")
    L.append("")
    if emotion.get("available"):
        L.append(emotion.get("summary", ""))
        L.append("")
        L.append("| 情绪类型 | 条数 | 占比 |")
        L.append("| --- | --- | --- |")
        for d in emotion.get("distribution", []):
            L.append(f"| {d['label']} | {d['count']} | {d['ratio']}% |")
        L.append("")
        if result.get("emotion_narrative") and (result.get("meta") or {}).get("mode") == "llm":
            L.append(f"**AI 情绪解读**：{result['emotion_narrative']}")
            L.append("")
        for label, key in (("典型正面反馈", "positive"), ("典型建设性批评", "constructive"), ("需要关注的负面声音", "negative")):
            samples = (emotion.get("samples") or {}).get(key) or []
            if not samples:
                continue
            L.append(f"**{label}**")
            for s in samples[:3]:
                L.append(f"- {s['anon']}（{s['ts']}）：{s['content']}")
            L.append("")
        cont = result.get("controversies") or []
        if cont:
            L.append("**争议话题与应对**")
            for c in cont[:3]:
                L.append(f"- {c.get('topic')}：{c.get('summary')} → 建议：{c.get('suggestion')}")
            L.append("")
    else:
        L.append("本次未能生成情绪洞察（数据不足）。")
        L.append("")

    # ---------- 四、热点话题 ----------
    L.append("## 四、热点话题")
    L.append("")
    if topics:
        L.append("| 话题 | 讨论数 | 参与人数 | 热度 | 趋势 | 情绪倾向 |")
        L.append("| --- | --- | --- | --- | --- | --- |")
        for t in topics[:8]:
            L.append(f"| {t['name']} | {t['count']} | {t['participants']} | {t['heat']} | {t['trend']} | {t['sentiment']} |")
        L.append("")
        if depth == "deep":
            for t in topics[:5]:
                L.append(f"### 话题：{t['name']}")
                L.append(f"- 讨论 {t['count']} 次，{t['participants']} 位成员参与，趋势：{t['trend']}（{t['trend_pct']}%）")
                note = next((n for n in (result.get("topic_notes") or []) if n.get("name") == t["name"]), None)
                if note:
                    L.append(f"- 话题解读：{note.get('summary')}")
                    L.append(f"- 关注理由：{note.get('why')}")
                L.append("- 代表性观点：")
                for v in t.get("views", [])[:3]:
                    L.append(f"  - {v['anon']}（{v['ts']}）：{v['content']}")
                L.append("")
    else:
        L.append("本次未识别出稳定的热点话题（消息量或话题集中度不足）。")
        L.append("")

    # ---------- 五、粉丝需求 ----------
    L.extend(_section_needs(needs, limit=8, deep=depth == "deep"))

    # ---------- 六、内容灵感 ----------
    L.append("## 六、内容创作建议")
    L.append("")
    if ideas:
        for i, idea in enumerate(ideas[:6], 1):
            L.append(f"{i}. **{idea.get('title')}**（{idea.get('type', idea.get('tag', '选题'))}）")
            if idea.get("reason"):
                L.append(f"   - 依据：{idea['reason']}")
        L.append("")
    titles = result.get("titles") or []
    if titles:
        L.append("**标题灵感**")
        for t in titles[:6]:
            L.append(f"- {t['title']}")
        L.append("")

    # ---------- 七、问题与风险 ----------
    L.append("## 七、问题与风险")
    L.append("")
    faq = issues.get("faq") or []
    if faq:
        L.append("**高频问题**")
        for f in faq[:5]:
            L.append(f"- {f['title']}（{f['participants']} 人参与）")
            if depth == "deep":
                for ex in f.get("examples", [])[:2]:
                    L.append(f"  - {ex['anon']}（{ex['ts']}）：{ex['content']}")
        L.append("")
    pending = issues.get("pending") or []
    if pending:
        L.append("**长期未解决的建议**")
        for p in pending[:5]:
            L.append(f"- {p['title']}（跨 {p['span_days']} 天）")
        L.append("")
    risks = issues.get("risks") or []
    if risks:
        L.append("**风险提示**")
        for r in risks[:4]:
            L.append(f"- [{r['level']}] {r['title']}")
        L.append("")

    # ---------- 八、行动建议 ----------
    L.extend(_section_actions(actions, limit=8))

    plan = result.get("next_week_plan") or []
    if plan:
        L.append("## 九、下周行动清单")
        L.append("")
        for i, p in enumerate(plan, 1):
            L.append(f"{i}. {p}")
        L.append("")

    # ---------- 附录 ----------
    if depth == "deep":
        L.append("## 附录：逐日数据")
        L.append("")
        L.append("| 日期 | 消息数 | 活跃成员 | 正面 | 建议 | 负面 |")
        L.append("| --- | --- | --- | --- | --- | --- |")
        by_day: dict[str, dict] = {}
        for r in rows:
            if not isinstance(r.get("ts"), datetime) or not (start <= r["ts"] <= end):
                continue
            k = r["ts"].strftime("%Y-%m-%d")
            d = by_day.setdefault(k, {"count": 0, "members": set(), "positive": 0, "constructive": 0, "negative": 0})
            d["count"] += 1
            d["members"].add(r.get("anon_name"))
            s = r.get("sentiment") or "neutral"
            if s in ("positive", "constructive", "negative"):
                d[s] += 1
        for k in sorted(by_day):
            d = by_day[k]
            L.append(f"| {k} | {d['count']} | {len(d['members'])} | {d['positive']} | {d['constructive']} | {d['negative']} |")
        L.append("")

    L.append("---")
    L.append("")
    L.append(f"*本报告由知言 Zhiyan 自动生成（{mode_label}）。所有结论均来自导入的真实聊天记录，"
             f"成员已做匿名化处理。*")

    return {
        "title": title,
        "content_md": "\n".join(L),
        "summary": summary.get("headline", ""),
        "period": {"start": start.isoformat(), "end": end.isoformat()},
        "kind": kind,
        "depth": depth,
        "mode": (result.get("meta") or {}).get("mode", "basic"),
    }


def _section_needs(needs: list[dict], limit: int = 6, deep: bool = False) -> list[str]:
    L = ["## 五、粉丝需求挖掘", ""]
    if not needs:
        L.append("本次未识别到重复出现的明确需求。")
        L.append("")
        return L
    for n in needs[:limit]:
        L.append(f"### {n['title']}")
        L.append(f"- 类别：{n['category_label']} ｜ 提及 {n['hits']} 次 ｜ {n['participants']} 人参与 ｜ "
                 f"置信度 {int(n['confidence'] * 100)}%")
        L.append(f"- 时间跨度：{n['first_seen']} ~ {n['last_seen']}")
        if deep or n["hits"] >= 4:
            L.append("- 粉丝原话：")
            for ex in n.get("examples", [])[:3]:
                L.append(f"  - {ex['anon']}（{ex['ts']}）：{ex['content']}")
        L.append("")
    return L


def _section_actions(actions: list[dict], limit: int = 8) -> list[str]:
    L = ["## 八、可执行行动建议", ""]
    if not actions:
        L.append("暂无足够证据支撑的行动建议。")
        L.append("")
        return L
    for i, a in enumerate(actions[:limit], 1):
        L.append(f"{i}. **{a['title']}**（{a.get('category', '运营')}｜优先级：{a.get('priority', 'medium')}）")
        L.append(f"   - 做法：{a.get('detail', '')}")
        if a.get("evidence"):
            L.append(f"   - 数据依据：{a['evidence']}")
        if a.get("expected"):
            L.append(f"   - 预期效果：{a['expected']}")
    L.append("")
    return L
