"""微信客户端联动接口：扫码登录态、发消息、导出当前会话。"""
from __future__ import annotations

import subprocess
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel

from ..auth import is_local
from ..services import wechat_client as wc
from ..services import wechat_export as wx

def require_local(request: Request) -> None:
    if not is_local(request):
        raise HTTPException(403, "微信功能仅支持在运行本项目的电脑上使用")


router = APIRouter(dependencies=[Depends(require_local)])


class SendBody(BaseModel):
    target: str
    text: str
    dry_run: bool = True


class ExportBody(BaseModel):
    target: str | None = None
    dry_run: bool = True
    limit: int = 500


class CalibBody(BaseModel):
    points: dict[str, list[float]]


@router.get("/wechat/status")
def wechat_status():
    return wc.status()


@router.post("/wechat/launch")
def wechat_launch():
    exe = wc.DEFAULT_EXE
    if not Path(exe).is_file():
        raise HTTPException(404, "没有找到 Weixin.exe，请先安装微信 4.x")
    if wc._pids():
        return {"ok": True, "already_running": True}
    subprocess.Popen([str(exe)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return {"ok": True, "already_running": False}


@router.post("/wechat/focus")
def wechat_focus():
    return wc.focus()


@router.get("/wechat/screenshot")
def wechat_screenshot():
    try:
        png = wc.screenshot()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, str(exc)) from exc
    return Response(content=png, media_type="image/png")


@router.get("/wechat/calibrate")
def wechat_calibrate_get():
    return {"points": wc.load_points(), "defaults": wc.DEFAULT_POINTS}


@router.post("/wechat/calibrate")
def wechat_calibrate_post(body: CalibBody):
    return {"points": wc.save_points(body.points)}


@router.post("/wechat/send")
def wechat_send(body: SendBody):
    return wc.send_text(body.target, body.text, dry_run=body.dry_run)


@router.post("/wechat/export")
def wechat_export(body: ExportBody):
    return wc.export_chat(body.target, dry_run=body.dry_run, limit=body.limit)


# ---------------------------------------------------------------- 本机库导出（微信 4.x）


class SyncBody(BaseModel):
    db_dir: str = ""
    only: str = ""


@router.get("/wechat/db/status")
def wechat_db_status():
    return wx.status()


@router.get("/wechat/db/chats")
def wechat_db_chats(db_dir: str = ""):
    target = wx.pick_db_dir(db_dir)
    if not target:
        raise HTTPException(400, "没有找到微信数据目录")
    try:
        return {"db_dir": target, "chats": wx.list_chats(target)}
    except RuntimeError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/wechat/db/sync")
def wechat_db_sync(body: SyncBody):
    return wx.start_sync(body.db_dir, body.only)
