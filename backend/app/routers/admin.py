"""管理功能接口：社群、消息筛选、敏感词、导入记录、意见反馈、违规处理。

设计原则：
- 只新增表，不改已有表结构；已有接口（/groups、/groups/{id}/messages 等）继续复用。
- 敏感词启用后参与原有 /risk/report；停用即不参与，内置规则始终保留。
- 违规处理记录按 (group_id, message_id, rule_key) 去重，重复生成不会产生多条。
"""
from __future__ import annotations

import json
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Feedback, Group, ImportLog, Member, Message, RiskRule, ViolationCase
from .risk import RULES

router = APIRouter()

LEVELS = {"high", "mid", "low"}
CASE_STATUS = {"pending", "handled", "false_positive"}
FEEDBACK_STATUS = {"open", "replied", "closed"}


def _fmt(dt) -> str:
    return str(dt)[:16] if dt else ""


def _rule_payload(r: RiskRule) -> dict:
    return {
        "id": r.id,
        "name": r.name,
        "keyword": r.keyword,
        "level": r.level,
        "enabled": bool(r.enabled),
        "note": r.note or "",
        "hit_count": r.hit_count or 0,
        "created_at": _fmt(r.created_at),
        "updated_at": _fmt(r.updated_at),
    }


def _case_payload(c: ViolationCase) -> dict:
    return {
        "id": c.id,
        "group_id": c.group_id,
        "message_id": c.message_id,
        "rule_key": c.rule_key,
        "rule_name": c.rule_name,
        "level": c.level,
        "snippet": c.snippet,
        "anon_name": c.anon_name,
        "msg_ts": _fmt(c.msg_ts),
        "status": c.status,
        "note": c.note or "",
        "created_at": _fmt(c.created_at),
        "updated_at": _fmt(c.updated_at),
    }


def _feedback_payload(f: Feedback) -> dict:
    return {
        "id": f.id,
        "title": f.title,
        "content": f.content,
        "contact": f.contact or "",
        "source": f.source or "web",
        "status": f.status,
        "reply": f.reply or "",
        "replied_at": _fmt(f.replied_at),
        "created_at": _fmt(f.created_at),
        "updated_at": _fmt(f.updated_at),
    }


# ---------------- 概览 ----------------

@router.get("/admin/overview")
def overview(db: Session = Depends(get_db)):
    return {
        "groups": db.scalar(select(func.count(Group.id))) or 0,
        "messages": db.scalar(select(func.count(Message.id))) or 0,
        "rules": db.scalar(select(func.count(RiskRule.id))) or 0,
        "rules_enabled": db.scalar(select(func.count(RiskRule.id)).where(RiskRule.enabled == True)) or 0,  # noqa: E712
        "imports": db.scalar(select(func.count(ImportLog.id))) or 0,
        "feedback_open": db.scalar(select(func.count(Feedback.id)).where(Feedback.status == "open")) or 0,
        "cases_pending": db.scalar(select(func.count(ViolationCase.id)).where(ViolationCase.status == "pending")) or 0,
    }


# ---------------- 社群管理 ----------------

@router.get("/admin/groups")
def admin_groups(q: str = "", db: Session = Depends(get_db)):
    """本地记录分组 +（可选的）QQ 实际群，明确区分来源。"""
    stmt = select(Group).order_by(Group.msg_count.desc(), Group.id)
    if q.strip():
        stmt = stmt.where(Group.name.like(f"%{q.strip()}%"))
    local = [
        {
            "id": g.id,
            "name": g.name,
            "description": g.description or "",
            "platform": g.platform,
            "is_demo": bool(g.is_demo),
            "msg_count": g.msg_count or 0,
            "member_count": g.member_count or 0,
            "last_msg_at": _fmt(g.last_msg_at),
            "source": "本地记录",
        }
        for g in db.scalars(stmt).all()
    ]
    qq_groups: list[dict] = []
    qq_error = ""
    try:
        from ..services import napcat
        if napcat.online():
            for item in napcat.groups():
                name = str(item.get("name") or item.get("group_name") or "")
                if q.strip() and q.strip() not in name:
                    continue
                qq_groups.append({"id": str(item.get("id") or item.get("group_id") or ""), "name": name,
                                  "source": "QQ 实际群"})
    except Exception as exc:  # QQ 未登录/容器未启动时不影响页面
        qq_error = str(exc)[:120]
    return {"local": local, "qq": qq_groups, "qq_error": qq_error}


# ---------------- 导入记录 ----------------

