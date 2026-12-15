"""违规排查：从已导入的群聊里按规则筛可疑发言。"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from fastapi import APIRouter, HTTPException
from sqlalchemy.orm import Session

from ..database import SessionLocal
from ..models import Group, Member, Message, RiskRule

router = APIRouter()

RULES: list[dict] = [
    {"key": "ad", "level": "high", "label": "广告 / 引流",
     "why": "拉人、导流、私聊成交，群里最容易招黑的一类",
     "words": ["加群", "加v", "加V", "私聊", "扫码", "低价", "代充", "接单", "淘宝", "拼多多", "公众号", "vx", "wx号"]},
    {"key": "scam", "level": "high", "label": "诈骗 / 刷单",
     "why": "兼职返利、刷单、中奖这类，十有八九是坑",
     "words": ["刷单", "返利", "兼职", "日结", "中奖", "稳赚", "投资", "博彩", "下注", "赌"]},
    {"key": "abuse", "level": "mid", "label": "辱骂 / 攻击",
     "why": "对人不客气的话，容易把群聊气氛带崩",
     "words": ["傻逼", "傻b", "狗东西", "废物", "去死", "脑子有病", "垃圾人", "滚吧"]},
    {"key": "nsfw", "level": "mid", "label": "擦边 / 涉黄",
     "why": "容易被平台判定风险，也影响新人观感",
     "words": ["涩涩", "色图", "裸", "开车", "约炮", "黄色"]},
    {"key": "privacy", "level": "mid", "label": "隐私泄露",
     "why": "手机号、住址、身份证这类信息一旦发出去收不回",
     "words": ["身份证", "手机号", "住址", "家庭地址", "银行卡"]},
    {"key": "link", "level": "low", "label": "外部链接",
     "why": "群里的外链，点开前最好确认一下来源",
     "words": [], "regex": r"https?://|t\.cn/|b23\.tv/"},
]


def _custom_rules(db: Session) -> list[dict]:
    """启用中的自定义敏感词；停用后不参与排查。"""
    out = []
    for rule in db.query(RiskRule).filter(RiskRule.enabled == True).all():  # noqa: E712
        words = [w.strip() for w in (rule.keyword or "").replace("，", ",").split(",") if w.strip()]
        if not words:
            continue
        out.append({
            "key": f"custom-{rule.id}",
            "level": rule.level if rule.level in ("high", "mid", "low") else "mid",
            "label": rule.name,
            "why": rule.note or "管理员添加的敏感词规则",
            "words": words,
        })
    return out


def _pick(db: Session, group_id: int | None) -> Group | None:
    if group_id:
        g = db.get(Group, group_id)
        if g:
            return g
    return (
        db.query(Group).filter(Group.is_demo == False).order_by(Group.msg_count.desc()).first()  # noqa: E712
        or db.query(Group).first()
    )


@router.get("/risk/report")
def risk_report(group_id: int | None = None, days: int = 60, per_rule: int = 20):
    with SessionLocal() as db:
        g = _pick(db, group_id)
        if not g:
            raise HTTPException(404, "还没有社群数据")
        end = g.last_msg_at or datetime.now()
        if isinstance(end, str):
            end = datetime.strptime(end[:19], "%Y-%m-%d %H:%M:%S")
        start = end - timedelta(days=days)

        rows = (
            db.query(Message, Member)
            .join(Member, Message.member_id == Member.id, isouter=True)
            .filter(Message.group_id == g.id, Message.ts >= start, Message.ts <= end)
            .order_by(Message.ts.desc())
            .all()
        )

        rule_set = RULES + _custom_rules(db)
        buckets = {r["key"]: [] for r in rule_set}
        for msg, mem in rows:
            text = msg.content or ""
            if not text:
                continue
            low = text.lower()
            for r in rule_set:
                hit = False
                if r.get("regex"):
                    hit = bool(re.search(r["regex"], text, re.I))
                if not hit:
                    hit = any(w.lower() in low for w in r["words"])
                if hit and len(buckets[r["key"]]) < per_rule:
                    buckets[r["key"]].append({
                        "id": msg.id,
                        "name": (mem.display_name if mem else msg.anon_name) or "群友",
                        "text": text[:160],
                        "ts": str(msg.ts)[:16],
                    })

        # 刷屏：同一人 10 分钟内 >= 12 条
        spam: list[dict] = []
        by_member: dict[int, list] = {}
        for msg, mem in rows:
            by_member.setdefault(msg.member_id or 0, []).append((msg, mem))
        for mid, items in by_member.items():
            if len(items) < 12:
                continue
            items.sort(key=lambda x: x[0].ts)
            for i in range(len(items) - 11):
                a, _ = items[i]
                b, bm = items[i + 11]
                if isinstance(a.ts, str):
                    ta = datetime.strptime(a.ts[:19], "%Y-%m-%d %H:%M:%S")
                else:
                    ta = a.ts
                if isinstance(b.ts, str):
                    tb = datetime.strptime(b.ts[:19], "%Y-%m-%d %H:%M:%S")
                else:
                    tb = b.ts
                if (tb - ta).total_seconds() <= 600:
                    spam.append({
                        "id": b.id,
                        "name": (bm.display_name if bm else "群友") or "群友",
                        "text": f"10 分钟内连发 12+ 条（最后一条：{(b.content or '')[:60]}）",
                        "ts": str(b.ts)[:16],
                    })
                    break
            if len(spam) >= 20:
                break

        rules = []
        for r in rule_set:
            rules.append({
                "key": r["key"],
                "level": r["level"],
                "label": r["label"],
                "why": r["why"],
                "count": len(buckets[r["key"]]),
                "hits": buckets[r["key"]][:per_rule],
            })
        rules.append({
            "key": "spam", "level": "mid", "label": "刷屏",
            "why": "短时间内高频发言，容易被群友屏蔽",
            "count": len(spam), "hits": spam[:20],
        })

        return {
            "group": {"id": g.id, "name": g.name, "msg_count": g.msg_count},
            "window": {"days": days, "from": start.strftime("%Y-%m-%d"), "to": end.strftime("%Y-%m-%d")},
            "rules": rules,
            "summary": {
                "scanned": len(rows),
                "flagged": sum(r["count"] for r in rules),
                "high": sum(r["count"] for r in rules if r["level"] == "high"),
            },
        }


@router.get("/risk/keywords")
def risk_keywords():
    with SessionLocal() as db:
        custom = _custom_rules(db)
    items = [
        {"key": r["key"], "label": r["label"], "level": r["level"], "words": r["words"],
         "regex": r.get("regex", ""), "custom": False}
        for r in RULES
    ]
    items += [
        {"key": r["key"], "label": r["label"], "level": r["level"], "words": r["words"],
         "regex": "", "custom": True}
        for r in custom
    ]
    return {"items": items, "custom_count": len(custom)}
