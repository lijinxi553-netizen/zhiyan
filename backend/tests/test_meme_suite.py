"""共享表情池功能验证（独立进程 / 临时数据库 / 模拟QQ传输，绝不发真实群消息）。

运行：.venv\\Scripts\\python.exe backend/tests/test_meme_suite.py
- 临时 DATA_DIR + 临时 sqlite + 临时素材目录副本，不动真实仓库与运行中的实例
- 所有 QQ 发送均通过 mock 传输验证顺序、1 秒间隔、故障隔离
"""
from __future__ import annotations

import io
import json
import os
import random
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
_TMP = Path(tempfile.mkdtemp(prefix='zhiyan_meme_test_'))
_REAL_SHARED = BACKEND / 'app' / 'shared_memes'
_MEME_DIR = _TMP / 'shared_memes'
shutil.copytree(_REAL_SHARED, _MEME_DIR)
os.environ['ZHIYAN_DATA_DIR'] = str(_TMP / 'data')
os.environ['ZHIYAN_DATABASE_URL'] = 'sqlite:///' + (_TMP / 'test.db').as_posix()
os.environ['ZHIYAN_MEME_DIR'] = str(_MEME_DIR)
os.environ['ZHIYAN_WEB_ONLY'] = '1'
sys.path.insert(0, str(BACKEND))

from app.database import init_db  # noqa: E402
from app.services import meme_pool  # noqa: E402

init_db()


class TestHealth(unittest.TestCase):
    def test_catalog_loaded_37(self):
        catalog = meme_pool.load_catalog()
        self.assertEqual(len(catalog), 37)
        for name in catalog:
            self.assertTrue((_MEME_DIR / name).is_file(), f'{name} 文件缺失')

    def test_health_check_clean(self):
        report = meme_pool.health_check()
        self.assertTrue(report['ok'], report)
        self.assertEqual(report['missing'], [])
        self.assertEqual(report['corrupt'], [])
        self.assertEqual(report['duplicates'], [])

    def test_health_check_reports_without_delete(self):
        victim = _MEME_DIR / 'whale-02.webp'
        original = victim.read_bytes()
        victim.write_bytes(b'not an image')
        stray = _MEME_DIR / 'whale-99.jpg'
        stray.write_bytes((_MEME_DIR / 'whale-01.webp').read_bytes())
        try:
            report = meme_pool.health_check()
            self.assertIn('whale-02.webp', report['corrupt'])
            self.assertIn('whale-99.jpg', report['uncatalogued'])
            self.assertTrue(report['duplicates'], '应报告重复')
            self.assertTrue(victim.is_file(), '损坏文件不应被删除')
            self.assertTrue(stray.is_file(), '重复文件只提示不删除')
        finally:
            victim.write_bytes(original)
            stray.unlink(missing_ok=True)
            meme_pool.health_check()

    def test_startup_check_report_file(self):
        report = meme_pool.startup_check()
        self.assertEqual(report['total'], 37)
        self.assertTrue((Path(os.environ['ZHIYAN_DATA_DIR']) / 'shared_memes_report.json').is_file())


class TestSettings(unittest.TestCase):
    def tearDown(self):
        meme_pool.save({'enabled': True, 'probability': 1.0})

    def test_defaults(self):
        cfg = meme_pool.settings()
        self.assertTrue(cfg['enabled'])
        self.assertEqual(cfg['probability'], 1.0)  # 概率默认 100%

    def test_persist(self):
        meme_pool.save({'enabled': False, 'probability': 0.3})
        cfg = meme_pool.settings()
        self.assertFalse(cfg['enabled'])
        self.assertEqual(cfg['probability'], 0.3)
        # 新会话（重新读 DB）仍然保持
        from app.database import SessionLocal
        with SessionLocal() as db:
            from app.models import Setting
            row = db.get(Setting, 'shared_meme_settings')
        self.assertIsNotNone(row)
        self.assertIn('0.3', row.value)

    def test_clamp(self):
        meme_pool.save({'probability': 5.0})
        self.assertEqual(meme_pool.settings()['probability'], 1.0)
        meme_pool.save({'probability': -1})
        self.assertEqual(meme_pool.settings()['probability'], 0.0)