@router.get("/admin/imports")
def admin_imports(group_id: int | None = None, limit: int = Query(50, ge=1, le=200), db: Session = Depends(get_db)):
    stmt = select(ImportLog).order_by(ImportLog.created_at.desc()).limit(limit)
    if group_id:
        stmt = select(ImportLog).where(ImportLog.group_id == group_id).order_by(ImportLog.created_at.desc()).limit(limit)
    rows = db.scalars(stmt).all()
    names = {g.id: g.name for g in db.scalars(select(Group)).all()}
    items = []
    for r in rows:
        try:
            warnings = json.loads(r.warnings_json or "[]")
        except ValueError:
            warnings = []
        items.append({
            "id": r.id,
            "group_id": r.group_id,
            "group_name": names.get(r.group_id, ""),
            "filename": r.filename,
            "file_format": r.file_format,
            "status": r.status,
            "total_rows": r.total_rows,
            "imported_rows": r.imported_rows,
            "duplicate_rows": r.duplicate_rows,
            "skipped_rows": r.skipped_rows,
            "created_at": _fmt(r.created_at),
            "error": r.error or "",
            "warnings": warnings[:5] if isinstance(warnings, list) else [],
        })
    failed = sum(1 for i in items if i["status"] == "failed")
    partial = sum(1 for i in items if i["status"] == "partial")
    return {"items": items, "total": len(items), "failed": failed, "partial": partial}


# ---------------- 敏感词管理 ----------------

class RuleIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    keyword: str = Field(min_length=1, max_length=120)
    level: str = "mid"
    enabled: bool = True
    note: str = ""


@router.get("/admin/risk-rules")
def list_rules(q: str = "", enabled: str = "", level: str = "", db: Session = Depends(get_db)):
    stmt = select(RiskRule).order_by(RiskRule.enabled.desc(), RiskRule.id.desc())
    if q.strip():
        stmt = stmt.where((RiskRule.name.like(f"%{q.strip()}%")) | (RiskRule.keyword.like(f"%{q.strip()}%")))
    if enabled in ("0", "1"):
        stmt = stmt.where(RiskRule.enabled == (enabled == "1"))
    if level in LEVELS:
        stmt = stmt.where(RiskRule.level == level)
    items = [_rule_payload(r) for r in db.scalars(stmt).all()]
    return {
        "items": items,
        "total": len(items),
        "builtin": [{"key": r["key"], "label": r["label"], "level": r["level"], "words": r["words"]} for r in RULES],
    }


@router.post("/admin/risk-rules")
def create_rule(payload: RuleIn, db: Session = Depends(get_db)):
    if payload.level not in LEVELS:
        raise HTTPException(400, "风险等级只能是 high / mid / low")
    exists = db.scalar(select(RiskRule).where(RiskRule.name == payload.name.strip()))
    if exists:
        raise HTTPException(400, "同名的敏感词规则已经存在，换个名字或直接修改它")
    rule = RiskRule(name=payload.name.strip(), keyword=payload.keyword.strip(), level=payload.level,
                    enabled=payload.enabled, note=payload.note.strip())
    db.add(rule)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(400, "保存失败：规则重复，请刷新后重试")
    db.refresh(rule)
    return _rule_payload(rule)


