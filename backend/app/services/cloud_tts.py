"""云端声音克隆 TTS：上传一段参考音频克隆音色，再用该音色把文本合成语音。

本地 edge-tts 只能用固定音色；要"换成某段音频里的声音"必须用声音克隆。
本模块用标准库实现两家国内服务的对接（无需额外 pip 依赖）：
  - siliconflow（硅基流动，默认，OpenAI 兼容，国内直连，便宜）
  - aliyun（阿里云百炼 CosyVoice）

配置（写在 backend/.env 或项目根 .env，重启服务生效）：
  ZHIYAN_TTS_PROVIDER=siliconflow        # siliconflow / aliyun
  ZHIYAN_TTS_API_KEY=sk-xxx              # 对应平台的 API Key
  # 硅基流动：上传参考音频后得到的音色 uri（如 speech:xxx），或用 /voice-enroll 接口生成
  ZHIYAN_TTS_VOICE_URI=
  # 阿里云百炼：
  ZHIYAN_TTS_VOICE_ID=
  ZHIYAN_TTS_WORKSPACE_ID=

音色克隆是"一次性"操作：上传参考音频 → 平台返回一个音色标识 → 存到配置里，
之后每次合成直接用这个标识，不必重复上传。可用 enroll() 完成上传并拿到标识。

合成失败一律返回 None，由调用方降级为 edge-tts 或纯文字，绝不影响主流程。
"""
from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.request

from ..config import DATA_DIR

_ENROLL_CACHE = DATA_DIR / 'voice_enroll.json'

SILICONFLOW_BASE = os.environ.get('ZHIYAN_TTS_SF_BASE', 'https://api.siliconflow.cn/v1')
SILICONFLOW_MODEL = os.environ.get('ZHIYAN_TTS_SF_MODEL', 'FunAudioLLM/CosyVoice2-0.5B')

# 项目定版音色：Lily（Zoe 定版标识 avocado_v2:Lily）。
# 云端通道里 Lily = 用 Lily 参考音频克隆出的音色：enroll 时 customName 默认
# 'lily'（见 enroll_siliconflow），合成时用克隆得到的 voice uri 调用上面的
# 模型。tts.py 的默认音色标识与这里保持一致同为 avocado_v2:Lily。
LILY_VOICE_ID = 'avocado_v2:Lily'
LILY_CUSTOM_NAME = 'lily'


def provider() -> str:
    return os.environ.get('ZHIYAN_TTS_PROVIDER', '').strip().lower() or ''


def api_key() -> str:
    return os.environ.get('ZHIYAN_TTS_API_KEY', '').strip()


def configured() -> bool:
    """是否配置了云端音色（有 key 且有音色标识）。"""
    if not api_key():
        return False
    p = provider()
    if p == 'siliconflow':
        return bool(os.environ.get('ZHIYAN_TTS_VOICE_URI', '').strip() or _cached_uri())
    if p == 'aliyun':
        return bool(os.environ.get('ZHIYAN_TTS_VOICE_ID', '').strip())
    return False


def _cached_uri() -> str:
    try:
        if _ENROLL_CACHE.exists():
            return json.loads(_ENROLL_CACHE.read_text(encoding='utf-8')).get('uri', '')
    except Exception:
        pass
    return ''


def _cache_uri(uri: str):
    try:
        _ENROLL_CACHE.write_text(json.dumps({'uri': uri}, ensure_ascii=False), encoding='utf-8')
    except Exception:
        pass


def voice_uri() -> str:
    return os.environ.get('ZHIYAN_TTS_VOICE_URI', '').strip() or _cached_uri()


def _post_json(url: str, payload: dict, headers: dict, timeout: int = 60) -> dict:
    data = json.dumps(payload).encode('utf-8')
    req = urllib.request.Request(url, data=data, headers={
        'Content-Type': 'application/json', **headers,
    }, method='POST')
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode('utf-8'))


