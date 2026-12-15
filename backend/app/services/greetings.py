"""Opt-in noon greetings using only artwork explicitly uploaded here."""
import base64
import hashlib
import io
import json
import random
import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image, ImageOps
from ..config import DATA_DIR
from . import napcat, qq_target

ROOT = DATA_DIR / 'greetings'
STATE = ROOT / 'state.json'
LOCK = threading.RLock()
SENDING = threading.Lock()
STOP = threading.Event()
_thread = None
CHINA = timezone(timedelta(hours=8))
TEXTS = [
    '累了就歇一小会儿，今天不用一直很厉害。愿你接下来的时间轻松一点。',
    '给正在忙的你留一点安静。喝口水、松松肩膀，事情可以一件一件来。',
    '愿你今天被好好对待，也记得把一点温柔留给自己。',
    '送你一张画，陪你缓一口气。今天有开心的小事，也欢迎慢慢讲。',
    '如果今天有点不顺，就先在这里停一下。你不必马上把所有事情做好。',
    '忙碌也好，发呆也好，希望这一小会儿，你能舒服地做自己。',
    '画里的温柔分你一点。愿你不用赶得太急，也能慢慢走到想去的地方。',
    '愿你今天吃得香，心里少一点紧绷，身边多一点让你安心的小事。',
    '把眉头松开一点吧。还没解决的事情，可以等你休息好了再想。',
    '送你一点小小的陪伴。不用特意回复，愿你看见的时候心里暖一点。',
    '今天也给自己留个小空隙吧。吹吹风，看看喜欢的东西，慢一点没关系。',
    '希望这张画能让你嘴角轻轻扬一下。剩下的时间，愿你过得自在。',
    '有些日子只是平平常常地过去，也很好。你可以不着急找到答案。',
    '把今天的疲惫先放在旁边一会儿。这一刻，希望你能安安稳稳地歇一下。',
    '给你递一点暖意。愿你今天遇见的人，说话轻一点，笑意多一点。',
    '不管今天完成了多少，都别忘了照顾吃饭和休息的自己。',
    '愿你手边有喜欢的东西，心里有可以慢慢期待的小事。',
    '这张画送给路过的你。愿今天的风是轻的，你的心情也是。',
    '不需要一直撑着精神。想安静待一会儿，就安心待一会儿吧。',
    '给你一小块不用赶路的时间。呼吸慢下来，肩膀也放松一点。',
    '愿你今天的努力有人看见，偶尔的疲惫也能被体谅。',
    '如果觉得心里有点挤，就先不装那么多事。给自己腾个舒服的位置。',
    '把喜欢的画带来给你看。希望你的今天，也藏着一点意外的小欢喜。',
    '今天不必和谁比进度。按你舒服的步子来，先照顾好眼前的自己。',
    '愿你想说的话有人认真听，想安静的时候也不用勉强自己开口。',
    '给你留个柔软的小角落。忙完回来看看画，什么都不说也可以。',
    '希望你今天少一点自责，多一点对自己的耐心。已经很累时，就先休息。',
    '愿那些细碎的好事慢慢来到你身边：好吃的饭、好看的天，还有轻松的心情。',
    '这会儿，送你一份不催促的问候。事情慢慢处理，自己也要慢慢照顾。',
    '如果刚好有点疲惫，就让这张画陪你停一停。你可以先喘口气。',
    '愿你今天能找到一点自己的节奏，不慌不忙，也不委屈自己。',
    '把一点喜欢分享给你。愿接下来的时间，有让你安心的小确幸。',
    '不管外面多吵，希望你心里能有一小块安静的地方，好好歇一歇。',
    '愿你今天有热乎的饭，也有不需要解释就能放松的片刻。',
    '送来一张画，也送来一点惦记。照顾好自己，其他事情慢慢来。',
    '如果今天还没发生开心的事，希望这一小张画能算一件。',
    '给认真生活的你递一点温柔。愿今天的剩余时光，对你宽厚一些。',
    '愿你不用勉强笑着，也有人愿意陪你安静坐一会儿。',
    '今天就先把自己照顾舒服吧。能吃好、能睡好，也是很值得的事情。',
    '这一小份暖意送给你。不催你振作，只愿你此刻能轻松一点。',
]


