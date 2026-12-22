"""Validated, deduplicated stickers with optional meaning labels for the companion."""
import hashlib
import io
import json
import random
import threading
import time
import re
import copy
from collections import deque
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from PIL import Image

from ..config import DATA_DIR, PROJECT_DIR

ROOT = DATA_DIR / 'fans' / 'memes'
ROOT.mkdir(parents=True, exist_ok=True)
META = ROOT / 'library.json'
_lock = threading.Lock()
LIMIT = 6 * 1024 * 1024
MOODS = ('开心','安慰','疑惑','晚安','加油','傲娇','害羞','招呼','日常','难过')
_recent_choices = deque(maxlen=20)
PREFERRED_SOURCE = PROJECT_DIR/'png蓝鲸鲸'/'蓝鲸鲸表情包'/'大肥鱼等Ai娘打包好的表情包【每500张一组】'/'【动图1-265】大肥鱼表情'
_meta_cache = {'key':None,'value':{}}


def path(name):
    from . import meme_pool

    if name in meme_pool.load_catalog():
        return meme_pool.image_path(name)
    p = (ROOT / name).resolve()
    if p.parent != ROOT.resolve() or p.suffix.lower() not in ('.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp'):
        raise ValueError('无效的图片名称')
    meta = _metadata_read().get(name,{})
    if meta.get('hidden'): raise ValueError('这张图片已从收藏中移除')
    if p.is_file(): return p
    original = meta.get('original_path')
    if original:
        candidate = Path(original).resolve()
        # Copied projects retain the previous absolute root in library.json.
        # Rebase only the same preferred collection onto this project's files.
        preferred = PREFERRED_SOURCE.resolve()
        source_parts = tuple(part.casefold() for part in Path(original).parent.parts[-4:])
        local_parts = tuple(part.casefold() for part in PREFERRED_SOURCE.parts[-4:])
        if source_parts == local_parts:
            candidate = (preferred / Path(original).name).resolve()
        if candidate.parent != preferred or candidate.suffix.lower() not in ('.png','.jpg','.jpeg','.webp','.gif','.bmp'):
            raise ValueError('图片来源不在指定目录中')
        return candidate
    return p


_THUMBS = ROOT / '.thumbs'


def thumb(name, width=320):
    """小尺寸预览图（列表用），首次访问生成后缓存到 .thumbs。GIF 保留原图以维持动图。"""
    src = path(name)
    if not src.is_file():
        return src
    if src.suffix.lower() == '.gif' and src.stat().st_size <= 3 * 1024 * 1024:
        return src
    _THUMBS.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha1(f'{src.resolve()}|{src.stat().st_mtime_ns}|{width}'.encode()).hexdigest()[:16]
    target = _THUMBS / f'{key}.jpg'
    if target.is_file():
        return target
    try:
        with Image.open(src) as im:
            im.seek(0)
            frame = im.convert('RGBA')
            canvas = Image.new('RGB', frame.size, (255, 255, 255))
            canvas.paste(frame, mask=frame.split()[-1])
            canvas.thumbnail((width, width * 2), Image.LANCZOS)
            canvas.save(target, 'JPEG', quality=82, optimize=True, progressive=True)
        return target
    except Exception:
        return src

def _metadata_read():
    try:
        stat=META.stat(); key=(str(META.resolve()),stat.st_mtime_ns,stat.st_size)
        if _meta_cache['key'] != key:
            _meta_cache.update(key=key,value=json.loads(META.read_text(encoding='utf-8')))
        return _meta_cache['value']
    except (OSError, ValueError): return {}


def metadata():
    return copy.deepcopy(_metadata_read())


def remove_many(names):
    """Remove from the library atomically; keep originals recoverable on disk."""
    names = list(dict.fromkeys(names))
    with _lock:
        data = metadata()
        for name in names:
            target = (ROOT / name).resolve()
            if target.parent != ROOT.resolve() or target.suffix.lower() not in ('.png','.jpg','.jpeg','.gif','.webp','.bmp'):
                raise ValueError('无效的图片名称，未删除任何表情')
            if name not in data and not target.is_file():
                raise ValueError('有图片已不存在，请刷新后再试')
        removed = 0
        for name in names:
            meta = data.setdefault(name, {})
            removed += int(not meta.get('hidden'))
            meta.update(hidden=True, auto_use=False, reviewed=True)
        tmp = META.with_suffix('.tmp')
        tmp.write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8')
        tmp.replace(META)
    return {'ok': True, 'deleted': removed, 'message': f'已从表情库移除 {removed} 张，原始文件保留'}


def identifier(image):
    target=str(image.resolve())
    for name,meta in _metadata_read().items():
        original=meta.get('original_path')
        if not original or meta.get('hidden'): continue
        if original == target: return name
        if Path(original).name == image.name:
            try:
                if str(path(name)) == target: return name
            except ValueError: pass
    return image.name