class RulePatch(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    keyword: str | None = Field(default=None, max_length=120)
    level: str | None = None
    enabled: bool | None = None
    note: str | None = None


@router.patch("/admin/risk-rules/{rule_id}")
def update_rule(rule_id: int, payload: RulePatch, db: Session = Depends(get_db)):
    rule = db.get(RiskRule, rule_id)
    if not rule:
        raise HTTPException(404, "没有这条敏感词规则")
    data = payload.model_dump(exclude_unset=True)
    if data.get("level") and data["level"] not in LEVELS:
        raise HTTPException(400, "风险等级只能是 high / mid / low")
    if data.get("name"):
        data["name"] = data["name"].strip()
        dup = db.scalar(select(RiskRule).where(RiskRule.name == data["name"], RiskRule.id != rule_id))
        if dup:
            raise HTTPException(400, "已经有同名规则了")
    if data.get("keyword"):
        data["keyword"] = data["keyword"].strip()
    for key, value in data.items():
        setattr(rule, key, value)
    rule.updated_at = datetime.now()
    db.commit()
    db.refresh(rule)
    return _rule_payload(rule)


@router.delete("/admin/risk-rules/{rule_id}")
def delete_rule(rule_id: int, db: Session = Depends(get_db)):
    rule = db.get(RiskRule, rule_id)
    if not rule:
        raise HTTPException(404, "这条规则可能已经被删除了，刷新看看")
    db.delete(rule)
    db.commit()
    return {"ok": True, "deleted": rule_id, "message": "已删除，历史违规记录保留"}


class RuleTest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


@router.post("/admin/risk-rules/test")
def test_rule(payload: RuleTest, db: Session = Depends(get_db)):
    """输入一段文字，看命中了哪些自定义敏感词（只在启用中的规则里找）。"""
    text = payload.text
    low = text.lower()
    hits = []
    for r in db.scalars(select(RiskRule).where(RiskRule.enabled == True)).all():  # noqa: E712
        words = [w.strip() for w in r.keyword.replace("，", ",").split(",") if w.strip()]
        matched = [w for w in words if w.lower() in low]
        if matched:
            hits.append({"rule_id": r.id, "rule_name": r.name, "level": r.level, "matched": matched})
    builtin = []
    for r in RULES:
        matched = [w for w in r["words"] if w.lower() in low]
        if r.get("regex"):
            import re
            if re.search(r["regex"], text, re.I):
                matched.append(r["regex"])
        if matched:
            builtin.append({"rule_key": r["key"], "rule_name": r["label"], "level": r["level"], "matched": matched})
    return {"text": text[:200], "custom": hits, "builtin": builtin, "total": len(hits) + len(builtin)}


# ---------------- 意见反馈 ----------------

class FeedbackIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    content: str = Field(min_length=1, max_length=4000)
    contact: str = Field(default="", max_length=120)
    source: str = "web"


@router.post("/admin/feedback")
def create_feedback(payload: FeedbackIn, db: Session = Depends(get_db)):
    item = Feedback(title=payload.title.strip(), content=payload.content.strip(),
                    contact=payload.contact.strip(), source=payload.source or "web")
    db.add(item)
    db.commit()
    db.refresh(item)
    return _feedback_payload(item)


@router.get("/admin/feedback")
def list_feedback(page: int = Query(1, ge=1), size: int = Query(10, ge=1, le=100),
                  status: str = "", q: str = "", db: Session = Depends(get_db)):
    stmt = select(Feedback)
    count_stmt = select(func.count(Feedback.id))
    if status in FEEDBACK_STATUS:
        stmt = stmt.where(Feedback.status == status)
        count_stmt = count_stmt.where(Feedback.status == status)
    if q.strip():
        like = f"%{q.strip()}%"
        cond = (Feedback.title.like(like)) | (Feedback.content.like(like))
        stmt = stmt.where(cond)
        count_stmt = count_stmt.where(cond)
    total = db.scalar(count_stmt) or 0
    rows = db.scalars(stmt.order_by(Feedback.created_at.desc()).offset((page - 1) * size).limit(size)).all()
    return {"items": [_feedback_payload(f) for f in rows], "total": total, "page": page, "size": size}


@router.get("/admin/feedback/{item_id}")
def feedback_detail(item_id: int, db: Session = Depends(get_db)):
    item = db.get(Feedback, item_id)
    if not item:
        raise HTTPException(404, "这条反馈不存在")
    return _feedback_payload(item)


class FeedbackReply(BaseModel):
    reply: str = Field(default="", max_length=4000)
    status: str = "replied"


@router.patch("/admin/feedback/{item_id}")
def feedback_reply(item_id: int, payload: FeedbackReply, db: Session = Depends(get_db)):
    item = db.get(Feedback, item_id)
    if not item:
        raise HTTPException(404, "这条反馈不存在")
    if payload.status not in FEEDBACK_STATUS:
        raise HTTPException(400, "状态只能是 open / replied / closed")
    if payload.status == "replied" and not payload.reply.strip():
        raise HTTPException(400, "回复内容不能为空")
    item.reply = payload.reply.strip()
    item.status = payload.status
    if payload.reply.strip():
        item.replied_at = datetime.now()
    item.updated_at = datetime.now()
    db.commit()
    db.refresh(item)
    return _feedback_payload(item)


# ---------------- 违规处理记录 ----------------

class CaseIn(BaseModel):
    group_id: int
    message_id: int
    rule_key: str = ""
    rule_name: str = ""
    level: str = "mid"
    snippet: str = ""
    anon_name: str = ""
    msg_ts: str | None = None


@router.post("/admin/violations")
def create_case(payload: CaseIn, db: Session = Depends(get_db)):
    """从违规排查的命中项生成处理记录；同一消息同一规则只会有一条。"""
    existing = db.scalar(select(ViolationCase).where(
        ViolationCase.group_id == payload.group_id,
        ViolationCase.message_id == payload.message_id,
        ViolationCase.rule_key == payload.rule_key,
    ))
    if existing:
        return {**_case_payload(existing), "duplicated": True, "message": "这条已经处理记录里有了"}
    msg = db.get(Message, payload.message_id)
    if not msg:
        raise HTTPException(404, "找不到这条消息，可能已经被删除")
    ts = msg.ts
    if payload.msg_ts:
        try:
            ts = datetime.fromisoformat(payload.msg_ts)
        except ValueError:
            pass
    case = ViolationCase(
        group_id=payload.group_id, message_id=payload.message_id, rule_key=payload.rule_key[:40],
        rule_name=(payload.rule_name or payload.rule_key)[:80], level=payload.level if payload.level in LEVELS else "mid",
        snippet=(payload.snippet or msg.content or "")[:300], anon_name=payload.anon_name or msg.anon_name,
        msg_ts=ts,
    )
    db.add(case)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        again = db.scalar(select(ViolationCase).where(
            ViolationCase.group_id == payload.group_id,
            ViolationCase.message_id == payload.message_id,
            ViolationCase.rule_key == payload.rule_key,
        ))
        return {**_case_payload(again), "duplicated": True, "message": "这条已经处理记录里有了"}
    db.refresh(case)
    if payload.rule_key.startswith("custom-"):
        try:
            rule_id = int(payload.rule_key.split("-", 1)[1])
        except (IndexError, ValueError):
            rule_id = 0
        rule = db.get(RiskRule, rule_id) if rule_id else None
        if rule:
            rule.hit_count = (rule.hit_count or 0) + 1
            db.commit()
    return {**_case_payload(case), "duplicated": False, "message": "已加入待处理"}


@router.get("/admin/violations")
def list_cases(group_id: int | None = None, status: str = "", level: str = "",
               page: int = Query(1, ge=1), size: int = Query(10, ge=1, le=100),
               db: Session = Depends(get_db)):
    stmt = select(ViolationCase)
    count_stmt = select(func.count(ViolationCase.id))
    if group_id:
        stmt = stmt.where(ViolationCase.group_id == group_id)
        count_stmt = count_stmt.where(ViolationCase.group_id == group_id)
    if status in CASE_STATUS:
        stmt = stmt.where(ViolationCase.status == status)
        count_stmt = count_stmt.where(ViolationCase.status == status)
    if level in LEVELS:
        stmt = stmt.where(ViolationCase.level == level)
        count_stmt = count_stmt.where(ViolationCase.level == level)
    total = db.scalar(count_stmt) or 0
    rows = db.scalars(stmt.order_by(ViolationCase.created_at.desc()).offset((page - 1) * size).limit(size)).all()
    groups = {g.id: g.name for g in db.scalars(select(Group)).all()}
    items = [{**_case_payload(c), "group_name": groups.get(c.group_id, "")} for c in rows]
    return {"items": items, "total": total, "page": page, "size": size}


class CasePatch(BaseModel):
    status: str | None = None
    note: str | None = None


@router.patch("/admin/violations/{case_id}")
def update_case(case_id: int, payload: CasePatch, db: Session = Depends(get_db)):
    case = db.get(ViolationCase, case_id)
    if not case:
        raise HTTPException(404, "这条处理记录不存在")
    if payload.status is not None:
        if payload.status not in CASE_STATUS:
            raise HTTPException(400, "状态只能是 pending / handled / false_positive")
        case.status = payload.status
    if payload.note is not None:
        case.note = payload.note[:1000]
    case.updated_at = datetime.now()
    db.commit()
    db.refresh(case)
    return _case_payload(case)


@router.delete("/admin/violations/{case_id}")
def delete_case(case_id: int, db: Session = Depends(get_db)):
    case = db.get(ViolationCase, case_id)
    if not case:
        raise HTTPException(404, "这条处理记录不存在")
    db.delete(case)
    db.commit()
    return {"ok": True, "deleted": case_id}


@router.get("/admin/members")
def admin_members(group_id: int, db: Session = Depends(get_db)):
    rows = db.scalars(select(Member).where(Member.group_id == group_id).order_by(Member.msg_count.desc()).limit(300)).all()
    return {"items": [{"anon_name": m.anon_name, "display_name": m.display_name or m.anon_name, "msg_count": m.msg_count} for m in rows]}