class TestMatch(unittest.TestCase):
    def test_hungry_picks_whale22(self):
        chosen = meme_pool.choose('好饿啊，还没吃饭', '快去吃饭吧', None)
        self.assertIsNotNone(chosen)
        self.assertEqual(chosen['name'], 'whale-22.jpg')

    def test_sad_picks_whale35(self):
        chosen = meme_pool.choose('呜呜，好委屈，要哭哭了', '别难过，抱抱', '难过')
        self.assertIsNotNone(chosen)
        self.assertEqual(chosen['name'], 'whale-35.jpg')

    def test_sleep_mood_tone_only(self):
        chosen = meme_pool.choose('我去睡了', '晚安好梦', '晚安')
        self.assertIsNotNone(chosen)
        self.assertIn(chosen['name'], {'whale-25.png', 'whale-36.webp'})

    def test_mood_only_still_sends(self):
        chosen = meme_pool.choose('今天天气不错', '是啊，挺舒服的', '开心')
        self.assertIsNotNone(chosen)
        self.assertIn(chosen['category'], {'开心', '赞美', '赞同', '搞笑'})

    def test_all_37_selectable(self):
        """37 张在各自合适场景均可被选中。"""
        catalog = meme_pool._catalog()
        reachable = []
        for name, meta in catalog.items():
            token = next((t for t in (meta.get('tags') or []) if len(t) >= 2), None) \
                or (meta.get('tags') or [''])[0] \
                or (meme_pool._split_scenario(meta.get('scenario') or '') or [''])[0]
            cands = meme_pool.match(token, '', None, top=50)
            if name in [c['name'] for c in cands]:
                reachable.append(name)
        missing = set(catalog) - set(reachable)
        self.assertFalse(missing, f'不可选中的图：{missing}')


class TestChooseGating(unittest.TestCase):
    def tearDown(self):
        meme_pool.save({'enabled': True, 'probability': 1.0})

    def test_no_image_marker(self):
        self.assertIsNone(meme_pool.choose('说点正经的', '好的', '不配图'))

    def test_user_refuses_image(self):
        self.assertIsNone(meme_pool.choose('别发图，纯文字说', '好的', '开心'))

    def test_switch_off(self):
        meme_pool.save({'enabled': False})
        self.assertIsNone(meme_pool.choose('好开心', '哈哈好耶', '开心'))

    def test_probability_zero(self):
        meme_pool.save({'probability': 0.0})
        self.assertIsNone(meme_pool.choose('好开心', '哈哈好耶', '开心'))

    def test_no_match_text_only(self):
        self.assertIsNone(meme_pool.choose('zzz_完全无关联_zzz', 'zzz_另一个无关词_zzz', None))

    def test_recent_prefers_unused(self):
        seen = set()
        for _ in range(12):
            chosen = meme_pool.choose('今天天气不错', '是啊，挺舒服的', '开心')
            self.assertIsNotNone(chosen)
            seen.add(chosen['name'])
        self.assertGreaterEqual(len(seen), 2, '同分时应优先近期没用过的，出现多样性')


class TestUpload(unittest.TestCase):
    def test_restore_same_content(self):
        raw = (_MEME_DIR / 'whale-01.webp').read_bytes()
        result = meme_pool.upload(raw, 'copy.webp')
        self.assertEqual(result['status'], 'restored')
        self.assertEqual(result['name'], 'whale-01.webp')

    def test_foreign_image_rejected(self):
        from PIL import Image
        buf = io.BytesIO()
        Image.new('RGB', (64, 64), (200, 60, 60)).save(buf, 'PNG')
        with self.assertRaises(ValueError):
            meme_pool.upload(buf.getvalue(), 'foreign.png')

    def test_corrupt_upload_rejected(self):
        with self.assertRaises(ValueError):
            meme_pool.upload(b'not-an-image', 'x.png')


