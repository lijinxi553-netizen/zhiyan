"""智能行动建议：不仅告诉群主「发生了什么」，还给出「该做什么」+ 数据依据。"""
from __future__ import annotations

from datetime import datetime


def build_actions(health: dict, emotion: dict, topics: list[dict], needs: list[dict], issues: dict) -> list[dict]:
    actions: list[dict] = []

    def push(title: str, detail: str, category: str, priority: str, evidence: str, expected: str):
        actions.append(
            {
                "title": title,
                "detail": detail,
                "category": category,
                "priority": priority,
                "evidence": evidence,
                "expected": expected,
            }
        )

    totals = (emotion or {}).get("totals") or {}
    total_msg = sum(totals.values()) or 0
    neg = totals.get("negative", 0)
    con = totals.get("constructive", 0)

    # ---- 1. 负面情绪 ----
    if total_msg and neg / total_msg >= 0.08 and neg >= 3:
        target = issues.get("risks", [{}])[0].get("title", "群内负面声音") if issues.get("risks") else "群内负面声音"
        push(
            "针对负面情绪做一次统一回应",
            "把负面消息里被反复提到的点整理成 2-3 条，用一条群公告集中说明你的处理方式，避免逐个解释。",
            "沟通",
            "high",
            f"负面情绪消息 {neg} 条，占总量 {neg / total_msg * 100:.1f}%；{target}",
            "降低对立情绪扩散风险，把批评转成可执行反馈。",
        )

    # ---- 2. 建设性批评 ----
    if total_msg and con / total_msg >= 0.12 and con >= 3:
        top_con = (emotion.get("samples", {}) or {}).get("constructive") or []
        quote = f"；例如「{(top_con[0]['content'] if top_con else '')[:36]}」" if top_con else ""
        push(
            "整理一张「粉丝反馈清单」并在下期视频回应",
            "把建议类消息按主题分组，挑 3 条最好落实的，在视频开头或简介里逐条回应。",
            "内容",
            "high",
            f"建设性批评 {con} 条，占 {con / total_msg * 100:.1f}%{quote}",
            "粉丝会感到被认真对待，明显提升粘性。",
        )

    # ---- 3. 视频选题投票 ----
    video_needs = [n for n in needs if n["category"] == "video"]
    if video_needs:
        n0 = video_needs[0]
        push(
            "发起一次粉丝选题投票",
            f"把「{n0['keyword']}」等 3-5 个方向做成群投票，票数最高的优先做。",
            "内容",
            "high",
            f"「{n0['keyword']}」相关诉求 {n0['hits']} 条，涉及 {n0['participants']} 位成员（置信度 {int(n0['confidence'] * 100)}%）",
            "选题命中真实需求，减少做出来后没人看的风险。",
        )

    # ---- 4. 直播 ----
    live_needs = [n for n in needs if n["category"] == "live"]
    if live_needs:
        n0 = live_needs[0]
        push(
            "提前 2-3 天公布直播时间与主题",
            "固定开播时段并在群公告、动态同步，直播前 1 小时在群里再提醒一次。",
            "直播",
            "high" if n0["hits"] >= 5 else "medium",
            f"直播相关讨论 {n0['hits']} 条，{n0['participants']} 位成员参与",
            "减少「不知道什么时候播」的重复询问，提升直播在线人数。",
        )

    # ---- 5. 高频问题 → 群公告 / FAQ ----
    faq = issues.get("faq") or []
    if faq and faq[0]["count"] >= 2:
        f0 = faq[0]
        push(
            "把高频问题整理成群公告并置顶",
            f"围绕「{f0['keyword']}」写一份简短 FAQ，固定在群公告里，之后有人再问直接引用。",
            "运营",
            "medium",
            f"「{f0['keyword']}」相关问题被问 {f0['count']} 次，{f0['participants']} 人参与",
            "显著减少重复答疑，群内信息密度更高。",
        )

    # ---- 6. 长期未解决的建议 ----
    pending = [p for p in (issues.get("pending") or []) if not p.get("resolved_signal")]
    if pending:
        p0 = pending[0]
        push(
            "给未回应的建议一个明确结论",
            f"对「{p0['keyword']}」给出「会做 / 暂不做 / 需要条件」的明确答复，哪怕是否定也比沉默好。",
            "沟通",
            "medium",
            f"相关建议 {p0['count']} 条，跨越 {p0['span_days']} 天，群内暂无明确回应迹象",
            "避免建议沉底，让粉丝知道反馈有出口。",
        )

    # ---- 7. 健康度短板 ----
    if health.get("available"):
        weak = sorted(health.get("scores", []), key=lambda s: s["score"])[:1]
        if weak and weak[0]["score"] < 60:
            w = weak[0]
            tip = {
                "activity": "设置「固定话题日」（例如周三聊视频、周日聊生活），用轻话题带动发言。",
                "participants": "在群里点名邀请潜水成员参与一次简单投票，降低参与门槛。",
                "continuity": "保持每天至少在群里出现一次，用问题或进度分享维持讨论连续性。",
                "diversity": "主动抛出与近期热点不同的新话题，避免群聊只剩单一主题。",
                "interaction": "多用提问式发言引导成员互相回应，而不是自己单方面输出结论。",
            }.get(w["key"], "针对薄弱环节设计一次小活动。")
            push(
                f"改善社群健康度短板：{w['label']}",
                tip,
                "运营",
                "medium",
                f"健康度总分 {health['score']}（{health['grade_label']}），其中「{w['label']}」仅 {w['score']} 分",
                "提升群内讨论密度与成员留存。",
            )

    # ---- 8. 热点跟进 ----
    rising = [t for t in topics if t["trend"] == "升温" and t["count"] >= 3]
    if rising:
        t0 = rising[0]
        push(
            f"3 天内跟进正在升温的话题「{t0['name']}」",
            f"趁讨论热度做一条轻量内容（短视频/动态/投票），把群内热度转成内容素材。",
            "内容",
            "medium",
            f"「{t0['name']}」后半段讨论量增长 {t0['trend_pct']}%，共 {t0['count']} 条、{t0['participants']} 人参与",
            "抓住热度窗口，内容更容易获得自然流量。",
        )

    # ---- 9. 群管理 ----
    manage = issues.get("management") or []
    if manage:
        m0 = manage[0]
        push(
            "把重复出现的群规疑问写进群公告",
            "针对广告、刷屏、分群等高频管理问题，补充一条明确规则并说明处理方式。",
            "运营",
            "low",
            f"管理类反馈 {m0['count']} 条（关键词：{m0['keyword']}）",
            "减少管理摩擦，让群氛围更稳定。",
        )

    # ---- 10. 周边 ----
    merch = [n for n in needs if n["category"] == "merch"]
    if merch:
        m0 = merch[0]
        push(
            "做一次周边意向调研（先投票再打样）",
            f"围绕「{m0['keyword']}」列出 3 个候选品类让粉丝投票，达到意向人数再考虑生产。",
            "运营",
            "medium",
            f"周边相关询问 {m0['hits']} 条，{m0['participants']} 位成员关注",
            "降低备货风险，同时验证粉丝付费意愿。",
        )

    # ---- 11. 催更 ----
    if (issues.get("totals", {}) or {}).get("suggestions", 0) >= 5:
        push(
            "公布一个可预期的更新计划",
            "给出「本周/下周更新什么」的具体安排，比「马上更」更能安抚催更情绪。",
            "内容",
            "low",
            f"建议/诉求类消息 {issues['totals']['suggestions']} 条，其中包含大量更新节奏询问",
            "把催更焦虑转成期待，减少刷屏式催更。",
        )

    order = {"high": 0, "medium": 1, "low": 2}
    actions.sort(key=lambda a: order.get(a["priority"], 3))
    return actions[:8]
