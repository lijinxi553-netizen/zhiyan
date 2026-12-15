from fastapi import APIRouter, HTTPException, UploadFile, File
from fastapi.responses import FileResponse
from pydantic import BaseModel
from ..services import greetings as service

router=APIRouter()


@router.get('/greetings')
def status():return service.status()


class Settings(BaseModel):
    enabled:bool=False
    group_id:str=''
    favorites_only:bool=False


@router.post('/greetings/settings')
def settings(payload:Settings):
    try:return service.save_settings(**payload.model_dump())
    except ValueError as exc:raise HTTPException(400,str(exc))


@router.post('/greetings/images')
async def upload(files:list[UploadFile]=File(...)):
    if len(files)>10:raise HTTPException(400,'每批最多10张')
    saved=duplicate=0;errors=[]
    for f in files:
        try:
            new=service.upload(await f.read(20*1024*1024+1),f.filename or '我的画')
            saved+=int(new);duplicate+=int(not new)
        except ValueError as exc:errors.append((f.filename or '图片')+'：'+str(exc))
        finally:await f.close()
    return {'saved':saved,'duplicates':duplicate,'errors':errors}


@router.get('/greetings/images/{name}')
def image(name:str):
    try:
        if name not in {i['name'] for i in service.status()['images']}:raise ValueError('图片已移除')
        path=service.image_path(name)
        if not path.is_file():raise ValueError('图片不存在')
        return FileResponse(path)
    except ValueError as exc:raise HTTPException(404,str(exc))


class ImageSettings(BaseModel):
    favorite:bool|None=None
    enabled:bool|None=None


@router.patch('/greetings/images/{name}')
def edit_image(name:str,payload:ImageSettings):
    try:return service.update_image(name,**payload.model_dump())
    except ValueError as exc:raise HTTPException(400,str(exc))


@router.delete('/greetings/images/{name}')
def remove_image(name:str):
    try:return service.update_image(name,delete=True)
    except ValueError as exc:raise HTTPException(400,str(exc))


class Preview(BaseModel):
    image_name:str=''
    exclude_text:str=''


@router.post('/greetings/preview')
def preview(payload:Preview):
    try:return service.preview(**payload.model_dump())
    except ValueError as exc:raise HTTPException(400,str(exc))


class Send(BaseModel):
    image_name:str=''
    text_id:int|None=None
    group_id:str


@router.post('/greetings/send')
def send(payload:Send):
    try:return service.send(**payload.model_dump())
    except ValueError as exc:raise HTTPException(400,str(exc))