class TestAutoReplyFlow(unittest.TestCase):
    """自动回复实际路径：companion.reply → meme_pool 选图 → 模拟QQ传输。"""

    def _mock_llm(self, content):
        import app.services.companion as companion
        companion.llm.get_llm_config = lambda db: type('Cfg', (), {'usable': True})()
        companion.llm.chat = lambda cfg, system, payload, **kw: {'content': content, 'usage': {}}
        return companion

    def test_reply_picks_shared_pool(self):
        companion = self._mock_llm('哈哈好耶，太棒了！[表情:开心]\n[配图:a happy whale cheering]')
        result = companion.reply('成功了！', [])
        self.assertTrue(result['text'])
        self.assertIsNotNone(result.get('sticker'), '默认开关开+概率100%，有合适图必发')
        self.assertIn(result['sticker']['name'], meme_pool._catalog())
        self.assertTrue(result['sticker']['url'].startswith('/api/memes/image/'))
        self.assertEqual(result['sticker_delay_ms'], 1000)

    def test_reply_survives_pool_failure(self):
        companion = self._mock_llm('哈哈好耶！[表情:开心]')
        original = meme_pool.settings
        meme_pool.settings = lambda: (_ for _ in ()).throw(RuntimeError('模拟素材故障'))
        try:
            result = companion.reply('成功了！', [])
            self.assertTrue(result['text'])
            self.assertIsNone(result.get('sticker'), '选图失败不影响文字')
        finally:
            meme_pool.settings = original

    def test_send_reply_order_and_1s(self):
        import app.services.napcat as napcat
        calls = []
        napcat.send_text = lambda g, t: calls.append(('text', time.monotonic())) or {'ok': True}
        napcat.send_image = lambda g, p: calls.append(('image', time.monotonic())) or {'ok': True}
        try:
            image = _MEME_DIR / 'whale-19.jpg'
            out = napcat.send_reply('123', '哈哈好耶', image, delay_ms=1000)
            self.assertTrue(out['text_sent'])
            self.assertTrue(out['image_sent'])
            self.assertEqual([k for k, _ in calls], ['text', 'image'], '先文字后图片')
            delta = calls[1][1] - calls[0][1]
            self.assertGreaterEqual(delta, 0.9, f'间隔应约 1 秒，实际 {delta:.2f}s')
        finally:
            del napcat.send_text, napcat.send_image

    def test_send_reply_fault_isolation(self):
        import app.services.napcat as napcat
        image = _MEME_DIR / 'whale-19.jpg'
        # 图片失败不影响文字
        napcat.send_text = lambda g, t: {'ok': True}
        napcat.send_image = lambda g, p: (_ for _ in ()).throw(ConnectionError('模拟QQ图片失败'))
        try:
            out = napcat.send_reply('123', '哈哈好耶', image, delay_ms=1000)
            self.assertTrue(out['text_sent'])
            self.assertFalse(out['image_sent'])
            self.assertIn('image_error', out)
        finally:
            del napcat.send_text, napcat.send_image
        # 文字失败则不尝试图片
        napcat.send_text = lambda g, t: (_ for _ in ()).throw(ConnectionError('模拟QQ文字失败'))
        called = []
        napcat.send_image = lambda g, p: called.append(1) or {'ok': True}
        try:
            out = napcat.send_reply('123', '哈哈好耶', image, delay_ms=1000)
            self.assertFalse(out['text_sent'])
            self.assertFalse(called, '文字失败时不应再尝试发图')
        finally:
            del napcat.send_text, napcat.send_image

    def test_loop_uses_1s_delay(self):
        source = (BACKEND / 'app' / 'services' / 'companion.py').read_text(encoding='utf-8')
        self.assertIn('delay_ms=1000', source, '自动回复路径应固定 1 秒后补图')


class TestApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # TestClient 源地址不是 127.0.0.1，绕过访问门（本测试只验证表情池端点）
        from app import auth
        auth.ok = lambda request: True
        from fastapi.testclient import TestClient
        from app.main import app
        cls.client = TestClient(app)
        cls.client.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    def test_settings_and_stats(self):
        r = self.client.get('/api/memes/settings')
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertTrue(data['enabled'])
        self.assertEqual(data['probability'], 1.0)
        self.assertEqual(data['stats']['total'], 37)

    def test_settings_update(self):
        r = self.client.post('/api/memes/settings', json={'probability': 0.8})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.client.get('/api/memes/settings').json()['probability'], 0.8)
        self.client.post('/api/memes/settings', json={'probability': 1.0})

    def test_items(self):
        r = self.client.get('/api/memes/items')
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(len(data['items']), 37)
        self.assertIn('技术', data['stats']['by_category'])

    def test_image_and_thumb(self):
        self.assertEqual(self.client.get('/api/memes/image/whale-01.webp').status_code, 200)
        self.assertEqual(self.client.get('/api/memes/image/../../etc/passwd').status_code, 404)
        self.assertEqual(self.client.get('/api/memes/thumb/whale-14.png').status_code, 200)

    def test_preview_no_send(self):
        r = self.client.post('/api/memes/preview', json={'message': '好饿啊，还没吃饭', 'mood': ''})
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(data['gating']['reason'], '已选中')
        self.assertEqual(data['chosen']['name'], 'whale-22.jpg')
        self.assertTrue(data['candidates'])
        # 用户要求不发图
        r2 = self.client.post('/api/memes/preview', json={'message': '别发图', 'mood': '开心'})
        self.assertIsNone(r2.json()['chosen'])

    def test_catalog_export_and_reload(self):
        r = self.client.get('/api/memes/catalog')
        self.assertEqual(r.status_code, 200)
        self.assertIn('whale-01.webp', r.json())
        r = self.client.post('/api/memes/reload')
        self.assertEqual(r.status_code, 200)

    def test_upload_restore_via_api(self):
        raw = (_MEME_DIR / 'whale-01.webp').read_bytes()
        r = self.client.post('/api/memes/upload', files={'file': ('x.webp', raw, 'image/webp')})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['status'], 'restored')


    def test_admin_page(self):
        r = self.client.get('/meme-admin')
        self.assertEqual(r.status_code, 200)
        self.assertIn('共享表情池', r.text)


if __name__ == '__main__':
    unittest.main(verbosity=2)
