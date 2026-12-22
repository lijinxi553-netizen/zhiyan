"""社群动态、表情收藏、绘图、隔离 QQ 登录与小禾陪聊接口。"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..config import DATA_DIR
from ..database import SessionLocal
from ..models import Group, Member, Message, Setting
from ..services import napcat

router = APIRouter()

FANS_DIR = DATA_DIR / "fans"
MEME_DIR = FANS_DIR / "memes"
DRAW_DIR = FANS_DIR / "draw"
for _d in (FANS_DIR, MEME_DIR, DRAW_DIR):
    _d.mkdir(parents=True, exist_ok=True)

IMG_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}


def _pick_group(db, group_id: int | None):
    if group_id:
        g = db.get(Group, group_id)
        if g:
            return g
        raise HTTPException(404, '这个社群不存在，请重新选择')
    return db.query(Group).filter(Group.is_demo == False).order_by(Group.msg_count.desc()).first() or db.query(Group).first()  # noqa: E712


# ---------------- 了解粉丝 ----------------
@router.get("/fans/overview")
def fans_overview(group_id: int | None = None, nick: str = ""):
    from datetime import timedelta
    import re
    from ..services.companion import settings, profile
    with SessionLocal() as db:
        g = _pick_group(db, group_id)
        if not g:
            return {"group": None, "active": [], "lost": [], "mentions": [], "summary": {}}
        anchor = g.last_msg_at
        amap = _avatar_map()
        avatars_on = bool(amap)
        members = db.query(Member).filter(Member.group_id == g.id).all()
        counts = dict(db.query(Message.member_id, func.count(Message.id)).filter(
            Message.group_id == g.id, Message.ts >= anchor - timedelta(days=7)).group_by(Message.member_id).all()) if anchor else {}
        active = [{"id":m.id,"name":m.display_name,"count":counts.get(m.id,0),"last":_s(m.last_at),
                   "core":bool(m.is_core),"avatar":_avatar_for(m,amap)}
                  for m in members if counts.get(m.id,0)]
        active.sort(key=lambda m:m['count'],reverse=True)
        lost=[]
        # Quietness alone is not evidence of sadness. Surface actual recent negative text.
        if anchor:
            rows = db.query(Message,Member).join(Member,Message.member_id==Member.id).filter(
                Message.group_id==g.id,Message.ts>=anchor-timedelta(days=7),
                Message.sentiment=='negative').order_by(Message.ts.desc()).limit(80).all()
            seen=set()
            for msg,m in rows:
                if m.id in seen: continue
                if not re.search('难过|失落|委屈|难受|累|烦|孤独|伤心|崩溃|没人|不开心|不想',msg.content): continue
                seen.add(m.id)
                lost.append({'id':m.id,'name':m.display_name,'why':'近期出现低落表达，可以温柔问候',
                             'evidence':msg.content[:120],'last':_s(msg.ts),'message_id':msg.id,
                             'avatar':_avatar_for(m,amap)})
        aliases = [nick.strip()] if nick.strip() else settings()['owner_names'] + profile()['owner_ids']
        q=db.query(Message,Member).outerjoin(Member,Message.member_id==Member.id).filter(
            Message.group_id==g.id,Message.content.like('%@%'))
        mentions=[]
        for msg,mem in q.order_by(Message.ts.desc()).limit(300).all():
            if not any(re.search(r'@\s*'+re.escape(name)+r'(?![\w\u4e00-\u9fff])',msg.content) or
                       ('qq='+name+']') in msg.content for name in aliases if name): continue
            mentions.append({'id':msg.id,'name':mem.display_name if mem else msg.anon_name,
                             'text':msg.content[:200],'ts':_s(msg.ts),'sentiment':msg.sentiment,
                             'avatar':_avatar_for(mem,amap)})
            if len(mentions)>=30: break
        return {'group':{'id':g.id,'name':g.name,'msg_count':g.msg_count,'member_count':g.member_count},
                'active':active[:12],'lost':lost[:12],'mentions':mentions,
                'summary':{'total_members':len(members),'spoken_members':sum(bool(m.msg_count) for m in members),
                           'msg_total':g.msg_count or 0,'last_at':_s(anchor),'period':'以最后一条已导入消息为基准的近7天',
                           'active_count':len(active),'needs_care_count':len(lost),'avatars_on':avatars_on},
                'note':'低落表达仅供关心参考，不代表心理状态判断；没有新导入记录时不会显示实时结果。'}


def _s(v) -> str:
    return str(v)[:19] if v is not None else ""


def _avatar_map() -> dict[str, str]:
    """从在线 QQ 群成员构建 name_hash -> 头像URL 映射。

    导入记录里的发言人是脱敏的，但 name_hash 由真实昵称算得；
    NapCat 在线时能拿到群成员的真实昵称/群名片，用同样的算法即可精确匹配。
    一个成员可能用 nickname 或 card 出现在历史记录里，两者都纳入映射。
    返回空字典表示当前无在线 QQ，前端会回退到首字头像。
    """
    try:
        if not napcat.online():
            return {}
        from ..services.parsers.base import name_hash
        mapping: dict[str, str] = {}
        for m in napcat.all_group_members():
            uin = m.get('uin', '')
            if not uin.isdigit():
                continue
            url = f"https://q1.qlogo.cn/g?b=qq&nk={uin}&s=100"
            for name in (m.get('nickname'), m.get('card')):
                if name and str(name).strip():
                    mapping.setdefault(name_hash(str(name)), url)
        return mapping
    except Exception:
        return {}


def _avatar_for(member, mapping: dict[str, str]) -> str:
    if not member or not mapping:
        return ""
    url = mapping.get(getattr(member, 'name_hash', '') or '', "")
    if url:
        # 分钟级缓存破坏参数：QQ 头像变更后浏览器不展示旧缓存，实现「实时同步」。
        url += f"&t={int(time.time() // 60)}"
    return url


@router.post("/fans/avatars/refresh")
def refresh_avatars():
    """主动刷新 QQ 群成员头像缓存，供页面「同步头像」按钮调用。"""
    try:
        if not napcat.online():
            return {'ok': False, 'count': 0, 'message': '隔离 QQ 未在线，无法同步头像'}
        members = napcat.all_group_members(refresh=True)
        return {'ok': True, 'count': len(members), 'message': f'已同步 {len(members)} 位群成员头像'}
    except Exception as exc:
        return {'ok': False, 'count': 0, 'message': '同步失败：' + str(exc)[:120]}


# ---------------- 表情包 ----------------
def _meme_list() -> list[dict]:
    from ..services import media_library as media
    from ..services import meme_pool

    shared = [
        {**item, 'caption': item.get('description', ''), 'mood': item['category'],
         'source': '共享表情包'}
        for item in meme_pool.items()
    ]
    names = {item['name'] for item in shared}
    return shared + [item for item in media.items() if item['name'] not in names]


@router.get('/fans/memes')
def memes():
    return {'items':_meme_list()}


@router.get('/fans/memes/{name}')
def meme_file(name:str,w:int=0):
    from ..services import media_library as media
    try: p=media.thumb(name,w) if 64<=w<=1024 else media.path(name)
    except ValueError: raise HTTPException(404,'没有这张表情')
    if not p.is_file(): raise HTTPException(404,'没有这张表情')
    mime={'.png':'image/png','.jpg':'image/jpeg','.jpeg':'image/jpeg','.gif':'image/gif','.webp':'image/webp','.bmp':'image/bmp'}
    return FileResponse(p,media_type=mime[p.suffix.lower()])


@router.post('/fans/memes/upload')
async def meme_upload(files:list[UploadFile]=File(...)):
    from ..services import media_library as media
    if len(files)>30: raise HTTPException(400,'每次最多30张')
    saved=[];duplicates=0;skipped=[]
    for f in files:
        try:
            name,new=media.save(await f.read(media.LIMIT+1))
            if new: saved.append(name)
            else: duplicates+=1
        except ValueError as exc: skipped.append(str(exc))
        finally: await f.close()
    return {'saved':saved,'duplicates':duplicates,'skipped':skipped,'total':len(_meme_list())}


@router.delete('/fans/memes/{name}')
def meme_delete(name:str):
    from ..services import media_library as media
    try: return media.remove_many([name])
    except ValueError as exc: raise HTTPException(400,str(exc))


class MemeBatchDelete(BaseModel):
    names:list[str]=Field(min_length=1,max_length=5000)


@router.post('/fans/memes/batch-delete')
def meme_batch_delete(payload:MemeBatchDelete):
    from ..services import media_library as media
    try: return media.remove_many(payload.names)
    except ValueError as exc: raise HTTPException(400,str(exc))


class MemeLabel(BaseModel):
    caption:str=''
    mood:str=''
    auto_use:bool=False


@router.post('/fans/memes/from-import')
def memes_from_import(group_id:int,limit:int=20):
    import re
    from ..models import ImportLog
    from ..services import media_library as media
    with SessionLocal() as db:
        group=db.get(Group,group_id)
        if not group or group.is_demo: raise HTTPException(400,'请选择导入过真实记录的社群')
        sources=[i.stored_path for i in db.query(ImportLog).filter(ImportLog.group_id==group_id).all()]
        group_name=group.name
    saved=duplicates=skipped=attempts=0
    deadline=time.monotonic()+35
    seen=set()
    for location in sources:
        source=Path(location)
        if not source.is_file() or source.suffix.lower()!='.json': continue
        try: data=json.loads(source.read_text(encoding='utf-8-sig'))
        except (OSError,ValueError): continue
        messages=data.get('messages',[]) if isinstance(data,dict) else data
        if not isinstance(messages,list): continue
        for m in reversed(messages):
            content=m.get('content') or {}
            if not isinstance(content,dict): continue
            candidates=[]
            for e in content.get('elements',[]):
                if not isinstance(e,dict) or e.get('type') not in ('image','pic','mface','marketface'): continue
                detail=e.get('data') or e.get('image') or e
                if not isinstance(detail,dict): continue
                for key in ('url','file','fileName','filename','path'):
                    if detail.get(key): candidates.append(str(detail[key]))
            candidates += re.findall(r'\[图片:([^\]]+)\]',content.get('text',''))
            for candidate in candidates:
                if candidate in seen: continue
                seen.add(candidate); attempts+=1
                try:
                    if candidate.startswith(('http://','https://')): raw=media.download(candidate)
                    else:
                        basename=Path(candidate.replace('\\','/')).name
                        if Path(basename).suffix.lower() not in IMG_EXT: continue
                        paths=[source.parent/basename,source.parent/'images'/basename,source.parent/'resources'/basename,source.parent/'assets'/basename]
                        local=next((p for p in paths if p.resolve().is_relative_to(source.parent.resolve()) and p.is_file()),None)
                        if not local: raise ValueError('原文件未包含图片资源')
                        if local.stat().st_size>media.LIMIT: raise ValueError('图片过大')
                        raw=local.read_bytes()
                    _,new=media.save(raw,'导入 · '+group_name)
                    saved+=int(new);duplicates+=int(not new)
                except Exception: skipped+=1
                if saved>=min(30,max(1,limit)) or attempts>=60 or time.monotonic()>deadline: break
            if saved>=min(30,max(1,limit)) or attempts>=60 or time.monotonic()>deadline: break
        if saved>=min(30,max(1,limit)) or attempts>=60 or time.monotonic()>deadline: break
    return {'saved':saved,'duplicates':duplicates,'skipped':skipped,'total':len(_meme_list()),
            'message':'旧记录只有文件名、没有原图或链接已过期时无法恢复；可以登录 QQ 后从最近群消息收集，或直接上传。'}


@router.patch('/fans/memes/{name}')
def meme_label(name:str,payload:MemeLabel):
    from ..services import media_library as media
    from ..services import meme_pool
    try:
        if name in meme_pool.load_catalog():
            return meme_pool.update_item(name, {'description': payload.caption, 'category': payload.mood})
        return media.label(name,payload.caption,payload.mood,payload.auto_use)
    except ValueError as exc: raise HTTPException(400,str(exc))


@router.post('/fans/memes/collect')
def meme_collect(group_id:str,limit:int=20):
    from ..services import media_library as media
    if not napcat.online(): raise HTTPException(400,'隔离 QQ 尚未登录，请先扫码')
    saved=0;duplicates=0;skipped=0
    deadline=time.monotonic()+35
    for m in napcat.history(group_id,60):
        for url in m.get('images') or []:
            if saved+duplicates+skipped>=max(1,min(limit,30)) or time.monotonic()>deadline: break
            try:
                _,new=media.save(media.download(url),'群 '+group_id)
                saved+=int(new);duplicates+=int(not new)
            except Exception: skipped+=1
        if saved+duplicates+skipped>=max(1,min(limit,30)) or time.monotonic()>deadline: break
    return {'saved':saved,'duplicates':duplicates,'skipped':skipped,'total':len(_meme_list()),
            'message':'已保留可读取的图片；过期链接已跳过。群图片需要你确认后才作为表情自动使用。'}


class SendPayload(BaseModel):
    group_id:str=Field(pattern=r'^\d{5,20}$')
    name:str=Field(default='',max_length=120)
    caption:str=Field(default='',max_length=1000)


@router.post('/fans/memes/send')
def meme_send(payload:SendPayload):
    """文字先发，隔 2~4 秒再补表情；返回两段各自的真实结果，前端据此提示。"""
    from ..services import media_library as media
    try:
        from ..services import qq_target
        qq_target.require_group(payload.group_id)
        text=payload.caption.strip()
        p=media.path(payload.name) if payload.name else None
        if p is not None and not p.is_file(): raise ValueError('没有这张表情')
        if not text and p is None: raise ValueError('请写一句话，或选一张表情')
        if text and p:
            result=napcat.send_reply(payload.group_id,text,p,
                can_continue=lambda: (not media.metadata().get(payload.name,{}).get('hidden')) and str(qq_target.group_id(payload.group_id))==payload.group_id)
        else:
            result=napcat.send_message(payload.group_id,text,p)
        text_sent=bool(result.get('text_sent', bool(text)))
        image_sent=bool(result.get('image_sent', bool(p) and not text))
        warning=result.get('text_error') or result.get('image_error') or ''
        return {'ok':text_sent or image_sent,'text_sent':text_sent,'image_sent':image_sent,
                'delay_ms':result.get('delay_ms',0),'warning':warning}
    except Exception as exc:
        from ..services import connection_recovery
        connection_recovery.record('手动发送失败：' + str(exc)[:180], True)
        raise HTTPException(400,str(exc))


class RetrySticker(BaseModel):
    group_id:str=Field(pattern=r'^\d{5,20}$')
    name:str=Field(min_length=1,max_length=120)


@router.post('/fans/memes/send-sticker')
def meme_send_sticker(payload:RetrySticker):
    """补发：文字已经成功、只有表情失败时使用。"""
    from ..services import media_library as media
    try:
        from ..services import qq_target
        qq_target.require_group(payload.group_id)
        p=media.path(payload.name)
        if not p.is_file(): raise ValueError('没有这张表情')
        napcat.send_sticker_only(payload.group_id,p)
        return {'ok':True,'image_sent':True}
    except Exception as exc: raise HTTPException(400,str(exc))

class DrawPayload(BaseModel):
    prompt:str
    size:str='1024x1024'


class DrawSettingsPayload(BaseModel):
    provider:str='codex'
    base_url:str|None=None
    model:str|None=None
    api_key:str|None=None


@router.get('/fans/draw/settings')
def draw_settings():
    from ..services import drawing
    return drawing.config()


@router.post('/fans/draw/settings')
def save_draw_settings(payload:DrawSettingsPayload):
    from ..services import drawing
    try: return drawing.save_config(**payload.model_dump())
    except ValueError as exc: raise HTTPException(400,str(exc))


@router.get('/fans/draw/gallery')
def draw_gallery():
    from ..services import drawing
    return {'items':drawing.gallery()}


@router.get('/fans/draw/jobs/{ident}')
def draw_job(ident:str):
    from ..services import drawing
    try: return drawing.job(ident)
    except ValueError as exc: raise HTTPException(404,str(exc))


@router.post('/fans/draw')
def draw(payload:DrawPayload):
    from ..services import drawing
    try: return drawing.submit(payload.prompt,payload.size)
    except ValueError as exc: raise HTTPException(400,str(exc))


@router.get('/fans/draw/{name}')
def draw_file(name:str):
    p=(DRAW_DIR/name).resolve()
    if p.parent!=DRAW_DIR.resolve() or p.suffix.lower() not in IMG_EXT or not p.is_file(): raise HTTPException(404,'没有这张图')
    return FileResponse(p)


@router.post("/fans/draw/send")
def draw_send(payload:SendPayload):
    p=(DRAW_DIR/payload.name).resolve()
    if p.parent!=DRAW_DIR.resolve() or p.suffix.lower() not in IMG_EXT or not p.is_file(): raise HTTPException(404,'没有这张图')
    try:
        from ..services import qq_target
        qq_target.require_group(payload.group_id)
        result=napcat.send_message(payload.group_id,payload.caption[:240],p)
        text_sent=bool(result.get('text_sent', bool(payload.caption.strip())))
        image_sent=bool(result.get('image_sent', not payload.caption.strip()))
        return {'ok':text_sent or image_sent,'text_sent':text_sent,'image_sent':image_sent,
                'warning':result.get('text_error') or result.get('image_error') or ''}
    except Exception as exc: raise HTTPException(400,str(exc))


# ---------------- QQ 账号（换号无缝衔接） ----------------
@router.post('/fans/qq/restart')
def qq_restart():
    from ..services import qq_restart as service
    return service.request()


@router.get('/fans/qq/restart')
def qq_restart_status():
    from ..services import qq_restart as service
    return service.status()


@router.get("/fans/qq")
def qq_state():
    st = napcat.login_state()
    groups=[]
    if st.get('is_login') and st.get('source') == 'onebot':
        from ..services import qq_target
        st['avatar'] = f"https://q1.qlogo.cn/g?b=qq&nk={st['uin']}&s=100"
        return {'state': st, 'accounts': [st['uin']], 'groups': qq_target.choices(), 'online': True}
    if st.get('is_login'):
        st.update(napcat.me())
        groups=napcat.groups()
    return {"state": st, "accounts": napcat.accounts(), "groups": groups, "online": bool(st.get('is_login'))}


@router.post("/fans/qq/switch")
def qq_switch(uin: str):
    try:
        res = napcat.switch(uin)
        return {"result": res, "pending": bool(res.get("pending", True))}
    except Exception as exc:
        raise HTTPException(400, str(exc))


@router.get("/fans/qq/qr")
def qq_qr():
    try:
        return Response(content=napcat.qr_png(), media_type="image/png",
                        headers={"Cache-Control": "no-store"})
    except Exception as exc:
        raise HTTPException(400, str(exc))


@router.get("/fans/qq/wait")
def qq_wait(seconds: int = 90):
    st = napcat.wait_login(max(10, min(seconds, 170)))
    st.update(napcat.me())
    return {"state": st, "groups": napcat.groups()}


@router.post('/fans/qq/new-login')
def qq_new_login():
    try: return napcat.switch('')
    except Exception as exc: raise HTTPException(400,str(exc))


@router.post('/fans/qq/refresh')
def qq_refresh(force:bool=False):
    return napcat.qr_session(force)


@router.get('/companion')
def companion_state():
    from ..services import companion
    return companion.status()


class CompanionSettings(BaseModel):
    name:str='蓝鲸鲸'
    enabled:bool=False
    groups:list[str]=[]
    probability:float=0.08
    cooldown:int=180
    draw_in_group:bool=False


@router.post('/companion/settings')
def companion_settings(payload:CompanionSettings):
    from ..services import companion
    return companion.save(payload.model_dump())


class VoiceSettings(BaseModel):
    # 全部可选：只更新前端本次显式传入的字段，避免默认值覆盖其它设置
    enabled: Optional[bool] = None
    zhiyan_on: Optional[bool] = None   # 知言：语音开 / 文字关
    whale_on: Optional[bool] = None    # 蓝鲸鲸：语音开 / 文字关
    mode: Optional[str] = None         # auto=每条回复都发语音；manual=仅口令触发
    zhiyan_voice: Optional[str] = None
    whale_voice: Optional[str] = None


@router.get('/companion/voice-settings')
def companion_voice_state():
    from ..services import companion, tts
    from ..config import DATA_DIR
    return {**companion.voice_settings(), 'available': tts.available(),
            'voice_source': tts.voice_source(),
            'voice_options': tts.VOICE_OPTIONS}


@router.post('/companion/voice-settings')
def companion_voice_save(payload: VoiceSettings):
    from ..services import companion
    # 只传显式给出的字段，避免 None 覆盖已有设置
    return companion.save_voice({k: v for k, v in payload.model_dump().items() if v is not None})


@router.post('/companion/voice-test')
def companion_voice_test(payload: dict):
    """试听：把一段文本合成 silk，返回 base64 供前端 <audio> 播放（不落库不发群）。"""
    from ..services import tts
    import base64
    text = str(payload.get('text') or '你好呀，我是知言，很高兴认识你。')[:200]
    persona = payload.get('persona') if payload.get('persona') in ('whale', 'zhiyan') else 'zhiyan'
    silk = tts.synthesize(text, persona=persona)
    if not silk:
        raise HTTPException(400, '语音合成失败，请检查网络或依赖')
    return {'audio': base64.b64encode(silk).decode(), 'format': 'silk', 'persona': persona}


@router.post('/companion/style/refresh')
def companion_style():
    from ..services import companion
    return companion.profile(refresh=True)


class CompanionMessage(BaseModel):
    text:str
    context:list[dict]=[]
    persona:str|None=None   # 可选：临时指定 whale/zhiyan 预览，不传则用当前设置


@router.post('/companion/preview')
def companion_preview(payload:CompanionMessage):
    from ..services import companion,drawing
    if not payload.text.strip() or len(payload.text)>800: raise HTTPException(400,'消息请写1～800字')
    try:
        if payload.text.strip().startswith(('画一张','帮我画','画个','绘图：')):
            prompt = payload.text.removeprefix('绘图：').strip()
            return {'text':'好呀，这张交给我。\n我慢慢画，你先歇一会儿。\n（尾巴轻轻摆了一下）画好了就给你看啦。','drawing':drawing.submit(prompt)}
        if payload.persona == 'whale':
            return companion._reply_whale(payload.text, payload.context)
        if payload.persona == 'zhiyan':
            return companion._reply_zhiyan(payload.text, payload.context)
        return companion.reply(payload.text,payload.context)
    except Exception as exc: raise HTTPException(400,str(exc))


class CompanionLocalIn(BaseModel):
    group_id: int
    message_id: int | None = None   # 不传则取该群最新一条
    save: bool = False              # 默认只预览、不落库；确认后才由 reply-confirm 落库并发群
    persona: str | None = None      # 可选：whale=蓝鲸鲸 / zhiyan=知言；不传则跟随当前设置


@router.post('/companion/reply-imported')
def companion_reply_imported(payload:CompanionLocalIn):
    """让蓝鲸鲸/知言接本地导入群里的某条消息，先生成预览（不落库、不发群）。

    用户点「确认发送」后再调 reply-confirm 落库并按文字/语音设置发到 QQ 群。
    """
    from ..services import companion
    with SessionLocal() as db:
        group = db.get(Group, payload.group_id)
        if not group: raise HTTPException(404,'群不存在')
        q = select(Message).where(Message.group_id == payload.group_id)
        target = None
        if payload.message_id:
            target = db.get(Message, payload.message_id)
            if not target or target.group_id != payload.group_id:
                raise HTTPException(404,'消息不存在或不属于该群')
        else:
            target = db.scalars(q.order_by(Message.ts.desc()).limit(1)).first()
        if not target: raise HTTPException(400,'该群还没有消息，先导入聊天记录')
        # 取目标消息前后各若干条作为上下文
        window = db.scalars(
            q.order_by(Message.ts).where(Message.ts <= target.ts).limit(8)
        ).all()
        context = [{'name': m.anon_name, 'text': m.content[:120]} for m in window[-8:]]
        text = target.content
    cfg = companion.settings()
    persona = payload.persona if payload.persona in ('whale', 'zhiyan') else (cfg.get('persona') or 'whale')
    bot_name = '知言' if persona == 'zhiyan' else cfg['name']
    try:
        if persona == 'zhiyan':
            result = companion._reply_zhiyan(text, context)
        elif persona == 'whale':
            result = companion._reply_whale(text, context)
        else:
            result = companion.reply(text, context)
    except Exception as exc:
        raise HTTPException(400,str(exc))
    saved = None
    if payload.save:
        saved = _save_bot_reply(payload.group_id, result['text'], persona)
    return {**result, 'source_message': {'id': target.id, 'content': text[:200]}, 'saved': saved,
            'persona': persona, 'bot_name': bot_name}


def _save_bot_reply(group_id: int, text: str, persona: str | None = None):
    """把机器人回复写进指定群的历史消息（蓝鲸鲸 / 知言分别署名）。"""
    from datetime import datetime
    from ..services import companion
    cfg = companion.settings()
    persona = persona if persona in ('whale', 'zhiyan') else (cfg.get('persona') or 'whale')
    bot_name = '知言' if persona == 'zhiyan' else cfg['name']
    with SessionLocal() as db:
        grp = db.get(Group, group_id)
        if not grp:
            raise HTTPException(404, '群不存在')
        now = datetime.now()
        bot_msg = Message(
            group_id=group_id, member_id=None, anon_name=bot_name, ts=now,
            content=text, msg_type='text', sentiment='neutral', sentiment_score=0.0,
            char_len=len(text), hour=now.hour, weekday=now.weekday(),
        )
        db.add(bot_msg)
        grp.msg_count = (grp.msg_count or 0) + 1
        db.commit()
        db.refresh(bot_msg)
        return {'id': bot_msg.id, 'ts': now.strftime('%Y-%m-%d %H:%M'),
                'persona': persona, 'name': bot_name}


class CompanionConfirmIn(BaseModel):
    group_id: int
    text: str
    persona: str | None = None
    message_id: int | None = None


def _qq_group_for_local(group_id: int):
    """本地群 → 绑定的真实 QQ 群号（由 qq_history_group:<群号> 设置映射）。"""
    with SessionLocal() as db:
        rows = db.scalars(select(Setting).where(Setting.value == str(group_id))).all()
    for row in rows:
        key = row.key or ''
        if key.startswith('qq_history_group:'):
            return key.split(':', 1)[1]
    return ''


def _deliver_to_qq(group_id: int, text: str, persona: str = ''):
    """确认后把接话回复发到绑定的 QQ 群：按主页语音/文字设置决定发语音还是文字。"""
    from ..services import companion, napcat as _napcat, tts
    qq_gid = _qq_group_for_local(group_id)
    if not qq_gid:
        return {'sent': False, 'qq_group': '', 'via': '', 'error': '这个群是本地导入的存档群，还没绑定真实 QQ 群'}
    try:
        if not _napcat.online():
            return {'sent': False, 'qq_group': qq_gid, 'via': '', 'error': 'QQ 机器人未登录，请先在「隔离 QQ」里扫码'}
        # 发之前把机器人本号的群名片改成对应角色名（蓝鲸鲸 / 知言）
        try:
            card = '知言' if persona == 'zhiyan' else (companion.settings().get('name') or '蓝鲸鲸')
            info = _napcat.self_info() or {}
            uin = str(info.get('user_id') or info.get('uin') or '')
            if uin:
                _napcat.set_group_card(qq_gid, uin, card)
        except Exception:
            pass
        # 按主页设置决定语音 / 文字（与群聊自动回复一致）
        vs = companion.voice_settings()
        role_key = 'zhiyan_on' if persona == 'zhiyan' else 'whale_on'
        voice_on = bool(vs.get('enabled')) and bool(vs.get(role_key)) and (vs.get('mode') == 'auto')
        if voice_on and tts.available():
            voice = vs.get('zhiyan_voice') if persona == 'zhiyan' else vs.get('whale_voice')
            silk = tts.synthesize(text, persona=persona, voice=voice)
            if silk:
                _napcat.send_voice(qq_gid, silk)
                return {'sent': True, 'qq_group': qq_gid, 'via': 'voice', 'error': ''}
            # 语音合成失败 → 降级为文字
        _napcat.send_message(qq_gid, text)
        return {'sent': True, 'qq_group': qq_gid, 'via': 'text', 'error': ''}
    except Exception as exc:
        return {'sent': False, 'qq_group': qq_gid, 'via': '', 'error': str(exc)[:200]}


@router.post('/companion/reply-confirm')
def companion_reply_confirm(payload: CompanionConfirmIn):
    """用户预览确认后：把回复写入本地群历史，并按文字/语音设置发到 QQ 群。"""
    text = (payload.text or '').strip()
    if not text or len(text) > 4000:
        raise HTTPException(400, '回复内容不能为空（且不超过4000字）')
    saved = _save_bot_reply(payload.group_id, text, payload.persona)
    delivery = _deliver_to_qq(payload.group_id, text, saved.get('persona') or '')
    return {'saved': saved, 'delivered': bool(delivery.get('sent')), 'delivery': delivery}
