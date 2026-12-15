"""核心接口：系统信息、社群管理、设置、演示数据。"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import APP_NAME, APP_SLOGAN, APP_SUBTITLE, BASIC_MODE_BANNER, SAMPLES_DIR, VERSION
from ..database import get_db
from ..models import Analysis, Favorite, Group, ImportLog, Member, Message, Report, Setting, TodoItem
from ..services import demo as demo_service
from ..services.llm import get_llm_config, save_llm_config, test_connection

router = APIRouter()


# --------------------------------------------------------------------------- 系统


@router.get("/system/info")
def system_info(db: Session = Depends(get_db)):
    cfg = get_llm_config(db)
    group_count = db.scalar(select(func.count(Group.id))) or 0
    msg_count = db.scalar(select(func.count(Message.id))) or 0
    return {
        "app": APP_NAME,
        "subtitle": APP_SUBTITLE,
        "slogan": APP_SLOGAN,
        "version": VERSION,
        "llm": cfg.masked(),
        "banner": "" if cfg.usable else BASIC_MODE_BANNER,
        "stats": {"groups": group_count, "messages": msg_count},
        "server_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


class LLMSettingIn(BaseModel):
    base_url: str | None = None
    api_key: str | None = None
    model: str | None = None
    enabled: bool | None = None


@router.get("/settings/llm")
def read_llm(db: Session = Depends(get_db)):
    cfg = get_llm_config(db)
    return cfg.masked()


@router.post("/settings/llm")
def write_llm(payload: LLMSettingIn, db: Session = Depends(get_db)):
    cfg = save_llm_config(db, payload.base_url, payload.api_key, payload.model, payload.enabled)
    return cfg.masked()


@router.post("/settings/llm/test")
def test_llm(db: Session = Depends(get_db)):
    cfg = get_llm_config(db)
    return test_connection(cfg)


# --------------------------------------------------------------------------- 社群


class GroupIn(BaseModel):
    name: str
    description: str = ""
    platform: str = "QQ"


@router.get("/groups")
def list_groups(db: Session = Depends(get_db)):
    out = []
    for g in db.scalars(select(Group).order_by(Group.created_at.asc())).all():
        latest = db.scalars(
            select(Analysis).where(Analysis.group_id == g.id, Analysis.status == "success").order_by(Analysis.id.desc()).limit(1)
        ).first()
        reports = db.scalar(select(func.count(Report.id)).where(Report.group_id == g.id)) or 0
        out.append(
            {
                "id": g.id,
                "name": g.name,
                "platform": g.platform,
                "description": g.description,
                "is_demo": g.is_demo,
                "color": g.color,
                "msg_count": g.msg_count,
                "member_count": g.member_count,
                "day_count": g.day_count,
                "first_msg_at": g.first_msg_at.strftime("%Y-%m-%d") if g.first_msg_at else None,
                "last_msg_at": g.last_msg_at.strftime("%Y-%m-%d %H:%M") if g.last_msg_at else None,
                "created_at": g.created_at.strftime("%Y-%m-%d %H:%M"),
                "reports": reports,
                "latest_analysis": (
                    {
                        "id": latest.id,
                        "created_at": latest.created_at.strftime("%Y-%m-%d %H:%M"),
                        "mode": latest.mode,
                        "health_score": _health_score(latest),
                    }
                    if latest
                    else None
                ),
            }
        )
    return {"items": out, "total": len(out)}


def _health_score(analysis: Analysis):
    try:
        data = json.loads(analysis.result_json or "{}")
        return (data.get("health") or {}).get("score")
    except Exception:  # noqa: BLE001
        return None


@router.post("/groups")
def create_group(payload: GroupIn, db: Session = Depends(get_db)):
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(400, "社群名称不能为空。")
    g = Group(name=name, description=payload.description, platform=payload.platform or "QQ")
    db.add(g)
    db.commit()
    db.refresh(g)
    return {"id": g.id, "name": g.name}


@router.patch("/groups/{group_id}")
def update_group(group_id: int, payload: GroupIn, db: Session = Depends(get_db)):
    g = db.get(Group, group_id)
    if not g:
        raise HTTPException(404, "社群不存在。")
    g.name = payload.name.strip() or g.name
    g.description = payload.description
    db.commit()
    return {"id": g.id, "name": g.name}


@router.delete("/groups/{group_id}")
def delete_group(group_id: int, db: Session = Depends(get_db)):
    g = db.get(Group, group_id)
    if not g:
        raise HTTPException(404, "社群不存在。")
    from ..models import AgentTask

    analysis_ids = [a.id for a in db.scalars(select(Analysis).where(Analysis.group_id == group_id)).all()]
    if analysis_ids:
        db.query(AgentTask).filter(AgentTask.analysis_id.in_(analysis_ids)).delete(synchronize_session=False)
    db.query(Message).filter(Message.group_id == group_id).delete(synchronize_session=False)
    db.query(Member).filter(Member.group_id == group_id).delete(synchronize_session=False)
    db.query(ImportLog).filter(ImportLog.group_id == group_id).delete(synchronize_session=False)
    db.query(Analysis).filter(Analysis.group_id == group_id).delete(synchronize_session=False)
    db.query(Report).filter(Report.group_id == group_id).delete(synchronize_session=False)
    db.query(Favorite).filter(Favorite.group_id == group_id).delete(synchronize_session=False)
    db.query(TodoItem).filter(TodoItem.group_id == group_id).delete(synchronize_session=False)
    db.delete(g)
    db.commit()
    return {"ok": True}


@router.get("/groups/{group_id}/members")
def group_members(group_id: int, db: Session = Depends(get_db)):
    members = db.scalars(
        select(Member).where(Member.group_id == group_id).order_by(Member.msg_count.desc())
    ).all()
    return {
        "items": [
            {
                "anon": m.anon_name,
                "display": m.display_name,
                "msg_count": m.msg_count,
                "is_core": m.is_core,
                "first_at": m.first_at.strftime("%Y-%m-%d") if m.first_at else None,
                "last_at": m.last_at.strftime("%Y-%m-%d %H:%M") if m.last_at else None,
            }
            for m in members
        ],
        "total": len(members),
    }


# --------------------------------------------------------------------------- 演示数据


@router.get("/demo/status")
def demo_status(db: Session = Depends(get_db)):
    groups = db.scalars(select(Group).where(Group.is_demo.is_(True))).all()
    return {
        "loaded": len(groups) > 0,
        "groups": [{"id": g.id, "name": g.name, "msg_count": g.msg_count} for g in groups],
        "samples": demo_service.list_samples(),
    }


class DemoIn(BaseModel):
    force: bool = False


@router.post("/demo/load")
def load_demo(payload: DemoIn | None = None, db: Session = Depends(get_db)):
    try:
        result = demo_service.load_demo_data(db, force=bool(payload and payload.force))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, f"演示数据加载失败：{exc}") from exc
    return result


@router.delete("/demo")
def reset_demo(db: Session = Depends(get_db)):
    return demo_service.clear_demo_data(db)


# --------------------------------------------------------------------------- 示例文件


@router.get("/samples")
def samples():
    return {"items": demo_service.list_samples()}


@router.get("/samples/{name}")
def download_sample(name: str):
    from fastapi.responses import FileResponse

    safe = Path(name).name
    path = SAMPLES_DIR / safe
    if not path.exists():
        raise HTTPException(404, "示例文件不存在。")
    return FileResponse(str(path), filename=safe, media_type="application/octet-stream")