def items():
    data=metadata(); names={p.name for p in ROOT.iterdir() if p.suffix.lower() in ('.jpg','.jpeg','.png','.gif','.webp','.bmp')}
    names.update(data)
    out=[]
    for name in names:
        meta=data.get(name,{})
        if meta.get('hidden'): continue
        try:
            p=path(name)
            if not p.is_file(): continue
            stat=p.stat()
            out.append({'name':name,'size':stat.st_size,'mtime':int(stat.st_mtime),
                        **{k:v for k,v in meta.items() if k not in ('original_path','source_directory')}})
        except (OSError,ValueError): continue
    return sorted(out,key=lambda item:(item.get('priority',0),item.get('mtime',0)),reverse=True)


def reconcile():
    """Index existing files; move only byte-identical copies into a recoverable folder."""
    removed=0
    with _lock:
        data=metadata(); known={}
        trash=ROOT/'trash'
        for p in sorted(ROOT.iterdir(),key=lambda p:p.stat().st_mtime,reverse=True):
            if not p.is_file() or p.suffix.lower() not in ('.png','.jpg','.jpeg','.webp','.gif','.bmp'): continue
            digest=hashlib.sha256(p.read_bytes()).hexdigest()
            if digest in known:
                trash.mkdir(exist_ok=True)
                dest=trash/p.name
                if dest.exists(): dest=trash/(str(int(time.time()))+'_'+p.name)
                p.replace(dest); removed+=1
                continue
            known[digest]=p.name
            data.setdefault(p.name,{'source':'群聊收藏','caption':'','mood':'','auto_use':False})['sha256']=digest
        tmp=META.with_suffix('.tmp');tmp.write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8');tmp.replace(META)
    return removed


def label(name, caption, mood, auto_use):
    if not path(name).is_file(): raise ValueError('图片不存在')
    if mood not in (*MOODS, ''): raise ValueError('请选择表情含义')
    with _lock:
        data = metadata()
        data.setdefault(name, {}).update(caption=caption[:60], mood=mood, auto_use=bool(auto_use and mood),reviewed=True,auto_labeled=False,review_status='已确认',review_reason='')
        tmp = META.with_suffix('.tmp')
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8'); tmp.replace(META)
    return data[name]


def save(raw, source='上传'):
    if not raw or len(raw) > LIMIT: raise ValueError('单张图片请小于 6MB')
    try:
        with Image.open(io.BytesIO(raw)) as im:
            fmt, size = im.format, im.size
            im.verify()
        if size[0] * size[1] > 25_000_000: raise ValueError('图片尺寸过大')
    except Exception as exc: raise ValueError('图片损坏或不是可识别的图片') from exc
    ext = {'PNG':'.png','JPEG':'.jpg','GIF':'.gif','WEBP':'.webp','BMP':'.bmp'}.get(fmt)
    if not ext: raise ValueError('请使用 PNG、JPG、GIF 或 WebP')
    digest = hashlib.sha256(raw).hexdigest()
    name = digest[:32] + ext
    dest = ROOT / name
    if dest.exists(): return name, False
    with _lock:
        data = metadata()
        for existing, meta in data.items():
            if meta.get('hidden'): continue
            if meta.get('sha256') == digest and path(existing).is_file(): return existing, False
        dest.write_bytes(raw)
        data[name] = {'source': source[:80], 'caption': '', 'mood': '', 'auto_use': False, 'sha256':digest}
        tmp = META.with_suffix('.tmp'); tmp.write_text(json.dumps(data, ensure_ascii=False),encoding='utf-8'); tmp.replace(META)
    return name, True


def download(url):
    u = urlsplit(url)
    host = (u.hostname or '').lower()
    if u.scheme not in ('https', 'http') or u.username or u.password or u.port not in (None,80,443) or not any(
        host.endswith('.' + domain) or host == domain for domain in ('qq.com', 'qpic.cn', 'qq.com.cn')):
        raise ValueError('只收集 QQ 消息中的图片链接')
    deadline = time.monotonic() + 15
    with httpx.Client(timeout=httpx.Timeout(10, connect=4), trust_env=False, follow_redirects=False) as client:
        with client.stream('GET',url) as r:
            r.raise_for_status(); chunks=[]; size=0
            for chunk in r.iter_bytes():
                if time.monotonic() > deadline: raise ValueError('这张图片读取较慢，已跳过')
                size += len(chunk)
                if size > LIMIT: raise ValueError('图片超过 6MB')
                chunks.append(chunk)
    return b''.join(chunks)


