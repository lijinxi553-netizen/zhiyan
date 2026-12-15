"""微信自动化接口：群发、定时、自动回复、联系人/群聊导出。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

router = APIRouter()


class SendIn(BaseModel):
    name: str
    text: str = ''
    at: list[str] = Field(default_factory=list)


class SendFileIn(BaseModel):
    name: str
    path: str


class SendBatchIn(BaseModel):
    users: list[str] = Field(default_factory=list)
    contents: list[dict] = Field(default_factory=list)


class ConfigIn(BaseModel):
    version: str | None = None
    locale: str | None = None
    users: list | None = None
    contents: list | None = None
    clocks: list | None = None
    rules: list | None = None
    llm: dict | None = None
    poll_interval: float | None = None
    cooldown: float | None = None
    search_wait: list | None = None


def _svc():
    from ..services import wechat_auto
    return wechat_auto


@router.get('/wechat-auto/status')
def status():
    return _svc().status()


@router.post('/wechat-auto/diagnose')
def diagnose():
    """引擎自检：返回每个结构锚点是否命中，用于判断是否已降级。"""
    return _svc().diagnose()


@router.post('/wechat-auto/llm-test')
def llm_test():
    """用当前 LLM 配置真发一次请求，返回模型回复或具体错误。"""
    return _svc().llm_test()


@router.get('/wechat-auto/config')
def get_config():
    return {'ok': True, 'config': _svc().get_config()}


@router.post('/wechat-auto/config')
def save_config(payload: ConfigIn):
    patch = {k: v for k, v in payload.model_dump().items() if v is not None}
    return _svc().save_config(patch)


@router.post('/wechat-auto/send')
def send(payload: SendIn):
    if not payload.name.strip():
        raise HTTPException(400, '请填写联系人/群聊名称')
    if not payload.text.strip():
        raise HTTPException(400, '请填写发送内容')
    return _svc().send_text(payload.name.strip(), payload.text, payload.at)


@router.post('/wechat-auto/send-file')
def send_file(payload: SendFileIn):
    return _svc().send_file(payload.name.strip(), payload.path)


@router.post('/wechat-auto/send-batch')
def send_batch(payload: SendBatchIn):
    return _svc().send_batch(payload.users, payload.contents)


@router.get('/wechat-auto/contacts')
def contacts():
    return _svc().contacts()


@router.get('/wechat-auto/groups')
def groups():
    return _svc().groups()


@router.get('/wechat-auto/messages')
def messages():
    return _svc().new_messages()


@router.post('/wechat-auto/auto-reply/start')
def auto_reply_start():
    return _svc().start_auto_reply()


@router.post('/wechat-auto/auto-reply/stop')
def auto_reply_stop():
    return _svc().stop_auto_reply()


@router.post('/wechat-auto/schedule/start')
def schedule_start():
    return _svc().start_schedule()


@router.post('/wechat-auto/schedule/stop')
def schedule_stop():
    return _svc().stop_schedule()


@router.post('/wechat-auto/start-all')
def start_all():
    return _svc().start_all()


@router.post('/wechat-auto/stop-all')
def stop_all():
    return _svc().stop_all()
