"""自动生成可读结论：把多维指标写成一段人话。"""
from __future__ import annotations


def build_summary(
    group_name: str,
    health: dict,
    emotion: dict,
    topics: list[dict],
    needs: list[dict],
    issues: dict,
    actions: list[dict],
    stats: dict | None = None,
) -> dict:
    stats = stats or {}
    lines: list[str] = []
    highlights: list[dict] = []

    msg_count = stats.get("msg_count")
    member_count = stats.get("member_count")
    day_count = stats.get("day_count")

    # ---- 概览段 ----
    period_txt = f"近 {day_count} 天" if day_count else "所选时间范围"
    head = f"{period_txt}，{group_name} 共有 {msg_count} 条消息"
    if member_count:
        head += f"，{member_count} 位成员发过言"
    head += "。"
    lines.append(head)

    if health.get("available"):
        lines.append(
            f"社群健康度 {health['score']} 分（{health['grade_label']}）。{health['explanation']}"
        )
        highlights.append(
            {
                "label": "社群健康度",
                "value": f"{health['score']}",
                "suffix": "分",
                "hint": health["grade_label"],
                "color": health.get("color", "#4b57d6"),
            }
        )
    else:
        lines.append(f"健康度暂不计算：{health.get('reason', '数据不足')}")

    totals = (emotion or {}).get("totals") or {}
    total_emo = sum(totals.values()) or 0
    if total_emo:
        pos = totals.get("positive", 0)
        neg = totals.get("negative", 0)
        con = totals.get("constructive", 0)
        lines.append(
            f"情绪方面：正面 {pos} 条、建设性批评 {con} 条、明显不满 {neg} 条。{emotion.get('summary', '')}"
        )
        highlights.append(
            {
                "label": "正面情绪占比",
                "value": f"{pos / total_emo * 100:.0f}",
                "suffix": "%",
                "hint": f"{pos} 条正面反馈",
                "color": "#16a34a",
            }
        )

    if topics:
        names = "、".join(t["name"] for t in topics[:3])
        lines.append(f"讨论最集中的话题是：{names}。")
        highlights.append(
            {
                "label": "最热话题",
                "value": topics[0]["name"],
                "suffix": "",
                "hint": f"{topics[0]['count']} 条讨论 ｜ {topics[0]['trend']}",
                "color": "#4b57d6",
            }
        )

    if needs:
        n0 = needs[0]
        lines.append(
            f"最明确的诉求是「{n0['keyword']}」（{n0['category_label']}，{n0['hits']} 条消息、"
            f"{n0['participants']} 人参与）。"
        )
        highlights.append(
            {
                "label": "最高频需求",
                "value": n0["keyword"],
                "suffix": "",
                "hint": n0["category_label"],
                "color": "#f59e0b",
            }
        )

    faq = (issues or {}).get("faq") or []
    risks = (issues or {}).get("risks") or []
    if faq or risks:
        part = []
        if faq:
            part.append(f"高频问题 {len(faq)} 组（最高「{faq[0]['keyword']}」被问 {faq[0]['count']} 次）")
        if risks:
            part.append(f"风险提示 {len(risks)} 条")
        lines.append("需要关注：" + "；".join(part) + "。")

    if actions:
        lines.append(f"本次给出 {len(actions)} 条可执行建议，最优先的是：{actions[0]['title']}。")

    headline = ""
    if actions:
        headline = actions[0]["title"]
    elif topics:
        headline = f"群内围绕「{topics[0]['name']}」讨论最热"
    else:
        headline = f"{period_txt}群内讨论较为分散"

    return {
        "headline": headline,
        "paragraphs": lines,
        "highlights": highlights,
    }