def choose(text, user_text='', mood=None, query=None):
    if mood == '不配图' or re.search(r'别发(?:图|表情)|不要(?:图片|表情)|纯文字', user_text): return None
    if re.search(r'(?:不要|别|不许|不想)[^，。！？,!?\s]{0,3}(?:摸头|摸摸|抱我|抱抱|贴贴)',user_text): return None
    # Concrete actions take precedence over a broad mood such as "害羞".
    if re.search('抱抱|抱一下|摸摸|摸头',user_text): mood='安慰'
    elif re.search('晚安|去睡啦|去睡了',user_text): mood='晚安'
    if mood not in MOODS:
        mood = next((value for keys,value in [
            ('晚安|睡觉|睡啦|睡了|熬夜','晚安'),('难过|委屈|辛苦|抱抱|陪你|陪着|累了','安慰'),
            ('害羞|脸红|喜欢你|摸摸|贴贴','害羞'),('气鼓鼓|大肥鱼|不服输|不理你|圆润','傲娇'),
            ('加油|可以的|慢慢来|鼓掌|坚持','加油'),('开心|好耶|哈哈|庆祝|高兴','开心'),
            ('早安|早呀|回来啦|你好|在呀|我来了','招呼'),('怎么|疑惑|不明白|想一想','疑惑')]
            if re.search(keys, text+' '+user_text)), '日常')
    entries=[]
    for name,meta in metadata().items():
        if not meta.get('auto_use') or meta.get('hidden'): continue
        entries.append((name,meta))
    matches = [(name,meta) for name,meta in entries if meta.get('mood') == mood]
    if not matches: return None
    reviewed = [(name, meta) for name, meta in matches if meta.get('reviewed')]
    priority = max(meta.get('priority',0) for _,meta in matches)
    matches = [(name,meta) for name,meta in matches if meta.get('priority',0) == priority]
    if not reviewed and all(meta.get('secondary') for _,meta in matches) and random.random() >= .1: return None
    words=text+' '+user_text
    scores={name:sum(1 for word in meta.get('keywords',[]) if word in words) for name,meta in matches}
    from .sticker_search import rank, default_query, caption, caption_compatible
    exact_action = bool(re.search('抱抱|抱一下|摸摸|摸头|晚安', user_text))

    def reviewed_fallback():
        for name, meta in sorted(reviewed, key=lambda item: (
            sum(word in words for word in item[1].get('keywords', [])),
            item[0] not in _recent_choices,
        ), reverse=True):
            if exact_action and not any(word in user_text for word in meta.get('keywords', [])):
                continue
            try:
                candidate = path(name)
                if not candidate.is_file():
                    continue
                image_caption = caption(candidate)
                # An unavailable OCR runtime can still use human-reviewed keywords.
                if image_caption is None:
                    compatible = any(word in words for word in meta.get('keywords', []))
                else:
                    compatible = caption_compatible(image_caption, mood, user_text, text)
                if compatible:
                    _recent_choices.append(name)
                    return candidate
            except (OSError, ValueError):
                continue
        return None

    visual=rank([name for name,_ in matches],query or default_query(mood,user_text))
    if visual:
        ranked=[]
        for name,meta in matches:
            similarity=visual.get(name,-1)
            trusted_exact=bool(exact_action and meta.get('reviewed') and scores[name])
            if similarity < (.19 if trusted_exact else .24): continue
            value=similarity + min(scores[name],2)*.008 + (.006 if meta.get('reviewed') else 0)
            if trusted_exact:value+=.05
            if name in _recent_choices: value-=.025
            ranked.append((value,name))
        ranked.sort(reverse=True)
        checked=[]
        # Look at actual Chinese text as well as the visual match: a hug picture
        # labelled "摸鱼" is not a good answer to someone asking for comfort.
        for value,name in ranked[:12]:
            try:
                candidate=path(name)
                if not candidate.is_file():continue
                image_caption=caption(candidate)
                if not caption_compatible(image_caption,mood,user_text,text):continue
                bonus=.015 if image_caption and any(word in image_caption and word in user_text for word in ('抱抱','摸摸','晚安','加油','早安')) else 0
                checked.append((value+bonus,name))
                if len(checked)>=4:break
            except (OSError,ValueError):continue
        ranked=sorted(checked,reverse=True)
        if not ranked:return reviewed_fallback()
        # Choose within a narrow near-best band: variety without random unrelated pictures.
        near=[name for value,name in ranked[:4] if value >= ranked[0][0]-.009]
        for selected in random.sample(near,len(near)):
            try:
                candidate=path(selected)
                if candidate.is_file():
                    _recent_choices.append(selected)
                    return candidate
            except (ValueError,OSError): pass
        return reviewed_fallback()
    # If the local index is unavailable, use annotated keyword matches only.
    matches=[(name,meta) for name,meta in matches if not meta.get('auto_labeled')]
    if not matches:return reviewed_fallback()
    scores={name:scores[name] for name,_ in matches}
    best=max(scores.values())
    options = [name for name,_ in matches if not exact_action or scores[name] == best]
    fresh = [name for name in options if name not in _recent_choices]
    available=fresh or options
    # Weighted variety: annotated examples get a boost, rather than excluding all newly indexed pictures.
    for _ in range(min(10,len(available))):
        selected = random.choices(available,weights=[1+scores[name]*3 for name in available],k=1)[0]
        try:
            candidate=path(selected)
            if candidate.is_file():
                _recent_choices.append(selected)
                return candidate
        except (OSError,ValueError): pass
        available.remove(selected)
    return reviewed_fallback()
