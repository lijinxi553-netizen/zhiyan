"""共享表情池管理 API：分类浏览、上传校验、标签持久化、开关概率、预览匹配。"""
from __future__ import annotations

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from ..services import meme_pool

router = APIRouter()


class SettingsIn(BaseModel):
    enabled: bool | None = None
    probability: float | None = None


class ItemPatch(BaseModel):
    category: str | None = None
    emotion: str | None = None
    description: str | None = None
    tags: list[str] | None = None
    scenario: str | None = None


class PreviewIn(BaseModel):
    message: str = ''
    reply_text: str = ''
    mood: str = ''


@router.get('/memes/settings')
def get_settings():
    return {**meme_pool.settings(), 'stats': meme_pool.stats(),
            'problems': meme_pool.problems(), 'report': meme_pool.report()}


@router.post('/memes/settings')
def set_settings(body: SettingsIn):
    patch = {k: v for k, v in body.model_dump().items() if v is not None}
    if not patch:
        raise HTTPException(400, '没有要修改的设置')
    return {**meme_pool.save(patch), 'stats': meme_pool.stats()}


@router.get('/memes/items')
def get_items():
    return {'items': meme_pool.items(), 'stats': meme_pool.stats(), 'problems': meme_pool.problems()}


@router.get('/memes/catalog')
def export_catalog():
    """导出 catalog.json（与 Git 同步保持一致，可下载备份）。"""
    catalog = meme_pool._catalog()
    return JSONResponse(catalog, headers={'Content-Disposition': 'attachment; filename="shared-memes-catalog.json"'})


@router.post('/memes/reload')
def reload_catalog():
    report = meme_pool.reload()
    return {'ok': report['ok'], 'report': report, 'problems': meme_pool.problems()}


@router.get('/memes/image/{name}')
def get_image(name: str):
    try:
        return FileResponse(str(meme_pool.image_path(name)))
    except ValueError as exc:
        raise HTTPException(404, str(exc))


@router.get('/memes/thumb/{name}')
def get_thumb(name: str, width: int = 320):
    try:
        return FileResponse(str(meme_pool.thumb_path(name, width)))
    except ValueError as exc:
        raise HTTPException(404, str(exc))


@router.post('/memes/upload')
async def upload(file: UploadFile = File(...)):
    raw = await file.read(meme_pool.LIMIT + 1)
    try:
        return meme_pool.upload(raw, file.filename or '')
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.patch('/memes/items/{name}')
def patch_item(name: str, body: ItemPatch):
    try:
        meta = meme_pool.update_item(name, {k: v for k, v in body.model_dump().items() if v is not None})
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {'ok': True, 'name': name, 'meta': meta}


@router.post('/memes/preview')
def preview(body: PreviewIn):
    mood = body.mood.strip() or None
    return meme_pool.preview(body.message, body.reply_text, mood)