def enroll_siliconflow(audio_path: str, ref_text: str = '', custom_name: str = LILY_CUSTOM_NAME) -> dict:
    """上传参考音频，克隆音色，返回音色 uri 并缓存。multipart/form-data 手写。"""
    key = api_key()
    if not key:
        return {'ok': False, 'error': '未配置 ZHIYAN_TTS_API_KEY'}
    boundary = '----zhiyanBoundary7b3f'
    fields = [
        ('model', SILICONFLOW_MODEL),
        ('customName', custom_name),
        ('text', ref_text or '你好，我是小鸭，今天的阳光很好，我们一起去看星星吧，慢慢走，不着急，我陪着你。'),
    ]
    body = bytearray()
    for k, v in fields:
        body += f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode('utf-8')
    fname = os.path.basename(audio_path)
    body += (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{fname}"\r\n'
             f'Content-Type: audio/mpeg\r\n\r\n').encode('utf-8')
    with open(audio_path, 'rb') as f:
        body += f.read()
    body += f'\r\n--{boundary}--\r\n'.encode('utf-8')
    req = urllib.request.Request(
        f'{SILICONFLOW_BASE}/uploads/audio/voice', data=bytes(body),
        headers={'Authorization': f'Bearer {key}',
                 'Content-Type': f'multipart/form-data; boundary={boundary}'},
        method='POST',
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        result = json.loads(resp.read().decode('utf-8'))
    uri = result.get('uri') or ''
    if uri:
        _cache_uri(uri)
        return {'ok': True, 'uri': uri, 'raw': result}
    return {'ok': False, 'error': '响应里没有 uri', 'raw': result}


def enroll_aliyun(audio_path: str, ref_text: str = '') -> dict:
    """阿里云百炼 CosyVoice 建音色：用 dashscope SDK 或 HTTP。这里走 HTTP Data URI。"""
    key = api_key()
    ws = os.environ.get('ZHIYAN_TTS_WORKSPACE_ID', '').strip()
    if not key or not ws:
        return {'ok': False, 'error': '需配置 ZHIYAN_TTS_API_KEY 和 ZHIYAN_TTS_WORKSPACE_ID'}
    with open(audio_path, 'rb') as f:
        b64 = base64.b64encode(f.read()).decode('ascii')
    ext = os.path.splitext(audio_path)[1].lower().lstrip('.') or 'mp3'
    data_uri = f'data:audio/{ext};base64,{b64}'
    payload = {
        'model': 'voice-enrollment',
        'action': 'create_voice',
        'target_model': 'cosyvoice-v3.5-flash',
        'prefix': 'zhiyan_lily',
        'url': data_uri,
        'max_prompt_audio_length': 10,
    }
    url = 'https://dashscope.aliyuncs.com/api/v1/services/audio/tts/customization'
    result = _post_json(url, payload, {'Authorization': f'Bearer {key}',
                                       'X-DashScope-WorkSpace': ws}, timeout=120)
    voice_id = (result.get('output') or {}).get('voice_id') or ''
    if voice_id:
        return {'ok': True, 'voice_id': voice_id, 'raw': result}
    return {'ok': False, 'error': '响应里没有 voice_id', 'raw': result}


def enroll(audio_path: str, ref_text: str = '') -> dict:
    """统一入口：按当前 provider 上传参考音频，克隆音色。"""
    p = provider()
    if p == 'siliconflow':
        return enroll_siliconflow(audio_path, ref_text)
    if p == 'aliyun':
        return enroll_aliyun(audio_path, ref_text)
    return {'ok': False, 'error': '未配置 ZHIYAN_TTS_PROVIDER（siliconflow / aliyun）'}


def synthesize(text: str) -> bytes | None:
    """用克隆音色把文本合成 mp3 字节；失败返回 None。"""
    if not configured():
        return None
    key = api_key()
    try:
        p = provider()
        if p == 'siliconflow':
            uri = voice_uri()
            model = f'{SILICONFLOW_MODEL}:{uri}'
            payload = {'model': model, 'input': text, 'response_format': 'mp3'}
            req = urllib.request.Request(
                f'{SILICONFLOW_BASE}/audio/speech',
                data=json.dumps(payload).encode('utf-8'),
                headers={'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'},
                method='POST',
            )
            with urllib.request.urlopen(req, timeout=90) as resp:
                return resp.read()
        if p == 'aliyun':
            import dashscope  # 阿里云 SDK
            dashscope.api_key = key
            from dashscope.audio.tts import SpeechSynthesizer
            voice_id = os.environ.get('ZHIYAN_TTS_VOICE_ID', '').strip()
            result = SpeechSynthesizer.call(
                model='cosyvoice-v3.5-flash', text=text, voice=voice_id, format='mp3')
            audio = getattr(result, 'audio_data', None)
            return bytes(audio) if audio else None
    except Exception:
        return None
    return None


def available() -> bool:
    return configured()