def now(): return datetime.now(CHINA)


def _read():
    state=json.loads(STATE.read_text(encoding='utf-8')) if STATE.exists() else {'enabled':False,'group_id':'','favorites_only':False,'images':{},'used_texts':[],'used_images':[],'last':{}}
    target=qq_target.group_id()
    if target:state['group_id']=target
    return state


def _write(state):
    ROOT.mkdir(parents=True,exist_ok=True)
    temporary=STATE.with_suffix('.tmp')
    temporary.write_text(json.dumps(state,ensure_ascii=False),encoding='utf-8');temporary.replace(STATE)


def image_path(name):
    if not re.fullmatch(r'[a-f0-9]{32}\.(?:png|jpg|gif|webp)',name):raise ValueError('无效的图片')
    return ROOT/name


def _images(state):
    return [{'name':name,**meta,'url':'/api/greetings/images/'+name} for name,meta in state['images'].items() if image_path(name).is_file()]


def status():
    with LOCK:
        state=_read()
        return {**{key:state.get(key) for key in ('enabled','group_id','favorites_only','last')},'images':_images(state),'text_count':len(TEXTS),'schedule':'每天中午 12:00（北京时间）','sending':SENDING.locked()}


def save_settings(enabled,group_id,favorites_only):
    qq_target.require_group(group_id)
    with LOCK:
        state=_read()
        if group_id and not re.fullmatch(r'\d{5,20}',group_id):raise ValueError('请选择有效的群聊')
        if enabled:
            if not group_id:raise ValueError('先选择接收问候的群')
            if not any(i.get('enabled',True) and (not favorites_only or i.get('favorite')) for i in _images(state)):
                raise ValueError('先上传并启用至少一张图片；只用收藏时需先收藏图片')
        state.update(enabled=enabled,group_id=group_id,favorites_only=favorites_only)
        _write(state)
    return status()


def upload(raw,filename):
    if not raw or len(raw)>20*1024*1024:raise ValueError('单张图片请小于20MB')
    try:
        with Image.open(io.BytesIO(raw)) as im:
            fmt=im.format
            if im.width*im.height>40_000_000:raise ValueError('图片尺寸过大')
            im.verify()
        ext={'PNG':'png','JPEG':'jpg','WEBP':'webp','GIF':'gif'}.get(fmt)
        if not ext:raise ValueError('请选择PNG、JPG、WebP或GIF')
        if len(raw)>6*1024*1024:
            with Image.open(io.BytesIO(raw)) as im:
                image=ImageOps.exif_transpose(im).convert('RGBA');image.thumbnail((2048,2048))
                out=io.BytesIO();image.save(out,format='WEBP',quality=94);raw=out.getvalue();ext='webp'
    except (OSError,Image.DecompressionBombError) as exc:raise ValueError('这张图片无法读取，请换一张') from exc
    name=hashlib.sha256(raw).hexdigest()[:32]+'.'+ext
    with LOCK:
        state=_read();new=name not in state['images']
        ROOT.mkdir(parents=True,exist_ok=True);image_path(name).write_bytes(raw)
        state['images'].setdefault(name,{'title':Path(filename).name[:100],'favorite':False,'enabled':True})
        _write(state)
    return new


def update_image(name,favorite=None,enabled=None,delete=False):
    with LOCK:
        state=_read();image_path(name)
        if name not in state['images']:raise ValueError('这张图片已移除')
        if delete:state['images'].pop(name)
        else:
            if favorite is not None:state['images'][name]['favorite']=favorite
            if enabled is not None:state['images'][name]['enabled']=enabled
        eligible=[i for i in _images(state) if i.get('enabled',True) and (not state.get('favorites_only') or i.get('favorite'))]
        if not eligible:state['enabled']=False
        _write(state)
    return status()


