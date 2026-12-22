"""语音合成：edge-tts 生成 mp3 → pcm → silk，供 QQ 群发送语音消息。

- 知言 / 蓝鲸鲸使用不同音色，听感上能区分角色。
- 合成失败一律返回 None，由调用方降级为纯文字回复，绝不影响发消息。
- 文本先做朗读清洗（去表情标记、emoji、Markdown 符号），避免念出奇怪内容。
- 依赖：edge-tts、imageio-ffmpeg（自带 ffmpeg）、silk-python（pysilk）。
"""
from __future__ import annotations

import asyncio
import io
import re
import subprocess
import time

from ..config import DATA_DIR
from . import cloud_tts

_CACHE_DIR = DATA_DIR / 'tts'
_CACHE_DIR.mkdir(parents=True, exist_ok=True)

# 角色默认音色：统一为 Zoe 定版的 Lily 音色（标识 avocado_v2:Lily）。
# 说明：avocado_v2:Lily 是本项目约定的 Lily 音色标识，不是 edge-tts 的原生
# 音色名，不能直接传给 edge-tts。实际合成优先级：
#   1) 云端克隆音色（cloud_tts，Lily 参考音频克隆，见 clone_voice.py）；
#   2) 云端未配置时降级 edge-tts，用 _EDGE_FALLBACK 里映射的合法音色，
#      保证语音功能不因标识格式不兼容而整体失效。
LILY_VOICE = 'avocado_v2:Lily'
VOICES = {
    'zhiyan': LILY_VOICE,
    'whale': LILY_VOICE,
}
_DEFAULT_VOICE = LILY_VOICE

# Lily 标识在 edge-tts 降级通道里对应的合法音色（甜美女声，最接近 Lily 听感）
_EDGE_FALLBACK = {
    LILY_VOICE: 'zh-CN-XiaoyiNeural',
}


def _edge_voice(voice: str | None) -> str:
    """把项目音色标识翻译成 edge-tts 能识别的音色名。"""
    if not voice:
        return _EDGE_FALLBACK[LILY_VOICE]
    return _EDGE_FALLBACK.get(voice, voice)


# 可选音色（供设置页展示）
VOICE_OPTIONS = {
    LILY_VOICE: 'Lily · 定版音色（云端克隆，默认）',
    'zh-CN-YunxiNeural': '云希 · 青年男声',
    'zh-CN-XiaoxiaoNeural': '晓晓 · 温柔女声',
    'zh-CN-XiaoyiNeural': '晓伊 · 甜美女声',
    'zh-CN-YunjianNeural': '云健 · 成熟男声',
    'zh-CN-YunyangNeural': '云扬 · 播报男声',
    'zh-CN-liaoning-XiaobeiNeural': '小北 · 东北女声',
}

_MAX_CHARS = 500  # 太长念太久，QQ 语音也有限制
_TTL = 3600.0     # 相同文本 1 小时内复用
_cache: dict[str, tuple[float, bytes]] = {}
_silk = None
_ffmpeg = None


def _clean(text: str) -> str:
    """把回复文本清洗成适合朗读的纯文本。"""
    text = re.sub(r'\[(?:表情|配图)[:：][^\]\n]*\]', '', text or '')
    text = re.sub(r'[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F]', '', text)  # emoji
    text = re.sub(r'[#*`>\-—|]', '', text)  # Markdown / 分隔符号
    text = re.sub(r'[ \t]+', ' ', text)
    text = re.sub(r'\n+', '，', text)  # 换行换成停顿
    text = re.sub(r'，{2,}', '，', text).strip(' ，。')
    return text[:_MAX_CHARS]


def _deps():
    global _silk, _ffmpeg
    if _silk is None:
        import pysilk
        _silk = pysilk
    if _ffmpeg is None:
        import imageio_ffmpeg
        _ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    return _silk, _ffmpeg


async def _edge_synth(text: str, voice: str) -> bytes:
    import edge_tts
    comm = edge_tts.Communicate(text, voice)
    buf = io.BytesIO()
    async for chunk in comm.stream():
        if chunk.get('type') == 'audio':
            buf.write(chunk['data'])
    return buf.getvalue()


def _mp3_to_silk(mp3: bytes) -> bytes:
    silk, ffmpeg = _deps()
    raw = subprocess.run(
        [ffmpeg, '-y', '-i', 'pipe:0', '-f', 's16le', '-acodec', 'pcm_s16le',
         '-ar', '24000', '-ac', '1', 'pipe:1'],
        input=mp3, capture_output=True, timeout=40,
    ).stdout
    if not raw:
        raise RuntimeError('音频解码失败')
    out = io.BytesIO()
    silk.encode(io.BytesIO(raw), out, 24000, 50000)
    return out.getvalue()


def preview_mp3(text: str, persona: str) -> bytes | None:
    clean = _clean(text)
    if not clean:
        return None
    if cloud_tts.configured():
        try:
            mp3 = cloud_tts.synthesize(clean)
            if mp3:
                return mp3
        except Exception:
            pass
    try:
        return asyncio.run(_edge_synth(clean, _edge_voice(VOICES.get(persona)))) or None
    except Exception:
        return None


def synthesize(text: str, persona: str = 'whale', voice: str | None = None) -> bytes | None:
    """文本 → silk 音频字节；任何失败返回 None，调用方降级为纯文字。

    优先用云端克隆音色（Lily），未配置或合成失败时降级到 edge-tts 固定音色。
    两个角色共用同一个克隆音色（都是 Lily）。
    """
    clean = _clean(text)
    if not clean:
        return None
    now = time.monotonic()

    # 1) 云端克隆音色优先
    if cloud_tts.configured():
        ckey = f'cloud|{clean}'
        hit = _cache.get(ckey)
        if hit and now - hit[0] < _TTL:
            return hit[1]
        try:
            mp3 = cloud_tts.synthesize(clean)
            if mp3:
                silk_bytes = _mp3_to_silk(mp3)
                if silk_bytes:
                    _cache[ckey] = (now, silk_bytes)
                    return silk_bytes
        except Exception:  # noqa: BLE001 - 降级到 edge-tts
            pass

    # 2) 降级：edge-tts 固定音色（Lily 标识先翻译成合法 edge 音色名）
    voice = _edge_voice(voice or VOICES.get(persona, _DEFAULT_VOICE))
    key = f'{voice}|{clean}'
    hit = _cache.get(key)
    if hit and now - hit[0] < _TTL:
        return hit[1]
    try:
        mp3 = asyncio.run(_edge_synth(clean, voice))
        if not mp3:
            return None
        silk_bytes = _mp3_to_silk(mp3)
        if silk_bytes:
            _cache[key] = (now, silk_bytes)
        return silk_bytes or None
    except Exception:  # noqa: BLE001 - 语音是增强项，失败静默降级
        return None


def available() -> bool:
    """依赖是否齐全，供设置页提示。云端音色已配置时即使无 edge-tts 也可用。"""
    if cloud_tts.configured():
        try:
            import imageio_ffmpeg  # noqa: F401
            import pysilk  # noqa: F401
            return True
        except Exception:
            return False
    try:
        import edge_tts  # noqa: F401
        import imageio_ffmpeg  # noqa: F401
        import pysilk  # noqa: F401
        return True
    except Exception:
        return False


def voice_source() -> str:
    """当前音色来源：cloud（Lily 克隆）/ edge（系统固定音色）。供设置页显示。"""
    return 'cloud' if cloud_tts.configured() else 'edge'
