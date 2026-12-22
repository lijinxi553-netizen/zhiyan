"""数据接口：群聊导入、一键拉取、消息浏览与搜索、收藏、待办。"""
from __future__ import annotations

import json
import uuid
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..config import MAX_UPLOAD_MB, UPLOAD_DIR
from ..database import get_db
from ..models import Favorite, Group, ImportLog, Message, TodoItem
from ..services import parsers
from ..services.importer import apply_import, preprocess

router = APIRouter()


def _human_size(n: int) -> str:
    for unit in ("B", "KB", "MB"):
        if n < 1024:
            return f"{n:.0f}{unit}"
        n /= 1024
    return f"{n:.1f}GB"


def _preview_payload(parsed, upload_id: str, filename: str, size: int) -> dict:
    response = {
        "upload_id": upload_id,
        "filename": filename,
        "size": _human_size(size),
        "format": parsed.fmt or Path(filename).suffix.lstrip("."),
        "ok": parsed.ok,
        "needs_mapping": parsed.needs_mapping,
        "error": parsed.error,
        "warnings": parsed.warnings,
        "columns": parsed.columns,
        "mapping": parsed.mapping,
        "encoding": parsed.encoding,
        "preview": [],
        "stats": None,
        "file_stats": parsed.file_stats,
    }
    if parsed.ok:
        cleaned, info = preprocess(parsed)
        dropped = info["dropped"]
        dropped_detail = [
            {"reason": reason, "label": label, "count": dropped[reason]}
            for reason, label in (
                ("empty", "空消息"),
                ("no_time", "缺少时间"),
                ("bad_time", "时间异常"),
                ("duplicate", "文件内重复"),
            )
            if dropped.get(reason)
        ]
        response["stats"] = {
            "parsed": info["total"],
            "valid": info["cleaned"],
            "dropped": dropped,
            "dropped_detail": dropped_detail,
            "duplicate_in_file": dropped.get("duplicate", 0),
            "skipped_lines": info["parse_skipped"],
            "members": len({m["sender"] for m in cleaned}),
            "range": (
                {
                    "start": min(m["ts"] for m in cleaned).strftime("%Y-%m-%d %H:%M"),
                    "end": max(m["ts"] for m in cleaned).strftime("%Y-%m-%d %H:%M"),
                }
                if cleaned
                else None
            ),
        }
        # 识别到的排版类型：让预览页能说明"这是按哪种导出格式解析的"
        layout_labels = {
            "date_time_sender_content": "日期 时间 发言人：正文（单行）",
            "date_time_sender": "日期 时间 发言人（正文在下一行）",
            "sender_date_time": "发言人 日期 时间",
            "bracket": "方括号日期时间 + 发言人",
            "date_time_sender_paren_content": "日期 时间 发言人(QQ号) 正文",
            "time_sender_content": "时间 发言人：正文（靠日期分隔行）",
            "time_sender": "时间 发言人（靠日期分隔行）",
            "sender_time": "发言人 时间（靠日期分隔行）",
            "timestamp_sender_content": "Unix 时间戳 发言人：正文",
            "timestamp_sender": "Unix 时间戳 发言人（正文在下一行）",
        }
        response["layouts"] = [
            {"kind": k, "label": layout_labels.get(k, k), "count": n}
            for k, n in sorted(parsed.header_kinds.items(), key=lambda kv: -kv[1])
        ]
        # 预览摘要：一段可直接展示的说明文字
        parts = [f"共解析 {info['total']} 条，有效 {info['cleaned']} 条"]
        if parsed.header_kinds:
            parts.append("识别到排版：" + "、".join(
                layout_labels.get(k, k) for k in list(parsed.header_kinds)[:2]
            ))
        if dropped.get("duplicate"):
            parts.append(f"文件内重复 {dropped['duplicate']} 条会自动跳过")
        if info["parse_skipped"]:
            parts.append(f"另有 {info['parse_skipped']} 行未归入消息")
        response["summary"] = "；".join(parts) + "。"
        # 丢弃明细同时补进 warnings，老版本前端也能看到
        for item in dropped_detail:
            response["warnings"].append(f"{item['label']} {item['count']} 条已自动跳过")
        response["preview"] = [
            {
                "time": m["ts"].strftime("%Y-%m-%d %H:%M"),
                "sender": m["sender"],
                "content": m["content"][:120],
                "type": m["msg_type"],
            }
            for m in cleaned[:8]
        ]
    elif parsed.preview:
        response["preview"] = parsed.preview
    return response


