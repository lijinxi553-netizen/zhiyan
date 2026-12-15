"""分析接口：多智能体分析任务、工作台快照、AI 群主助手、群公告草稿。"""
from __future__ import annotations

import json
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import AgentTask, Analysis, Group
from ..services.analytics import compute_snapshot
from ..services.assistant import INTENT_LABEL, answer
from ..services.report_builder import latest_result, quick_result

router = APIRouter()


def _history_item(row, group):
    try:
        result = json.loads(row.result_json or '{}')
    except (ValueError, TypeError):
        result = {}
    return {
        'id': row.id, 'group_id': row.group_id, 'group_name': group.name if group else '',
        'status': row.status, 'mode': row.mode, 'depth': row.depth, 'focus': row.focus,
        'created_at': row.created_at.strftime('%Y-%m-%d %H:%M'),
        'duration_ms': row.duration_ms, 'error': row.error,
        'health': (result.get('health') or {}).get('score'),
        'topics': len(result.get('topics') or []), 'actions': len(result.get('actions') or []),
    }


@router.get('/analyses')
def list_analyses(group_id: int | None = None, db: Session = Depends(get_db)):
    statement = select(Analysis).order_by(Analysis.id.desc())
    if group_id is not None:
        statement = statement.where(Analysis.group_id == group_id)
    rows = db.scalars(statement).all()
    return {'items': [_history_item(row, db.get(Group, row.group_id)) for row in rows], 'total': len(rows)}


@router.get('/analyses/{analysis_id}')
@router.get('/analyses/{analysis_id}/result')
def analysis_detail(analysis_id: int, db: Session = Depends(get_db)):
    row = db.get(Analysis, analysis_id)
    if row is None:
        raise HTTPException(404, '这条分析记录不存在。')
    detail = _history_item(row, db.get(Group, row.group_id))
    try:
        detail['result'] = json.loads(row.result_json or '{}')
    except (ValueError, TypeError):
        detail['result'] = {}
        detail['error'] = '历史结果内容无法读取，原始记录已保留。'
    return detail


@router.delete('/analyses/{analysis_id}')
def delete_analysis(analysis_id: int, db: Session = Depends(get_db)):
    row = db.get(Analysis, analysis_id)
    if row is None:
        raise HTTPException(404, '这条分析记录不存在。')
    db.delete(row)
    db.commit()
    return {'ok': True}


# --------------------------------------------------------------------------- 分析任务


class AnalysisIn(BaseModel):
    group_id: int
    depth: str = "standard"
    focus: str = ""
    range_days: int = 0


# --------------------------------------------------------------------------- 工作台


@router.get("/groups/{group_id}/dashboard")
def dashboard(group_id: int, days: int = 0, db: Session = Depends(get_db)):
    group = db.get(Group, group_id)
    if not group:
        raise HTTPException(404, "社群不存在。")
    snapshot = compute_snapshot(db, group, days)
    latest = latest_result(db, group_id)
    result = (
        {
            "id": latest.get("_analysis_id"),
            "meta": latest.get("meta"),
            "summary": latest.get("summary"),
            "health": latest.get("health"),
            "emotion": latest.get("emotion"),
            "topics": (latest.get("topics") or [])[:5],
            "needs": (latest.get("needs") or [])[:4],
            "actions": (latest.get("actions") or [])[:4],
            "issues": latest.get("issues"),
        }
        if latest
        else None
    )
    # 社群健康度不该依赖「必须跑过一次 AI 分析」：没有成功的历史分析
    # （或那次样本不足没算出分数）时，直接按当前消息实时算一份基础结果，
    # 让工作台卡片立即有分，而不是长期停在「运行 AI 分析后生成」。
    if result is None or not (result.get("health") or {}).get("available"):
        quick = quick_result(db, group, days)
        if quick.get("available") and (quick.get("health") or {}).get("available"):
            result = {
                "id": (latest or {}).get("_analysis_id"),
                "meta": quick.get("meta"),
                "summary": quick.get("summary"),
                "health": quick.get("health"),
                "emotion": quick.get("emotion"),
                "topics": (quick.get("topics") or [])[:5],
                "needs": (quick.get("needs") or [])[:4],
                "actions": (quick.get("actions") or [])[:4],
                "issues": quick.get("issues"),
            }
    return {"snapshot": snapshot, "latest": result}


class AskIn(BaseModel):
    question: str
    days: int = 0


@router.post("/groups/{group_id}/assistant")
def ask(group_id: int, payload: AskIn, db: Session = Depends(get_db)):
    group = db.get(Group, group_id)
    if not group:
        raise HTTPException(404, "社群不存在。")
    question = (payload.question or "").strip()
    if not question:
        raise HTTPException(400, "请输入你的问题。")
    if not group.msg_count:
        raise HTTPException(400, "该社群还没有聊天记录，请先导入群聊文件或加载演示数据。")
    result = answer(db, group, question, days=payload.days)
    result["question"] = question
    result["ts"] = datetime.now().strftime("%H:%M:%S")
    return result


# --------------------------------------------------------------------------- 群公告草稿


class AnnounceIn(BaseModel):
    topic: str = ""
    tone: str = "warm"


@router.post("/groups/{group_id}/announcement")
def announcement(group_id: int, payload: AnnounceIn, db: Session = Depends(get_db)):
    group = db.get(Group, group_id)
    if not group:
        raise HTTPException(404, "社群不存在。")
    result = latest_result(db, group_id) or quick_result(db, group)
    if not result.get("available", True):
        raise HTTPException(400, "还没有可用的分析结果，请先生成分析。")

    faq = (result.get("issues") or {}).get("faq") or []
    actions = result.get("actions") or []
    needs = result.get("needs") or []
    topics = result.get("topics") or []
    topic = payload.topic.strip()

    lines = [f"【{group.name} · 群公告】", ""]
    if topic:
        lines.append(f"大家好，这里是关于「{topic}」的统一说明：")
    else:
        lines.append("大家好，最近群里聊的内容我都有看，这里做一个统一回复：")
    lines.append("")
    if faq:
        lines.append("一、大家问得最多的问题")
        for i, f in enumerate(faq[:3], 1):
            lines.append(f"{i}. 关于「{f['keyword']}」：目前的情况我先同步到这里，后续有进度我会在群里更新。")
        lines.append("")
    useful_actions = [a for a in actions if a.get("category") in ("沟通", "运营", "内容", "直播")][:3]
    if useful_actions:
        lines.append("二、接下来的安排")
        for i, a in enumerate(useful_actions, 1):
            lines.append(f"{i}. {a['title']}——{a.get('detail', '')}")
        lines.append("")
    if needs:
        lines.append("三、我记住的诉求")
        for n in needs[:3]:
            lines.append(f"· {n['title']}")
        lines.append("")
    if topics:
        lines.append(f"另外，最近大家聊得最多的是「{topics[0]['name']}」，这个话题我会认真考虑做一期内容。")
        lines.append("")
    lines.append("感谢大家一直在群里聊天、提建议，你们的每条消息我都有看。")
    lines.append("—— 群主")

    return {
        "content": "\n".join(lines),
        "topic": topic,
        "basis": {
            "faq": len(faq),
            "actions": len(actions),
            "needs": len(needs),
            "topics": len(topics),
        },
        "mode": (result.get("meta") or {}).get("mode", "basic"),
    }
