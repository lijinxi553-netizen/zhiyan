"""UP 主内容创作助手：把群聊讨论转成选题、标题灵感、系列方向、直播话题与互动活动。"""
from __future__ import annotations

from collections import Counter
from datetime import datetime

from .keywords import noun_tokens
from .lexicons import URGE_MARKERS, NEGATIVE_WORDS, CONFLICT_MARKERS

TITLE_TEMPLATES = [
    "我把{kw}做成了视频，结果出乎意料",
    "{kw}到底值不值？粉丝群里吵了三天",
    "关于{kw}，这期讲清楚",
    "你们一直催的{kw}，安排！",
    "{kw}｜从零开始的完整复盘",
    "粉丝投票第一名的{kw}，来了",
]

IDEA_TYPES = {
    "video": {"type": "视频选题", "tag": "选题", "color": "#4b57d6"},
    "series": {"type": "系列方向", "tag": "系列", "color": "#0ea5e9"},
    "live": {"type": "直播话题", "tag": "直播", "color": "#7c3aed"},
    "activity": {"type": "互动活动", "tag": "活动", "color": "#f59e0b"},
    "respond": {"type": "回应内容", "tag": "回应", "color": "#ef4444"},
    "merch": {"type": "周边企划", "tag": "周边", "color": "#16a34a"},
    "title": {"type": "标题灵感", "tag": "标题", "color": "#64748b"},
}


def _evidence(items: list[dict], limit: int = 3) -> list[dict]:
    out = []
    seen: set[str] = set()
    for it in items:
        content = (it.get("content") or "")[:100]
        key = content[:18]
        if key in seen:
            continue
        seen.add(key)
        out.append({"anon": it.get("anon"), "ts": it.get("ts"), "content": content})
        if len(out) >= limit:
            break
    return out