def _pick(state,image_name='',exclude_text='',moment=None):
    images=[i for i in _images(state) if i.get('enabled',True) and (not state.get('favorites_only') or i.get('favorite'))]
    if image_name:
        images=[i for i in _images(state) if i['name']==image_name]
    if not images:raise ValueError('先上传图片，或启用一张喜欢的画')
    used_images=state.get('used_images',[])
    fresh=[i for i in images if i['name'] not in used_images]
    if not fresh:fresh=[i for i in images if not used_images or i['name']!=used_images[-1]] or images
    image=random.choice(fresh)
    used=state.get('used_texts',[])
    choices=[(i,t) for i,t in enumerate(TEXTS) if i not in used and t!=exclude_text] or [(i,t) for i,t in enumerate(TEXTS) if t!=exclude_text and (not used or i!=used[-1])]
    index,body=random.choice(choices)
    hour=(moment or now()).hour
    text=('中午好，记得好好吃饭。\n' if 11<=hour<14 else '')+body
    return {'text':text,'text_id':index,'body':body,'image':image}


def preview(image_name='',exclude_text=''):
    with LOCK:return _pick(_read(),image_name,exclude_text)


def send(image_name='',text_id=None,group_id=None,scheduled=False,moment=None):
    if not SENDING.acquire(blocking=False):raise ValueError('正在发送，请等这一次完成')
    try:
        with LOCK:
            state=_read();moment=moment or now();day=moment.date().isoformat()
            if scheduled and (not state.get('enabled') or state.get('attempt_day')==day):return {'skipped':True}
            group=state.get('group_id','')
            if not group:raise ValueError('先选择接收问候的群')
            if group_id is not None and group_id!=group:raise ValueError('接收群已变更，请刷新确认后再发')
            pick=_pick(state,image_name,moment=moment)
            if text_id is not None:
                if text_id not in range(len(TEXTS)):raise ValueError('这句问候已失效，请换一句')
                if text_id in state.get('used_texts',[]) and len(set(state.get('used_texts',[])))<len(TEXTS):raise ValueError('这句话已经发过了，请换一句再发')
                pick.update(text_id=text_id,body=TEXTS[text_id],text=('中午好，记得好好吃饭。\n' if 11<=moment.hour<14 else '')+TEXTS[text_id])
            # Persist before network IO: a timeout/restart must not send twice.
            if scheduled or 11<=moment.hour<14:state['attempt_day']=day
            used=state.get('used_texts',[])
            if len(set(used))>=len(TEXTS):used=[]
            state['used_texts']=list(dict.fromkeys(used+[pick['text_id']]))
            eligible=[i['name'] for i in _images(state) if i.get('enabled',True) and (not state.get('favorites_only') or i.get('favorite'))]
            used_images=state.get('used_images',[])
            if set(eligible).issubset(used_images):used_images=[]
            state['used_images']=list(dict.fromkeys(used_images+[pick['image']['name']]))
            state['last']={'at':moment.isoformat(),'status':'sending','text':pick['text'],'group_id':group}
            _write(state)
        try:
            qq_target.require_group(group)
            # A single message keeps the uploaded artwork directly below the words.
            segments=[{'type':'text','data':{'text':pick['text']+'\n'}},{'type':'image','data':{'file':'base64://'+base64.b64encode(image_path(pick['image']['name']).read_bytes()).decode()}}]
            result=napcat.onebot('send_group_msg',{'group_id':int(group),'message':segments},timeout=90)
        except Exception:
            with LOCK:
                state=_read();state['last']['status']='uncertain';state['last']['error']='发送未确认，请先查看群聊；不会自动重复发送。';_write(state)
            raise ValueError('发送未确认，请先查看群聊，避免重复发送')
        with LOCK:
            state=_read();state['last']['status']='sent';state['last']['message_id']=(result.get('data') or {}).get('message_id');_write(state)
        return {'ok':True,'text':pick['text'],'image':pick['image']}
    finally:SENDING.release()


def tick(moment=None):
    moment=moment or now()
    if moment.hour!=12 or moment.minute>=5:return
    with LOCK:
        state=_read()
        if not state.get('enabled') or state.get('attempt_day')==moment.date().isoformat():return
    send(scheduled=True,moment=moment)


def _loop():
    while not STOP.wait(15):
        try:tick()
        except Exception:pass  # Error is persisted for the page; never spam retries.


def start():
    global _thread
    if _thread and _thread.is_alive():return
    STOP.clear();_thread=threading.Thread(target=_loop,name='warm-greetings',daemon=True);_thread.start()


def stop():STOP.set()
