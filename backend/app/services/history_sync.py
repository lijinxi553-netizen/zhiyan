"""Receive selected QQ history into the normal local chat database."""
import threading
import time
from datetime import datetime
from ..database import SessionLocal
from ..models import Group, Setting
from . import napcat, connection_recovery
from .importer import apply_import
from .parsers.base import RawMessage, ParseResult
_lock = threading.RLock()
_state = {}
_signatures = {}

def status(group):
    return dict(_state.get(str(group), {'imported': 0, 'checked_at': 0, 'error': ''}))

def sync(group, name, messages=None):
    group = str(group)
    with _lock:
        state = _state.setdefault(group, {'imported': 0, 'checked_at': 0, 'error': ''})
        try:
            if messages is None:
                data = napcat.onebot('get_group_msg_history', {'group_id': int(group), 'count': 120}, timeout=20).get('data') or {}
                messages = []
                for m in data.get('messages') or []:
                    segments = m.get('message') or []
                    if isinstance(segments, str): segments = [{'type': 'text', 'data': {'text': segments}}]
                    sender = m.get('sender') or {}
                    text = ''.join(str((s.get('data') or {}).get('text') or '') for s in segments if s.get('type') == 'text')
                    images = [str((s.get('data') or {}).get('url') or (s.get('data') or {}).get('file') or '') for s in segments if s.get('type') == 'image']
                    messages.append({'text': text, 'images': images, 'ts': int(m.get('time') or 0), 'name': sender.get('card') or sender.get('nickname') or '', 'user_id': str(m.get('user_id') or sender.get('user_id') or '')})
            rows = []
            for m in messages:
                text = m.get('text') or ''
                if m.get('images'): text += '\n' + '\n'.join('[图片] ' + str(u) for u in m['images'])
                if not text.strip() or not m.get('ts'): continue
                rows.append(RawMessage(datetime.fromtimestamp(m['ts']), str(m.get('name') or m.get('user_id') or '群成员'), text, 'image' if m.get('images') else 'text'))
            state.update(checked_at=int(time.time()), error='')
            if not rows: return {**state, 'message': '最近暂无可拉取的群消息；保持接收后，新消息会自动保存。'}
            signature = tuple((m.ts.isoformat(), m.sender, m.content) for m in rows)
            if _signatures.get(group) == signature: return {**state, 'message': '记录已是最新，正在接收新消息。'}
            with SessionLocal() as db:
                key = 'qq_history_group:' + group
                mapping = db.get(Setting, key)
                local = db.get(Group, int(mapping.value)) if mapping else None
                if local is None:
                    local = Group(name=name or ('QQ群' + group), platform='QQ', description='QQ自动接收，群号 ' + group)
                    db.add(local); db.flush()
                    if mapping: mapping.value = str(local.id)
                    else: db.add(Setting(key=key, value=str(local.id)))
                    db.commit()
                local_id = local.id
                try:
                    result = apply_import(db, local, ParseResult(ok=True, fmt='qq-live', messages=rows), filename='qq-live-' + group + '.json')
                    inserted = result.get('imported_rows', result.get('imported', 0))
                except ValueError as exc:
                    db.rollback()
                    if '完全重复' not in str(exc): raise
                    inserted = 0
                state.update(local_group_id=local_id, imported=state['imported'] + inserted)
            _signatures[group] = signature
            return {**state, 'message': '群消息已保存，可在工作台和历史记录查看。'}
        except Exception as exc:
            state.update(error=str(exc)[:200], checked_at=int(time.time()))
            connection_recovery.record('群消息拉取失败：' + state['error'], True)
            raise
