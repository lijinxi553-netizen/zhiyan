"""Single image jobs: no automatic paid fallback or generation retry."""
import base64
import hashlib
import io
import json
import subprocess
import threading
import time
import uuid
from pathlib import Path

import httpx
from PIL import Image

from ..config import DATA_DIR, BASE_DIR
from ..database import SessionLocal
from ..models import Setting

ROOT = DATA_DIR / 'fans' / 'draw'
ROOT.mkdir(parents=True, exist_ok=True)
_lock = threading.Lock()
_jobs = {}
_busy = False


def _settings():
    with SessionLocal() as db:
        return {s.key:s.value for s in db.query(Setting).filter(Setting.key.like('draw_%')).all()}


def config():
    s = _settings()
    return {'provider': 'codex' if s.get('draw_provider') == 'codex' else 'api',
            'base_url': s.get('draw_base_url',''), 'model':s.get('draw_model','gpt-image-1'),
            'configured': s.get('draw_provider') == 'codex' or bool(s.get('draw_api_key')),
            'economy': True, 'note':'一次一张，相同提示词优先使用已有结果；Codex 不自动转付费 API。'}


def save_config(provider, base_url=None, model=None, api_key=None):
    if provider not in ('codex','api'): raise ValueError('请选择 Codex 或 API')
    values={'draw_provider':provider}
    if base_url is not None: values['draw_base_url'] = base_url.strip().rstrip('/')
    if model is not None: values['draw_model'] = model.strip()
    if api_key is not None and '*' not in api_key: values['draw_api_key'] = api_key.strip()
    with SessionLocal() as db:
        for key,value in values.items():
            row=db.get(Setting,key)
            if row: row.value=value
            else: db.add(Setting(key=key,value=value))
        db.commit()
    return config()


