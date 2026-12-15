"""报告接口：生成、列表、详情、导出（Markdown / Word / PDF）。"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Group, Report
from ..services import exporter
from ..services.report_builder import KIND_META, build_report, latest_result

router = APIRouter()


class ReportIn(BaseModel):
    group_id: int
    kind: str = "weekly"
    depth: str = "standard"
    analysis_id: int | None = None
    focus: str = ""


@router.post("/reports")
def create_report(payload: ReportIn, db: Session = Depends(get_db)):
    group = db.get(Group, payload.group_id)
    if not group:
        raise HTTPException(404, "社群不存在。")
    if not group.msg_count:
        raise HTTPException(400, "该社群还没有聊天记录，请先导入。")
    kind = payload.kind if payload.kind in KIND_META else "weekly"
    depth = payload.depth if payload.depth in ("brief", "standard", "deep") else "standard"

    result = None
    if payload.analysis_id:
        from ..models import Analysis

        a = db.get(Analysis, payload.analysis_id)
        if a and a.status == "success":
            import json

            result = json.loads(a.result_json)
            result["_analysis_id"] = a.id
    if result is None:
        result = latest_result(db, group.id)

    try:
        built = build_report(db, group, kind=kind, depth=depth, result=result, focus=payload.focus)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    report = Report(
        group_id=group.id,
        analysis_id=(result or {}).get("_analysis_id"),
        kind=kind,
        depth=depth,
        title=built["title"],
        summary=built["summary"],
        content_md=built["content_md"],
        mode=built["mode"],
        period_start=datetime.fromisoformat(built["period"]["start"]),
        period_end=datetime.fromisoformat(built["period"]["end"]),
    )
    db.add(report)
    db.commit()
    db.refresh(report)
    return _detail(report, group)


def _detail(r: Report, group: Group | None) -> dict:
    return {
        "id": r.id,
        "group_id": r.group_id,
        "group_name": group.name if group else "",
        "kind": r.kind,
        "kind_label": KIND_META.get(r.kind, {}).get("label", r.kind),
        "depth": r.depth,
        "title": r.title,
        "summary": r.summary,
        "content_md": r.content_md,
        "mode": r.mode,
        "mode_label": "大模型增强模式" if r.mode == "llm" else "基础分析模式（未启用大语言模型）",
        "period": {
            "start": r.period_start.strftime("%Y-%m-%d") if r.period_start else "",
            "end": r.period_end.strftime("%Y-%m-%d") if r.period_end else "",
        },
        "created_at": r.created_at.strftime("%Y-%m-%d %H:%M"),
    }


@router.get("/reports")
def list_reports(group_id: int | None = None, limit: int = 40, db: Session = Depends(get_db)):
    stmt = select(Report).order_by(Report.id.desc()).limit(limit)
    if group_id:
        stmt = stmt.where(Report.group_id == group_id)
    items = []
    for r in db.scalars(stmt).all():
        group = db.get(Group, r.group_id)
        d = _detail(r, group)
        d.pop("content_md", None)
        items.append(d)
    return {"items": items, "total": len(items)}


@router.get("/reports/{report_id}")
def get_report(report_id: int, db: Session = Depends(get_db)):
    r = db.get(Report, report_id)
    if not r:
        raise HTTPException(404, "报告不存在。")
    return _detail(r, db.get(Group, r.group_id))


@router.delete("/reports/{report_id}")
def delete_report(report_id: int, db: Session = Depends(get_db)):
    r = db.get(Report, report_id)
    if not r:
        raise HTTPException(404, "报告不存在。")
    db.delete(r)
    db.commit()
    return {"ok": True}


@router.get("/reports/{report_id}/export")
def export_report(report_id: int, fmt: str = Query("md", pattern="^(md|docx|pdf)$"), db: Session = Depends(get_db)):
    r = db.get(Report, report_id)
    if not r:
        raise HTTPException(404, "报告不存在。")
    safe = "".join(ch for ch in r.title if ch not in '\\/:*?"<>|')[:60] or f"report-{r.id}"
    if fmt == "md":
        path = exporter.EXPORT_DIR / f"{safe}.md"
        path.write_text(r.content_md, encoding="utf-8")
        media = "text/markdown; charset=utf-8"
    elif fmt == "docx":
        path = exporter.export_docx(r.content_md, r.title, f"{safe}.docx")
        media = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    else:
        path = exporter.export_pdf(r.content_md, r.title, f"{safe}.pdf")
        media = "application/pdf"
    return FileResponse(str(path), filename=path.name, media_type=media)
