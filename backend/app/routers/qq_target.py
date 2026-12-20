from fastapi import APIRouter,HTTPException
from pydantic import BaseModel,Field
from ..services import qq_target as service, companion

router=APIRouter()


@router.get('/qq-target')
def status(refresh:bool=False):return service.status(refresh)


class Target(BaseModel):
    group_id:str


@router.post('/qq-target')
def select(payload:Target):
    try:service.select(payload.group_id);return service.status()
    except ValueError as exc:raise HTTPException(400,str(exc))


class Bot(BaseModel):
    enabled:bool
    probability:float=Field(default=.08,ge=0,le=.2)
    cooldown:int=Field(default=180,ge=60,le=3600)
    persona:str='whale'


@router.post('/qq-target/bot')
def bot(payload:Bot):
    if payload.enabled and not service.status()['available']:raise HTTPException(400,'先连接QQ，并选择机器人参与的群')
    try:companion.save(payload.model_dump())
    except ValueError as exc:raise HTTPException(400,str(exc))
    return service.status()


class Persona(BaseModel):
    persona:str='whale'


@router.post('/qq-target/persona')
def set_persona(payload:Persona):
    """只切人设：不解锁/暂停接话，也不要求 QQ 在线。"""
    cfg=companion.set_persona(payload.persona)
    return {'bot':cfg,'status':service.status()}


@router.post('/qq-target/autologin')
def autologin():
    """掉线后一键尝试用上次的会话恢复登录；没有会话时会提示需要扫码。"""
    from ..services import qq_autologin
    result = qq_autologin.try_login(force=True)
    return {**result, 'state': qq_autologin.status(), 'login': service.status()}


@router.post('/qq-target/pull-recent')
def pull_recent():
    from ..services import history_sync
    target = service.get()
    if not target.get('group_id'): raise HTTPException(400, '请先选择要拉取的QQ群')
    try: return history_sync.sync(target['group_id'], target.get('group_name', ''))
    except Exception as exc: raise HTTPException(400, '拉取未完成：' + str(exc)[:180]) from exc