def codex(request, timeout=630):
    r = subprocess.run(['node',str(BASE_DIR/'runtime'/'draw-worker.cjs')],input=json.dumps(request),
                       capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=timeout,
                       creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    try: data=json.loads(r.stdout)
    except ValueError: raise RuntimeError('Codex 绘图未完成，可检查 Codex 的登录状态')
    if data.get('error'): raise RuntimeError(data['error'])
    if r.returncode: raise RuntimeError('Codex 绘图未完成，没有自动重试或扣费切换')
    return data


def _api(prompt,size,ident):
    s=_settings(); base=s.get('draw_base_url','').rstrip('/'); key=s.get('draw_api_key','')
    if not base or not key: raise RuntimeError('请先填写绘图 API 地址和 Key，或选择 Codex 绘图')
    ratio={'1024x1024':'1:1','1024x1536':'2:3','1536x1024':'3:2'}[size]
    model=s.get('draw_model') or 'gpt-image-1'
    payload={'model':model,'prompt':prompt,'n':1,'size':size,'quality':'low'}
    if 'flux-art.net' in base:
        payload={'mode':'generate','model':model,'prompt':prompt,'size':'1K','aspect_ratio':ratio}
    with httpx.Client(timeout=300,trust_env=False) as c:
        r=c.post(base+'/images/generations',headers={'Authorization':'Bearer '+key,'Idempotency-Key':ident},json=payload)
        if r.status_code >= 400: raise RuntimeError(f'绘图接口返回 {r.status_code}，请核对模型与配置；未自动重试')
        data=r.json().get('data') or []
        if isinstance(data,dict) and data.get('id'):
            deadline=time.monotonic()+240
            while time.monotonic()<deadline:
                t=c.get(base+'/tasks/'+str(data['id']),headers={'Authorization':'Bearer '+key}).json().get('data') or {}
                if t.get('status') in ('failed','error','canceled'): raise RuntimeError('绘图任务失败，未自动重试')
                if t.get('status') in ('success','succeeded','completed'):
                    images=(t.get('output') or {}).get('images') or []
                    data=[{'url':images[0]}] if images else [];break
                time.sleep(3)
            else: raise RuntimeError('绘图仍在等待，请查看服务商任务，避免重复生成')
        if not isinstance(data,list) or not data: raise RuntimeError('绘图接口未返回图片')
        first=data[0]
        if first.get('b64_json'): raw=base64.b64decode(first['b64_json'],validate=True)
        elif first.get('url'):
            # Download without the API authorization header.
            with c.stream('GET',first['url']) as download:
                download.raise_for_status(); chunks=[]; length=0
                for chunk in download.iter_bytes():
                    length+=len(chunk)
                    if length>40*1024*1024: raise RuntimeError('生成图片超过40MB')
                    chunks.append(chunk)
                raw=b''.join(chunks)
        else: raise RuntimeError('绘图结果没有可读取的图片')
    with Image.open(io.BytesIO(raw)) as im: im.verify()
    name=ident+'.png'
    with Image.open(io.BytesIO(raw)) as im: im.save(ROOT/name,format='PNG')
    return {'name':name,'url':'/api/fans/draw/'+name,'provider':'api'}


def _run(ident,prompt,size,provider,cache_key):
    global _busy
    try:
        _jobs[ident]['status']='running'
        result=codex({'id':ident,'prompt':prompt,'ratio':{'1024x1024':'1:1','1024x1536':'2:3','1536x1024':'3:2'}[size]}) if provider=='codex' else _api(prompt,size,ident)
        _jobs[ident].update(status='completed',result=result)
        (ROOT/(cache_key+'.json')).write_text(json.dumps(result),encoding='utf-8')
    except Exception as exc:
        _jobs[ident].update(status='failed',error=str(exc)[:700])
    finally:
        (ROOT/('job_'+ident+'.json')).write_text(json.dumps(_jobs[ident],ensure_ascii=False),encoding='utf-8')
        with _lock: _busy=False


def submit(prompt,size='1024x1024'):
    global _busy
    prompt=prompt.strip()
    if not prompt or len(prompt)>3000: raise ValueError('提示词请写 1～3000 字')
    if size not in ('1024x1024','1024x1536','1536x1024'): raise ValueError('请选择支持的画幅')
    cfg=config(); provider=cfg['provider']
    cache_key=hashlib.sha256(json.dumps([prompt,size,provider,cfg['model']]).encode()).hexdigest()
    cache=ROOT/(cache_key+'.json')
    if cache.exists():
        result=json.loads(cache.read_text(encoding='utf-8'))
        if (ROOT/result['name']).is_file(): return {'status':'completed','result':result,'cached':True}
    for record in ROOT.glob('job_*.json'):
        try: previous=json.loads(record.read_text(encoding='utf-8'))
        except (OSError,ValueError): continue
        if previous.get('cache_key')==cache_key and previous['status'] in ('queued','running') and previous['id'] not in _jobs and time.time()-previous.get('created_at',0)<1200:
            return job(previous['id'])
    with _lock:
        for job in _jobs.values():
            if job.get('cache_key')==cache_key and job['status'] in ('queued','running'): return job.copy()
        if _busy: raise ValueError('正在画上一张，等它完成后再来，避免重复消耗额度')
        _busy=True;ident=uuid.uuid4().hex
        job={'id':ident,'status':'queued','provider':provider,'cache_key':cache_key,'created_at':int(time.time())}
        _jobs[ident]=job
    (ROOT/('job_'+ident+'.json')).write_text(json.dumps(job),encoding='utf-8')
    threading.Thread(target=_run,args=(ident,prompt,size,provider,cache_key),daemon=True).start()
    return job.copy()


def job(ident):
    if not __import__('re').fullmatch('[a-f0-9]{32}',ident): raise ValueError('无效的绘图任务')
    if ident in _jobs: return _jobs[ident].copy()
    p=ROOT/('job_'+ident+'.json')
    if not p.exists(): raise ValueError('绘图任务不存在')
    value=json.loads(p.read_text(encoding='utf-8'))
    if value['status'] in ('queued','running'):
        value.update(status='interrupted',error='服务重启前的任务未确认结果，未自动重画；请先检查 Codex 图片记录')
    return value


def gallery():
    return [{'name':p.name,'url':'/api/fans/draw/'+p.name} for p in sorted(ROOT.glob('*'),key=lambda p:p.stat().st_mtime,reverse=True)
            if p.suffix.lower() in ('.png','.jpg','.webp','.gif')][:60]