# --------------------------------------------------------------------------- 导入预览


@router.post("/imports/preview")
async def preview_import(
    file: UploadFile = File(...),
    mapping: str | None = Form(default=None),
    db: Session = Depends(get_db),
):
    raw = await file.read()
    if not raw:
        raise HTTPException(400, "上传的文件为空。")
    if len(raw) > MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(400, f"文件超过 {MAX_UPLOAD_MB}MB 限制，请拆分后再上传。")

    filename = Path(file.filename or "upload.txt").name
    ext = Path(filename).suffix.lower()
    allowed = {".txt", ".log", ".csv", ".xlsx", ".xls", ".json", ".zip"}
    if ext and ext not in allowed:
        raise HTTPException(
            400,
            f"暂不支持 {ext} 格式。支持：TXT / CSV / XLSX / JSON / ZIP。"
            "若聊天记录在 .doc / .pdf 中，请先导出为 TXT 或 CSV。",
        )

    upload_id = f"{uuid.uuid4().hex}{ext or '.bin'}"
    stored = UPLOAD_DIR / upload_id
    stored.write_bytes(raw)

    user_mapping = None
    if mapping:
        try:
            user_mapping = json.loads(mapping)
        except json.JSONDecodeError:
            user_mapping = None

    try:
        parsed = parsers.parse_file(filename, raw, user_mapping)
    except Exception as exc:
        raise HTTPException(400, f"解析失败：{exc}") from exc

    return _preview_payload(parsed, upload_id, filename, len(raw))


class ReparseIn(BaseModel):
    upload_id: str
    mapping: dict


@router.post("/imports/reparse")
def reparse_import(payload: ReparseIn):
    stored = UPLOAD_DIR / Path(payload.upload_id).name
    if not stored.exists():
        raise HTTPException(400, "上传的文件已失效，请重新上传。")
    raw = stored.read_bytes()
    try:
        parsed = parsers.parse_file(stored.name, raw, payload.mapping)
    except Exception as exc:
        raise HTTPException(400, f"解析失败：{exc}") from exc
    return _preview_payload(parsed, stored.name, stored.name, len(raw))


class ImportCommitIn(BaseModel):
    upload_id: str
    group_id: int | None = None
    new_group_name: str | None = None
    new_group_desc: str = ""
    mapping: dict | None = None


@router.post("/imports/commit")
def commit_import(payload: ImportCommitIn, db: Session = Depends(get_db)):
    stored = UPLOAD_DIR / Path(payload.upload_id).name
    if not stored.exists():
        raise HTTPException(400, "上传的文件已失效，请重新上传。")
    raw = stored.read_bytes()

    group = None
    if payload.group_id:
        group = db.get(Group, payload.group_id)
        if not group:
            raise HTTPException(404, "目标社群不存在。")
    else:
        name = (payload.new_group_name or "").strip()
        if not name:
            raise HTTPException(400, "请选择已有社群或填写新社群名称。")
        group = Group(name=name, description=payload.new_group_desc or "", platform="QQ")
        db.add(group)
        db.flush()

    parsed = parsers.parse_file(stored.name, raw, payload.mapping)
    if not parsed.ok:
        raise HTTPException(400, parsed.error or "解析失败，请检查文件与字段映射。")

    try:
        result = apply_import(
            db,
            group,
            parsed,
            filename=stored.name,
            stored_path=str(stored),
            mapping=payload.mapping,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    result["group"] = {"id": group.id, "name": group.name}
    return result


@router.get("/imports")
def list_imports(group_id: int | None = None, limit: int = 20, db: Session = Depends(get_db)):
    stmt = select(ImportLog).order_by(ImportLog.created_at.desc()).limit(limit)
    if group_id:
        stmt = stmt.where(ImportLog.group_id == group_id)
    items = []
    for r in db.scalars(stmt).all():
        group = db.get(Group, r.group_id)
        items.append(
            {
                "id": r.id,
                "group_id": r.group_id,
                "group_name": group.name if group else "",
                "filename": r.filename,
                "format": r.file_format,
                "status": r.status,
                "total_rows": r.total_rows,
                "imported_rows": r.imported_rows,
                "skipped_rows": r.skipped_rows,
                "duplicate_rows": r.duplicate_rows,
                "member_count": r.member_count,
                "day_count": r.day_count,
                "warnings": json.loads(r.warnings_json or "[]"),
                "mapping": json.loads(r.mapping_json or "{}"),
                "error": r.error,
                "created_at": r.created_at.strftime("%Y-%m-%d %H:%M"),
            }
        )
    return {"items": items, "total": len(items)}


# --------------------------------------------------------------------------- 一键拉取（qq-chat-exporter）


class QceIn(BaseModel):
    base_url: str = "http://127.0.0.1:40653"
    token: str | None = None


@router.post("/qq-exporter/ping")
def qce_ping(payload: QceIn):
    from ..services import qq_exporter

    info = qq_exporter.ping(payload.base_url, payload.token)
    installed = qq_exporter.detect_installed()
    info["installed"] = installed["installed"]
    info["launchers"] = installed["launchers"]
    info["download_url"] = installed["download_url"]
    return info


@router.post("/qq-exporter/autostart")
def qce_autostart():
    from ..services import qq_exporter

    return qq_exporter.autostart()


@router.get('/qq-exporter/runtime')
def qce_runtime():
    from ..services.qq_exporter_runtime import state
    return state()


@router.get('/qq-exporter/qrcode')
def qce_qrcode():
    from ..services.qq_exporter_runtime import qrcode
    try:
        return FileResponse(qrcode(), media_type='image/png', headers={'Cache-Control': 'no-store'})
    except Exception as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post('/qq-exporter/qrcode/refresh')
def qce_refresh_qrcode():
    from ..services.napcat import qr_session
    return {'ok': True, **qr_session(force=True)}


@router.post("/qq-exporter/install")
def qce_install():
    from ..services.qq_exporter_runtime import start
    return start()


@router.get("/qq-exporter/installed")
def qce_installed():
    from ..services import qq_exporter

    return qq_exporter.detect_installed()


@router.post("/qq-exporter/groups")
def qce_groups(payload: QceIn):
    from ..services import qq_exporter

    try:
        groups = qq_exporter.list_groups(payload.base_url, payload.token)
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"items": groups, "total": len(groups)}


