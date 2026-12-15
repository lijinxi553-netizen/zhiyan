"""粉丝需求挖掘：把零散表达聚合成「反复出现的真实需求」，避免单条消息被夸大。"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime

from .keywords import noun_tokens
from .lexicons import (
    NEED_CATEGORIES,
    QUESTION_MARKERS,
    SUGGESTION_MARKERS,
    URGE_MARKERS,
)

CATEGORY_ORDER = ["video", "content", "live", "activity", "merch", "management"]

TITLE_TEMPLATES = {
    "video": "希望看到「{kw}」相关的视频",
    "content": "对「{kw}」的制作细节有明确期待",
    "live": "关于「{kw}」的直播安排被反复询问",
    "activity": "希望参与「{kw}」类活动",
    "merch": "在询问「{kw}」周边",
    "management": "对群内「{kw}」问题有反馈",
}


def _signal_strength(text: str, cat_words: set[str]) -> int:
    hits = sum(1 for w in cat_words if w in text)
    if hits == 0:
        return 0  # 必须至少命中一个该类别的关键词，否则空口建议不会算进任何需求
    has_request = any(w in text for w in SUGGESTION_MARKERS)
    has_urge = any(w in text for w in URGE_MARKERS)
    has_question = any(w in text for w in QUESTION_MARKERS)
    score = hits
    if has_request:
        score += 2
    if has_urge:
        score += 1
    if has_question:
        score += 1
    return score


def build_needs(rows: list[dict], min_hits: int = 2, max_items: int = 10) -> list[dict]:
    """输出需求条目列表（按证据强度排序）。"""
    if not rows:
        return []
    buckets: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        content = (r.get("content") or "").strip()
        if len(content) < 4 or (r.get("msg_type") or "text") != "text":
            continue
        for key, cat in NEED_CATEGORIES.items():
            words = cat["words"]
            strength = _signal_strength(content, words)
            if strength < 3:
                continue
            buckets[key].append({**r, "_strength": strength})

    items: list[dict] = []
    marker_words = SUGGESTION_MARKERS | URGE_MARKERS | {"能不能", "什么时候", "可不可以", "有没有"}
    weak_words = {
        "内容", "视频", "更新", "一期", "两集", "上下", "固定", "好记", "统一", "尽量",
        "东西", "方面", "部分", "情况", "方式", "地方", "感觉", "一般", "正常", "可以",
        "室友", "朋友", "同学", "同事", "老板", "家人", "工资", "钱包", "老鼠", "照片",
    }
    for key in CATEGORY_ORDER:
        msgs = buckets.get(key) or []
        if not msgs:
            continue
        cat_words = NEED_CATEGORIES[key]["words"]
        counter: Counter = Counter()
        variants: dict[str, set] = {}
        for m in msgs:
            content = m.get("content") or ""
            for tok in noun_tokens(content):
                if tok in cat_words or tok in marker_words or tok in weak_words or len(tok) < 2:
                    continue
                counter[tok] += 1
                variants.setdefault(tok, set()).add(content[:18])
        scored = []
        for w, c in counter.items():
            if c < min_hits:
                continue
            share = sum(1 for m in msgs if w in (m.get("content") or "")) / max(len(msgs), 1)
            if share > 0.6:
                continue
            # 说法越多样、出现越多，越可能是真正的需求点
            scored.append((len(variants.get(w) or ()) * 3 + c, w))
        scored.sort(key=lambda x: -x[0])
        candidates = [w for _, w in scored[:3]]

        groups: list[dict] = []
        if candidates:
            for kw in candidates:
                grp = [m for m in msgs if kw in (m.get("content") or "")]
                if len(grp) >= min_hits:
                    groups.append({"kw": kw, "msgs": grp})
        if not groups:
            groups.append({"kw": "", "msgs": msgs, "top": [w for w, _ in counter.most_common(3)]})

        for g in groups:
            grp = g["msgs"]
            participants = {m.get("anon_name") for m in grp}
            hits = len(grp)
            # 置信度：命中次数 + 参与人数共同决定，单人自言自语不会被当成群体需求
            conf = min(0.95, 0.35 + 0.09 * hits + 0.07 * len(participants))
            if len(participants) == 1:
                conf = min(conf, 0.4)
            stamps = [m["ts"] for m in grp if isinstance(m.get("ts"), datetime)]
            examples = []
            seen = set()
            for m in sorted(grp, key=lambda m: -(m.get("_strength") or 0)):
                if len(examples) >= 4:
                    break
                key_txt = (m.get("content") or "")[:20]
                if key_txt in seen:
                    continue
                seen.add(key_txt)
                examples.append(
                    {
                        "id": m.get("id"),
                        "anon": m.get("anon_name"),
                        "ts": m["ts"].strftime("%m-%d %H:%M") if isinstance(m.get("ts"), datetime) else "",
                        "content": (m.get("content") or "")[:110],
                    }
                )
            if g["kw"]:
                title = TITLE_TEMPLATES[key].format(kw=g["kw"])
                keyword = g["kw"]
            else:
                title = f"{NEED_CATEGORIES[key]['label']}方面共 {hits} 条分散诉求"
                keyword = NEED_CATEGORIES[key]["label"]
            items.append(
                {
                    "category": key,
                    "category_label": NEED_CATEGORIES[key]["label"],
                    "title": title,
                    "keyword": keyword,
                    "hits": hits,
                    "participants": len(participants),
                    "confidence": round(conf, 2),
                    "first_seen": min(stamps).strftime("%m-%d") if stamps else "",
                    "last_seen": max(stamps).strftime("%m-%d") if stamps else "",
                    "examples": examples,
                    "strength": round(sum(m.get("_strength") or 0 for m in grp) / max(hits, 1), 2),
                }
            )

    items.sort(key=lambda x: (-x["hits"], -x["participants"]))
    return items[:max_items]


def needs_by_category(items: list[dict]) -> list[dict]:
    result = []
    for key in CATEGORY_ORDER:
        group = [i for i in items if i["category"] == key]
        result.append(
            {
                "key": key,
                "label": NEED_CATEGORIES[key]["label"],
                "desc": NEED_CATEGORIES[key]["desc"],
                "count": len(group),
                "hits": sum(i["hits"] for i in group),
            }
        )
    return result
