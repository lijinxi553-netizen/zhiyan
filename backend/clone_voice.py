"""一键声音克隆脚本（填好 .env 里的 Key 后运行）。

用法：
  python clone_voice.py                 # 用 data/voice/lily_ref.mp3 克隆
  python clone_voice.py 某个音频.mp3      # 指定其它参考音频
  python clone_voice.py --test          # 克隆后合成一句测试语音

前置：在 backend/.env（或项目根 .env）里配置：
  ZHIYAN_TTS_PROVIDER=siliconflow
  ZHIYAN_TTS_API_KEY=sk-你的key
  # 可选：克隆成功后脚本会自动把 uri 写入 data/voice_enroll.json，无需手填
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.services import cloud_tts  # noqa: E402

REF_TEXT = '你好，我是小鸭，今天的阳光很好，我们一起去看星星吧，慢慢走，不着急，我陪着你。'


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    do_test = '--test' in sys.argv
    audio = args[0] if args else str(Path(__file__).parent / 'data' / 'voice' / 'lily_ref.mp3')

    print('音色来源(provider):', cloud_tts.provider() or '(未设置，默认将用 siliconflow)')
    print('API Key:', '已配置' if cloud_tts.api_key() else '❌ 未配置 ZHIYAN_TTS_API_KEY')
    if not cloud_tts.api_key():
        print('\n请先在 backend/.env 里配置 ZHIYAN_TTS_API_KEY 再运行。')
        return

    if not cloud_tts.provider():
        print('\n请在 .env 里设置 ZHIYAN_TTS_PROVIDER=siliconflow（或 aliyun）。')
        return

    if not Path(audio).exists():
        print(f'\n❌ 参考音频不存在: {audio}')
        return
    print(f'参考音频: {audio} ({Path(audio).stat().st_size} bytes)')
    print('正在上传并克隆音色，请稍候…\n')

    result = cloud_tts.enroll(audio, REF_TEXT)
    if not result.get('ok'):
        print('❌ 克隆失败:', result.get('error'))
        print('原始响应:', result.get('raw'))
        return

    print('✅ 克隆成功！')
    for k in ('uri', 'voice_id'):
        if result.get(k):
            print(f'   {k} = {result[k]}')
    print('\n音色标识已保存，服务重启后会自动加载（也可在 .env 里显式设置）。')

    if do_test:
        print('\n正在合成测试语音…')
        mp3 = cloud_tts.synthesize('你好呀，我是用 Lily 的声音在说话，听起来怎么样？')
        if mp3:
            out = Path(__file__).parent / 'data' / 'voice' / 'lily_test.mp3'
            out.write_bytes(mp3)
            print(f'✅ 测试语音已生成: {out} ({len(mp3)} bytes)')
            print('   可播放这个 mp3 确认音色是否像 Lily。')
        else:
            print('❌ 合成失败，请检查余额或音色配置。')


if __name__ == '__main__':
    main()