class QcePullIn(QceIn):
    group_code: str
    group_name: str = ""
    days: int = 7
    group_id: int | None = None
    new_group_name: str | None = None


@router.get('/qq-exporter/progress')
def qce_progress(group_code: str, base_url: str = 'http://127.0.0.1:40653'):
    from ..services.qq_exporter import progress
    return progress(base_url, group_code)


@router.post("/qq-exporter/pull")
def qce_pull(payload: QcePullIn, db: Session = Depends(get_db)):
    from ..services import qq_exporter

    if payload.group_id and not db.get(Group, payload.group_id):
        raise HTTPException(404, '目标社群不存在，请重新选择')

    try:
        path = qq_exporter.pull_group(
            payload.base_url, payload.token, payload.group_code, payload.group_name, payload.days or 0
        )
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc

    raw = path.read_bytes()
    if path.suffix.lower() == '.json':
        try:
            exported = json.loads(raw)
        except (ValueError, UnicodeError):
            exported = None
        if exported == [] or (isinstance(exported, dict) and exported.get('messages') == []):
            return {'empty': True, 'message': '这个时间范围暂无聊天记录，可选择更长时间范围后再拉取'}
    parsed = parsers.parse_file(path.name, raw)
    if not parsed.ok and parsed.needs_mapping:
        raise HTTPException(
            400,
            f"拉取到文件 {path.name}，但它的结构需要手动字段映射。请到「上传文件」里选择该文件（{path}）手动映射一次。",
        )
    if not parsed.ok:
        raise HTTPException(400, f"拉取到 {path.name} 但解析失败：{parsed.error}")

    group = None
    if payload.group_id:
        group = db.get(Group, payload.group_id)
        if not group:
            raise HTTPException(404, "目标社群不存在。")
    else:
        name = (payload.new_group_name or payload.group_name or f"QQ群{payload.group_code}").strip()
        group = Group(name=name, description=f"由 qq-chat-exporter 拉取（群号 {payload.group_code}）", platform="QQ")
        db.add(group)
        db.flush()

    try:
        result = apply_import(db, group, parsed, filename=path.name, stored_path=str(path))
    except ValueError as exc:
        if '完全重复' in str(exc):
            db.rollback()
            return {'no_changes': True, 'message': '这些记录已经全部导入，没有新增消息，无需重复拉取'}
        raise HTTPException(400, str(exc)) from exc

    result["group"] = {"id": group.id, "name": group.name}
    result["source"] = {"exporter": True, "file": qq_exporter.describe(path)}
    result["warnings"] = (result.get("warnings") or []) + [f"来源：qq-chat-exporter 导出的 {path.name}"]
    return result