def build_ideas(topics: list[dict], needs: list[dict], rows: list[dict], limit: int = 12):
    ideas: list[dict] = []
    seen_titles: set[str] = set()
    seen_kw: set[str] = set()

    def push(kind: str, title: str, reason: str, score: float, meta: dict, quotes: list[dict] | None = None):
        kw = (meta.get("keyword") or meta.get("topic") or "").strip()
        if title in seen_titles:
            return
        if kw and kw in seen_kw:
            return  # 同一个关键词只生成一条最合适的内容建议
        seen_titles.add(title)
        if kw:
            seen_kw.add(kw)
        info = IDEA_TYPES[kind]
        ideas.append(
            {
                "kind": kind,
                "type": info["type"],
                "tag": info["tag"],
                "color": info["color"],
                "title": title,
                "reason": reason,
                "score": round(score, 1),
                "meta": meta,
                "evidence": _evidence(quotes or []),
            }
        )

    # ---- 1. 来自需求：视频选题 ----
    for need in needs:
        if need["category"] == "video":
            push(
                "video",
                f"围绕「{need['keyword']}」制作一期视频",
                f"近 {need['hits']} 条消息、{need['participants']} 位成员提到「{need['keyword']}」，"
                f"属于反复出现的明确诉求（置信度 {int(need['confidence'] * 100)}%）。",
                need["hits"] * 6 + need["participants"] * 3,
                {"hits": need["hits"], "participants": need["participants"], "keyword": need["keyword"]},
                need["examples"],
            )

    # ---- 2. 来自热点话题 ----
    for t in topics[:6]:
        if t["count"] >= 3:
            kind = "series" if t["count"] >= 8 and t["participants"] >= 4 else "video"
            push(
                kind,
                f"跟进热门话题「{t['name']}」做深度内容",
                f"「{t['name']}」在群内被讨论 {t['count']} 次，涉及 {t['participants']} 位成员，"
                f"当前热度 {t['heat']}（{t['trend']}）。",
                t["heat"] * 0.9,
                {"topic": t["name"], "count": t["count"], "participants": t["participants"], "trend": t["trend"]},
                t["views"],
            )

    # ---- 3. 直播 / 活动 / 周边 ----
    for need in needs:
        if need["category"] == "live":
            push(
                "live",
                f"开一场「{need['keyword']}」主题的直播",
                f"{need['hits']} 条消息在问直播相关的事，{need['participants']} 位成员参与讨论。",
                need["hits"] * 5 + 6,
                {"hits": need["hits"], "participants": need["participants"]},
                need["examples"],
            )
        elif need["category"] == "activity":
            push(
                "activity",
                f"发起「{need['keyword']}」粉丝互动活动",
                f"{need['participants']} 位成员对「{need['keyword']}」表现出参与意愿，共 {need['hits']} 条相关消息。",
                need["hits"] * 4 + 5,
                {"hits": need["hits"], "participants": need["participants"]},
                need["examples"],
            )
        elif need["category"] == "merch":
            push(
                "merch",
                f"针对「{need['keyword']}」做一次周边意向调研",
                f"{need['hits']} 条消息在问「{need['keyword']}」周边，涉及 {need['participants']} 位成员，建议先投票再开预售。",
                need["hits"] * 4.5,
                {"hits": need["hits"], "participants": need["participants"]},
                need["examples"],
            )

    # ---- 4. 负面/争议 → 回应内容 ----
    neg_by_kw: Counter = Counter()
    neg_variants: dict[str, set] = {}
    neg_examples: dict[str, list[dict]] = {}
    for r in rows:
        if (r.get("sentiment") or "neutral") not in ("negative",):
            continue
        content = r.get("content") or ""
        for tok in set(noun_tokens(content)):
            if len(tok) < 2:
                continue
            neg_by_kw[tok] += 1
            neg_variants.setdefault(tok, set()).add(content[:18])
            neg_examples.setdefault(tok, []).append(
                {
                    "anon": r.get("anon_name"),
                    "ts": r["ts"].strftime("%m-%d %H:%M") if isinstance(r.get("ts"), datetime) else "",
                    "content": content[:100],
                }
            )
    neg_ranked = [
        (c * len(neg_variants.get(kw) or (1,)), kw)
        for kw, c in neg_by_kw.items()
        if c >= 2 and len(neg_variants.get(kw) or ()) >= 2
    ]
    neg_ranked.sort(key=lambda x: -x[0])
    for _score, kw in neg_ranked[:2]:
        c = neg_by_kw[kw]
        push(
            "respond",
            f"正面回应群里关于「{kw}」的负面声音",
            f"有 {c} 条负面情绪消息集中在「{kw}」，及时回应能避免情绪扩散。",
            c * 6,
            {"negative_messages": c, "keyword": kw},
            neg_examples.get(kw, []),
        )

    # ---- 5. 催更 → 更新节奏 ----
    urge_rows = [r for r in rows if any(w in (r.get("content") or "") for w in URGE_MARKERS)]
    if len(urge_rows) >= 3:
        push(
            "activity",
            "公布一个可预期的更新计划表",
            f"共有 {len(urge_rows)} 条催更/询问更新的消息，说明粉丝对更新节奏缺乏预期。",
            len(urge_rows) * 3,
            {"urge_messages": len(urge_rows)},
            [
                {
                    "anon": r.get("anon_name"),
                    "ts": r["ts"].strftime("%m-%d %H:%M") if isinstance(r.get("ts"), datetime) else "",
                    "content": (r.get("content") or "")[:100],
                }
                for r in urge_rows[:3]
            ],
        )

    ideas.sort(key=lambda x: -x["score"])
    ideas = ideas[:limit]

    # ---- 6. 标题灵感：为前 3 个选题各生成 3 个标题 ----
    titles: list[dict] = []
    for idea in ideas[:3]:
        kw = idea["meta"].get("keyword") or idea["meta"].get("topic") or idea["title"]
        for tpl in TITLE_TEMPLATES[:3]:
            titles.append({"title": tpl.format(kw=kw), "based_on": idea["title"], "kw": kw})
    return ideas, titles


def build_series(topics: list[dict], limit: int = 3) -> list[dict]:
    """从高参与度话题里归纳可做成系列的方向。"""
    out = []
    for t in topics:
        if t["participants"] >= 4 and t["count"] >= 5:
            out.append(
                {
                    "name": f"{t['name']}系列",
                    "reason": f"{t['participants']} 位成员围绕「{t['name']}」持续讨论（{t['count']} 条），具备系列化基础。",
                    "episodes": [
                        f"{t['name']}入门篇：先把概念讲清楚",
                        f"{t['name']}实测篇：一群人真实体验",
                        f"{t['name']}答疑篇：回答群里的高频疑问",
                    ],
                    "heat": t["heat"],
                }
            )
        if len(out) >= limit:
            break
    return out
