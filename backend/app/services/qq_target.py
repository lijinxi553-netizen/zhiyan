"""One persistent QQ destination shared by all live messaging features."""
import json
import os
import re
import threading
import time
from ..database import SessionLocal
from ..models import Setting
from . import napcat

LOCK=threading.RLock()
_cache={'at':0,'groups':[]}


def get():
    with SessionLocal() as db:
        row=db.get(Setting,'qq_current_target')
        if not row:return {}
        return json.loads(row.value)


def group_id(fallback=''):
    return get().get('group_id',fallback)


def require_group(expected):
    selected=group_id()
    if selected and str(expected)!=selected:raise ValueError('当前QQ群已切换，请确认页面顶部的群再操作')
    return str(expected)


def choices(refresh=False):
    with LOCK:
        if refresh or time.monotonic()-_cache['at']>60:
            _cache.update(at=time.monotonic(),groups=napcat.groups())
        return list(_cache['groups'])


def select(group):
    if not re.fullmatch(r'\d{5,20}',group):raise ValueError('请选择一个QQ群')
    available=choices(True)
    match=next((g for g in available if str(g['id'])==group),None)
    if not match:raise ValueError('当前账号尚未读取到这个群，请刷新群列表或重新登录')
    value={'group_id':group,'group_name':match['name']}
    with LOCK,SessionLocal() as db:
        row=db.get(Setting,'qq_current_target')
        if row:row.value=json.dumps(value,ensure_ascii=False)
        else:db.add(Setting(key='qq_current_target',value=json.dumps(value,ensure_ascii=False)))
        db.commit()
    from . import companion
    companion.start()
    return value


def status(refresh=False):
    from . import companion, history_sync
    target=get();groups=choices(refresh);cfg=companion.settings()
    runtime=companion.status()
    from .llm import get_llm_config
    with SessionLocal() as db: model_ready=get_llm_config(db).usable
    return {**target,'receiving':history_sync.status(target.get('group_id', '')),'web_only':os.environ.get('ZHIYAN_WEB_ONLY')=='1','groups':groups,'available':any(str(g['id'])==target.get('group_id') for g in groups),
            'bot':{'model_ready':model_ready,'enabled':cfg['enabled'],'probability':cfg['probability'],'cooldown':cfg['cooldown'],'persona':cfg.get('persona','whale'),'status':runtime['status'],'last_error':runtime['last_error'],'worker_alive':runtime['worker_alive']}}