# --------------------------------------------------------------------------- 消息浏览


@router.get("/groups/{group_id}/messages")
def browse_messages(
    group_id: int,
    q: str | None = None,
    member: str | None = None,
    sentiment: str | None = None,
    start: str | None = None,
    end: str | None = None,
    page: int = 1,
    size: int = 30,
    bot_view: str | None = None,
    include_avatars: bool = False,
    db: Session = Depends(get_db),
):
    stmt = select(Message).where(Message.group_id == group_id)
    count_stmt = select(func.count(Message.id)).where(Message.group_id == group_id)
    if bot_view in ("whale", "zhiyan"):
        # 接话页按角色隔离：只隐藏“另一个 AI”的接话，保留真人消息和本 AI 的回复
        if bot_view == "zhiyan":
            from ..services import companion
            whale_name = (companion.settings().get("name") or "蓝鲸鲸").strip() or "蓝鲸鲸"
            hidden = [n for n in {whale_name, "蓝鲸鲸", "鲸鲸"} if n]
        else:
            hidden = ["知言"]
        stmt = stmt.where(Message.anon_name.notin_(hidden))
        count_stmt = count_stmt.where(Message.anon_name.notin_(hidden))
    if q:
        like = f"%{q}%"
        stmt = stmt.where(Message.content.like(like))
        count_stmt = count_stmt.where(Message.content.like(like))
    if member:
        stmt = stmt.where(Message.anon_name == member)
        count_stmt = count_stmt.where(Message.anon_name == member)
    if sentiment and sentiment != "all":
        stmt = stmt.where(Message.sentiment == sentiment)
        count_stmt = count_stmt.where(Message.sentiment == sentiment)
    for label, value in (("start", start), ("end", end)):
        if not value:
            continue
        try:
            dt = datetime.fromisoformat(value)
        except ValueError:
            continue
        if label == "start":
            stmt = stmt.where(Message.ts >= dt)
            count_stmt = count_stmt.where(Message.ts >= dt)
        else:
            stmt = stmt.where(Message.ts <= dt)
            count_stmt = count_stmt.where(Message.ts <= dt)

    total = db.scalar(count_stmt) or 0
    size = max(1, min(size, 200))
    page = max(1, page)
    rows = db.scalars(
        stmt.order_by(Message.ts.desc()).offset((page - 1) * size).limit(size)
    ).all()
    avatars = {}
    member_ids = {row.member_id for row in rows if row.member_id is not None}
    if include_avatars and member_ids:
        from ..models import Member
        from .fans import _avatar_for, _avatar_map

        mapping = _avatar_map()
        if mapping:
            members = db.scalars(select(Member).where(Member.id.in_(member_ids)))
            avatars = {member.id: _avatar_for(member, mapping) for member in members}
    return {
        "items": [
            {
                "id": r.id,
                "anon": r.anon_name,
                **({"avatar": avatars.get(r.member_id, "")} if include_avatars else {}),
                "ts": r.ts.strftime("%Y-%m-%d %H:%M"),
                "content": r.content,
                "msg_type": r.msg_type,
                "sentiment": r.sentiment,
                "char_len": r.char_len,
            }
            for r in rows
        ],
        "total": total,
        "page": page,
        "size": size,
        "pages": (total + size - 1) // size,
    }


@router.get("/groups/{group_id}/messages/{message_id}/context")
def message_context(group_id: int, message_id: int, radius: int = 4, db: Session = Depends(get_db)):
    target = db.get(Message, message_id)
    if not target or target.group_id != group_id:
        raise HTTPException(404, "消息不存在。")
    before = db.scalars(
        select(Message)
        .where(Message.group_id == group_id, Message.ts <= target.ts, Message.id != target.id)
        .order_by(Message.ts.desc())
        .limit(radius)
    ).all()
    after = db.scalars(
        select(Message)
        .where(Message.group_id == group_id, Message.ts > target.ts)
        .order_by(Message.ts.asc())
        .limit(radius)
    ).all()

    def fmt(m: Message):
        return {
            "id": m.id,
            "anon": m.anon_name,
            "ts": m.ts.strftime("%m-%d %H:%M"),
            "content": m.content,
            "sentiment": m.sentiment,
            "is_target": m.id == message_id,
        }

    return {"items": [fmt(m) for m in sorted(before, key=lambda x: x.ts)] + [fmt(target)] + [fmt(m) for m in after]}


