"""Local image/text retrieval using the already downloaded MIT CLIP weights."""
import threading
import json
import re
from functools import lru_cache
from ..config import DATA_DIR

ROOT=DATA_DIR/'models'/'clip-stickers'
_lock=threading.RLock()
_encoder=None
_tokenizer=None
_index=None
_index_stamp=None
_ocr_lock=threading.Lock()
_ocr=None
_captions=None


def caption(image):
    """Read sticker text locally once, cache by file identity, never upload images."""
    global _ocr,_captions
    try:
        stat=image.stat();key=str(image.resolve())+'|'+str(stat.st_size)+'|'+str(stat.st_mtime_ns)
        file=ROOT/'caption-cache.json'
        with _ocr_lock:
            if _captions is None:
                try:_captions=json.loads(file.read_text(encoding='utf-8'))
                except (OSError,ValueError):_captions={}
            if key in _captions:return _captions[key]
            from rapidocr_onnxruntime import RapidOCR
            if _ocr is None:_ocr=RapidOCR(intra_op_num_threads=2,inter_op_num_threads=1)
            rows,_=_ocr(str(image))
            result=' '.join(row[1] for row in (rows or []) if row[2]>=.72)[:1000]
            _captions[key]=result
            try:
                temp=file.with_suffix('.tmp');temp.write_text(json.dumps(_captions,ensure_ascii=False),encoding='utf-8');temp.replace(file)
            except OSError:pass
            return result
    except Exception:return None


def caption_compatible(words,mood,user_text,reply_text):
    if words is None:return False
    words=re.sub(r'\s+','',words)
    context=user_text+' '+reply_text
    if len(words)>80:return False  # Posters, screenshots and long instructions are not conversational stickers.
    if re.search('性关系|约炮|去死|自杀|活该你',words):return False
    if mood in ('安慰','难过') and re.search('活该|笑死|哈哈哈|笨蛋|蠢货|滚开',words):return False
    if mood=='晚安' and re.search(r'早安|起床|(?:不许|不准|别|不要)睡(?!太晚)',words):return False
    if '主人' in words and '主人' not in context:return False
    topics=[('摸鱼|吃白饭|带薪','摸鱼|吃白饭|上班|工作|摆烂|偷懒'),
            ('早安|早上好','早安|早上|早呀|刚醒|起床'),
            ('晚安|睡觉|好梦','晚安|睡|困|休息|好梦|歇'),
            ('眼光','眼光|审美|好看|可爱|漂亮|选得|选的'),
            ('付款|付钱|转账|二维码|收款|投喂','费用|收费|付款|支付|买|钱'),
            ('token|模型|知识库|API|安卓|人工智能|(?<![a-z])AI(?![a-z])','token|模型|知识库|API|接口|额度|编程|代码|安卓|人工智能|机器人|AI')]
    if not all(not re.search(topic,words,re.I) or re.search(required,context,re.I) for topic,required in topics):return False
    if not words:return True
    # A visually similar meme may contain an unrelated joke or a person's name.
    # Require readable text to express the chosen emotion or repeat a real topic.
    expressions={
        '开心':'开心|高兴|好耶|耶|太棒|厉害|真棒|棒棒|恭喜|庆祝|赞|好厉害|好好好|哈哈|芜湖|好诶|成功',
        '加油':'加油|厉害|棒|赞|可以的|冲呀|冲鸭|努力|支持|相信|好耶|耶',
        '安慰':'抱|摸摸|贴贴|陪|安慰|没事|别怕|不哭|辛苦|休息|心疼|爱你',
        '难过':'哭|难过|委屈|呜呜|伤心|泪|悲伤',
        '晚安':'晚安|睡|梦|困|歇|呼噜|zzz',
        '害羞':'害羞|脸红|喜欢|爱|亲亲|贴贴|抱|摸|嘿嘿|诶嘿|可爱|心动',
        '招呼':'早|你好|嗨|哈喽|hello|来了|回来|欢迎|在吗',
        '疑惑':'疑惑|什么|怎么|咋|问号|不懂|思考|啊|嗯|咦|哈|[?？]',
        '傲娇':'哼|才不|不理|笨蛋|坏|气|略略|可恶',
        '日常':'好的|好哦|收到|嗯|了解|知道|看|听|乖|摸鱼|吃白饭'}
    if re.search(expressions.get(mood,r'(?!)'),words,re.I):return True
    shared=set(re.findall(r'[\u4e00-\u9fff]{2}',words)) & set(context[i:i+2] for i in range(len(context)-1))
    return len(words)<=40 and bool(shared-{'这个','那个','我的','你的','我是','你是','不是','一个','什么','就是','这样','怎么'})


@lru_cache(maxsize=256)
def encode(query):
    global _encoder,_tokenizer
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer
    with _lock:
        if _encoder is None:
            options=ort.SessionOptions();options.intra_op_num_threads=2;options.inter_op_num_threads=1
            _encoder=ort.InferenceSession(str(ROOT/'text_model_quantized.onnx'),sess_options=options,providers=['CPUExecutionProvider'])
            _tokenizer=Tokenizer.from_file(str(ROOT/'tokenizer.json'))
            _tokenizer.enable_truncation(max_length=77)
            _tokenizer.enable_padding(length=77,pad_id=49407,pad_token='<|endoftext|>')
        ids=np.array([_tokenizer.encode(query[:300]).ids],dtype=np.int64)
        vector=_encoder.run(None,{'input_ids':ids})[0][0]
    return vector/max(float(np.linalg.norm(vector)),1e-8)


def rank(names,query):
    global _index,_index_stamp
    try:
        import numpy as np
        file=ROOT/'search-vectors.npz';stamp=file.stat().st_mtime_ns
        with _lock:
            if _index is None or stamp!=_index_stamp:
                with np.load(file,allow_pickle=False) as archive:
                    _index=({str(name):i for i,name in enumerate(archive['names'])},archive['vectors'].copy())
                _index_stamp=stamp
            lookup,vectors=_index
            included=[(name,lookup[name]) for name in names if name in lookup]
        if not included:return {}
        values=vectors[[row for _,row in included]]@encode(query)
        return {name:float(score) for (name,_),score in zip(included,values)}
    except Exception:
        return {}  # A retrieval outage must not interrupt the text reply.


def default_query(mood,user_text):
    if '摸' in user_text:return 'a cute anime girl receiving a gentle head pat'
    if '抱' in user_text:return 'a cute anime girl giving a warm comforting hug'
    return {'开心':'a cute anime girl smiling with joy and celebrating',
            '安慰':'a cute anime girl offering gentle comforting affection',
            '疑惑':'a cute anime girl looking confused and thinking with a question mark',
            '晚安':'a cute anime girl sleeping peacefully and saying good night',
            '加油':'a cute anime girl cheering and giving a thumbs up',
            '傲娇':'a cute anime girl pouting playfully with puffed cheeks',
            '害羞':'a cute anime girl blushing shyly with affection',
            '招呼':'a cute anime girl waving hello',
            '难过':'a cute anime girl crying with sadness',
            '日常':'a cute anime girl listening quietly and attentively'}.get(mood,'a cute friendly anime girl')