# --------------------------------------------------------------------------- 收藏


class FavoriteIn(BaseModel):
    message_id: int
    note: str = ""


@router.get("/groups/{group_id}/favorites")
def list_favorites(group_id: int, db: Session = Depends(get_db)):
    rows = db.scalars(
        select(Favorite).where(Favorite.group_id == group_id).order_by(Favorite.created_at.desc())
    ).all()
    return {
        "items": [
            {
                "id": f.id,
                "message_id": f.message_id,
                "anon": f.anon_name,
                "content": f.content,
                "ts": f.msg_time.strftime("%Y-%m-%d %H:%M") if f.msg_time else "",
                "note": f.note,
                "created_at": f.created_at.strftime("%Y-%m-%d %H:%M"),
            }
            for f in rows
        ]
    }


@router.post("/groups/{group_id}/favorites")
def add_favorite(group_id: int, payload: FavoriteIn, db: Session = Depends(get_db)):
    msg = db.get(Message, payload.message_id)
    if not msg or msg.group_id != group_id:
        raise HTTPException(404, "消息不存在。")
    exists = db.scalars(
        select(Favorite).where(Favorite.group_id == group_id, Favorite.message_id == payload.message_id)
    ).first()
    if exists:
        return {"ok": True, "id": exists.id, "duplicated": True}
    fav = Favorite(
        group_id=group_id,
        message_id=payload.message_id,
        anon_name=msg.anon_name,
        content=msg.content,
        msg_time=msg.ts,
        note=payload.note,
    )
    db.add(fav)
    db.commit()
    return {"ok": True, "id": fav.id}


@router.delete("/groups/{group_id}/favorites/{fid}")
def remove_favorite(group_id: int, fid: int, db: Session = Depends(get_db)):
    fav = db.get(Favorite, fid)
    if not fav or fav.group_id != group_id:
        raise HTTPException(404, "收藏不存在。")
    db.delete(fav)
    db.commit()
    return {"ok": True}


# --------------------------------------------------------------------------- 待办


class TodoIn(BaseModel):
    text: str
    detail: str = ""
    priority: str = "medium"
    source: str = "manual"


class TodoPatch(BaseModel):
    done: bool | None = None
    text: str | None = None
    priority: str | None = None


@router.get("/groups/{group_id}/todos")
def list_todos(group_id: int, db: Session = Depends(get_db)):
    rows = db.scalars(
        select(TodoItem).where(TodoItem.group_id == group_id).order_by(TodoItem.done.asc(), TodoItem.created_at.desc())
    ).all()
    return {
        "items": [
            {
                "id": t.id,
                "text": t.text,
                "detail": t.detail,
                "priority": t.priority,
                "done": t.done,
                "source": t.source,
                "created_at": t.created_at.strftime("%Y-%m-%d %H:%M"),
            }
            for t in rows
        ],
        "open": sum(1 for t in rows if not t.done),
    }


@router.post("/groups/{group_id}/todos")
def create_todo(group_id: int, payload: TodoIn, db: Session = Depends(get_db)):
    if not payload.text.strip():
        raise HTTPException(400, "待办内容不能为空。")
    t = TodoItem(
        group_id=group_id, text=payload.text.strip(), detail=payload.detail,
        priority=payload.priority, source=payload.source,
    )
    db.add(t)
    db.commit()
    return {"id": t.id}


@router.patch("/groups/{group_id}/todos/{tid}")
def patch_todo(group_id: int, tid: int, payload: TodoPatch, db: Session = Depends(get_db)):
    t = db.get(TodoItem, tid)
    if not t or t.group_id != group_id:
        raise HTTPException(404, "待办不存在。")
    if payload.done is not None:
        t.done = payload.done
    if payload.text:
        t.text = payload.text
    if payload.priority:
        t.priority = payload.priority
    db.commit()
    return {"ok": True}


@router.delete("/groups/{group_id}/todos/{tid}")
def delete_todo(group_id: int, tid: int, db: Session = Depends(get_db)):
    t = db.get(TodoItem, tid)
    if not t or t.group_id != group_id:
        raise HTTPException(404, "待办不存在。")
    db.delete(t)
    db.commit()
    return {"ok": True}
