"""共享表情池：37 张用户选图 + catalog.json 驱动。

- 素材目录 backend/app/shared_memes（相对路径，可随 Git 同步）
- 只从这里选图参与自动回复，不混入旧 fans/memes 图库
- 启动自检：损坏 / 缺失 / 重复（重复只提示不删）
- 上传校验共享目录中登记的原图
- 网页管理、手动分类打标签，catalog.json 原子写回（可 Git 同步）
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import re
import shutil
import threading
import time
from collections import deque
from io import BytesIO
from pathlib import Path

from PIL import Image

from ..config import BASE_DIR, DATA_DIR
from ..database import SessionLocal
from ..models import Setting

# 素材根目录：默认仓库内，测试可用环境变量指向临时副本
SHARED_DIR = Path(os.environ.get('ZHIYAN_MEME_DIR') or (BASE_DIR / 'app' / 'shared_memes'))
CATALOG_FILE = SHARED_DIR / 'catalog.json'
THUMB_DIR = DATA_DIR / 'shared_memes_thumbs'
REPORT_FILE = DATA_DIR / 'shared_memes_report.json'

EXT = {'.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp'}
LIMIT = 6 * 1024 * 1024
SETTINGS_KEY = 'shared_meme_settings'
DEFAULTS = {'enabled': True, 'probability': 1.0}  # 总开关开、概率默认 100%

# 语气（LLM 表情标记）→ 可用 emotion/category
MOOD_MAP = {
    '开心': {'开心', '赞美', '赞同', '搞笑'},
    '安慰': {'安慰', '亲昵'},
    '难过': {'难过'},
    '疑惑': {'疑惑'},
    '晚安': {'休息'},
    '加油': {'赞美', '赞同', '开心'},
    '傲娇': {'生气', '调侃'},
    '害羞': {'害羞', '亲昵'},
    '招呼': {'问候', '开心'},
    '日常': {'日常', '技术', '调侃', '休息'},
    '吃饭': {'吃饭'},
}

_lock = threading.RLock()
_catalog_cache = {'stamp': None, 'value': None}
_digests = {}          # name -> sha256（启动/按需填充）
_recent = deque(maxlen=80)  # 近期用过的图，同分时优先用没用过的
_state = {'loaded': False, 'report': None, 'problems': []}


# ---------- 目录与缓存 ----------

def _catalog() -> dict:
    """读取 catalog.json，按 mtime 缓存。"""
    global _catalog_cache
    try:
        stat = CATALOG_FILE.stat()
        key = (stat.st_mtime_ns, stat.st_size)
        if _catalog_cache['stamp'] != key:
            value = json.loads(CATALOG_FILE.read_text(encoding='utf-8'))
            _catalog_cache.update(stamp=key, value=value)
        return _catalog_cache['value']
    except (OSError, ValueError):
        return {}


def load_catalog() -> dict:
    """启动/开机时加载共享素材（主程序启动即调用）。"""
    with _lock:
        catalog = _catalog()
        _state['loaded'] = True
        return catalog


def reload() -> dict:
    """重新读盘（Git 同步 / 导出导入后手动刷新）。"""
    with _lock:
        _catalog_cache['stamp'] = None
        catalog = _catalog()
        return health_check()


def _write_catalog(data: dict) -> None:
    """原子写回 catalog.json（保持 Git 可同步）。"""
    tmp = CATALOG_FILE.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(CATALOG_FILE)
    _catalog_cache['stamp'] = None


def _split_scenario(value: str) -> list[str]:
    return [t for t in re.split(r'[、，,;；/\s]+', value or '') if t]


def _tokens(meta: dict) -> set[tuple[str, int]]:
    """(词, 长度) 去重集合：tags、scenario 分词、description 整词。"""
    out: set[tuple[str, int]] = set()
    for tag in meta.get('tags') or []:
        tag = str(tag).strip()
        if tag:
            out.add((tag, len(tag)))
    for token in _split_scenario(meta.get('scenario') or ''):
        out.add((token, len(token)))
    desc = str(meta.get('description') or '').strip()
    if desc:
        out.add((desc, len(desc)))
    return out


# ---------- 设置（总开关 / 概率，存 DB，不动 catalog.json） ----------

def settings() -> dict:
    with SessionLocal() as db:
        row = db.get(Setting, SETTINGS_KEY)
        try:
            value = json.loads(row.value) if row else {}
        except ValueError:
            value = {}
    return {**DEFAULTS, **value}


def save(value: dict) -> dict:
    cfg = {**settings(), **value}
    cfg['enabled'] = bool(cfg['enabled'])
    cfg['probability'] = max(0.0, min(1.0, float(cfg['probability'])))
    with SessionLocal() as db:
        row = db.get(Setting, SETTINGS_KEY)
        text = json.dumps(cfg, ensure_ascii=False)
        if row:
            row.value = text
        else:
            db.add(Setting(key=SETTINGS_KEY, value=text))
        db.commit()
    return cfg


# ---------- 启动自检 ----------

def _file_ok(p: Path) -> bool:
    try:
        with Image.open(p) as im:
            im.verify()
        return True
    except Exception:
        return False


def _digest(p: Path) -> str:
    h = hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def health_check() -> dict:
    """检查损坏 / 缺失 / 重复；重复只提示不删除。"""
    with _lock:
        catalog = _catalog()
        problems: list[str] = []
        missing, corrupt = [], []
        on_disk = sorted(p for p in SHARED_DIR.iterdir()
                         if p.is_file() and p.suffix.lower() in EXT and p.name != 'catalog.json')
        disk_names = {p.name for p in on_disk}
        for name, meta in catalog.items():
            p = SHARED_DIR / name
            if not p.is_file():
                missing.append(name)
                continue
            if not _file_ok(p):
                corrupt.append(name)
        # 目录里有图但 catalog 没有 → 未收录
        uncatalogued = sorted(disk_names - set(catalog))
        # 重复：按 sha256 分组（首次计算后缓存）
        seen: dict[str, str] = {}
        duplicate_groups: list[list[str]] = []
        for name in sorted(disk_names):
            p = SHARED_DIR / name
            if name in _digests:
                digest = _digests[name]
            else:
                try:
                    digest = _digest(p)
                    _digests[name] = digest
                except OSError:
                    continue
            if digest in seen:
                duplicate_groups.append([seen[digest], name])
            else:
                seen[digest] = name
        report = {
            'checked_at': int(time.time()),
            'total': len(catalog),
            'files': len(disk_names),
            'missing': missing,
            'corrupt': corrupt,
            'uncatalogued': uncatalogued,
            'duplicates': duplicate_groups,  # 只提示，不删除
            'ok': not (missing or corrupt or uncatalogued),
        }
        _state['report'] = report
        _state['problems'] = []
        if missing:
            _state['problems'].append('缺失文件：' + '、'.join(missing))
        if corrupt:
            _state['problems'].append('损坏图片：' + '、'.join(corrupt))
        if uncatalogued:
            _state['problems'].append('未收录文件：' + '、'.join(uncatalogued))
        if duplicate_groups:
            _state['problems'].append('重复素材（仅提示未删除）：' + '、'.join(' + '.join(g) for g in duplicate_groups))
        try:
            REPORT_FILE.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        except OSError:
            pass
        return report


def startup_check() -> dict:
    """主程序启动调用：加载 + 自检 + 控制台报告。"""
    with _lock:
        load_catalog()
        report = health_check()
        problems = _state['problems']
        if problems:
            print('[shared_memes] 启动自检发现问题：')
            for p in problems:
                print('  - ' + p)
        else:
            print(f"[shared_memes] 启动自检通过：{report['total']} 张素材全部就绪")
        return report


def problems() -> list[str]:
    return list(_state['problems'])


def report() -> dict | None:
    return _state['report']


# ---------- 路径与文件服务 ----------

def _safe_name(name: str) -> str:
    name = str(name or '')
    if not name or '/' in name or '\\' in name or name.startswith('.'):
        raise ValueError('无效的图片名称')
    return name


def image_path(name: str) -> Path:
    """共享池内图片的绝对路径（做目录约束校验）。"""
    name = _safe_name(name)
    p = (SHARED_DIR / name).resolve()
    if p.parent != SHARED_DIR.resolve() or p.suffix.lower() not in EXT:
        raise ValueError('无效的图片名称')
    if not p.is_file():
        raise ValueError('图片不存在')
    return p


def thumb_path(name: str, width: int = 320) -> Path:
    """小尺寸预览图；GIF 直接原图，其余缓存到 THUMB_DIR。"""
    src = image_path(name)
    if src.suffix.lower() == '.gif' and src.stat().st_size <= 3 * 1024 * 1024:
        return src
    THUMB_DIR.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha1(f'{src.resolve()}|{src.stat().st_mtime_ns}|{width}'.encode()).hexdigest()[:16]
    target = THUMB_DIR / f'{key}.jpg'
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


# ---------- 列表与统计 ----------

def items() -> list[dict]:
    catalog = _catalog()
    out = []
    for name, meta in catalog.items():
        try:
            p = image_path(name)
        except ValueError:
            continue
        stat = p.stat()
        out.append({'name': name, 'size': stat.st_size, 'mtime': int(stat.st_mtime),
                    'url': '/api/memes/image/' + name, 'thumb': '/api/memes/thumb/' + name,
                    **{k: v for k, v in meta.items()}})
    return sorted(out, key=lambda i: i['name'])


def stats() -> dict:
    catalog = _catalog()
    by_category: dict[str, int] = {}
    for meta in catalog.values():
        cat = str(meta.get('category') or '未分类')
        by_category[cat] = by_category.get(cat, 0) + 1
    return {'total': len(catalog), 'by_category': dict(sorted(by_category.items(), key=lambda kv: (-kv[1], kv[0])))}


# ---------- 匹配与选择 ----------

def _rank(user_text: str, reply_text: str, mood: str | None) -> list[tuple[float, str]]:
    """按 上下文+用户消息+回复+语气 打分，返回 (分数, 文件名) 降序。

    多字关键词 3 分、单字关键词 2 分（去重后计），语气命中 +1。
    单字标签单独出现（如“啊”“哈”）不算合适匹配，避免误配。
    """
    context = f"{user_text or ''} {reply_text or ''}"
    allowed = MOOD_MAP.get(mood) if mood else None
    ranked = []
    for name, meta in _catalog().items():
        kw = 0
        for token, length in _tokens(meta):
            if token and token in context:
                kw += 3 if length >= 2 else 2
        tone = 1 if (allowed and (meta.get('emotion') in allowed or meta.get('category') in allowed)) else 0
        if not tone and kw < 3:
            continue
        score = kw + tone  # 关键词为主，语气为辅；有其一才算“合适”
        if score > 0:
            ranked.append((score, name))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    return ranked


def match(user_text: str = '', reply_text: str = '', mood: str | None = None, top: int = 8) -> list[dict]:
    """预览用：不掷概率、不消耗“近期已用”，返回前 top 名。"""
    ranked = _rank(user_text, reply_text, mood)
    out = []
    for score, name in ranked[:top]:
        meta = _catalog().get(name, {})
        out.append({'name': name, 'score': round(score, 2),
                    'category': meta.get('category'), 'emotion': meta.get('emotion'),
                    'description': meta.get('description'),
                    'url': '/api/memes/image/' + name, 'thumb': '/api/memes/thumb/' + name})
    return out


def choose(user_text: str = '', reply_text: str = '', mood: str | None = None) -> dict | None:
    """自动回复选图：开关开启 + 概率通过 + 确实有合适图才发；无匹配返回 None（只发文字）。

    同等分数优先近期没用过的；37 张在各自场景均可被选中。
    """
    cfg = settings()
    if not cfg['enabled']:
        return None
    if mood == '不配图':
        return None
    if re.search(r'别发(?:图|表情)|不要(?:图片|表情)|纯文字|不发图', user_text or ''):
        return None
    if random.random() >= cfg['probability']:
        return None
    ranked = _rank(user_text, reply_text, mood)
    if not ranked:
        return None
    best = ranked[0][0]
    band = [name for score, name in ranked if score == best]
    fresh = [name for name in band if name not in _recent]
    name = random.choice(fresh or band)
    _recent.append(name)
    try:
        p = image_path(name)
    except ValueError:
        return None
    meta = _catalog().get(name, {})
    return {'name': name, 'path': p, 'score': best,
            'category': meta.get('category'), 'emotion': meta.get('emotion'),
            'url': '/api/memes/image/' + name}


def preview(user_text: str = '', reply_text: str = '', mood: str | None = None) -> dict:
    """网页预览：给匹配理由与门控结果，绝不发群。"""
    cfg = settings()
    reason = '已选中'
    ranked = _rank(user_text, reply_text, mood)
    if not cfg['enabled']:
        reason = '总开关已关闭，只发文字'
    elif mood == '不配图':
        reason = '本轮语气标记为不配图'
    elif re.search(r'别发(?:图|表情)|不要(?:图片|表情)|纯文字|不发图', user_text or ''):
        reason = '用户要求不发图'
    elif not ranked:
        reason = '没有匹配的表情，只发文字'
    chosen = choose(user_text, reply_text, mood) if reason == '已选中' else None
    if reason == '已选中' and chosen is None:
        reason = '概率未命中（本次按概率跳过，只发文字）'
    return {
        'gating': {'enabled': cfg['enabled'], 'probability': cfg['probability'], 'reason': reason},
        'chosen': {'name': chosen['name'], 'score': round(chosen['score'], 2),
                   'category': chosen.get('category'), 'emotion': chosen.get('emotion'),
                   'url': chosen['url']} if chosen else None,
        'candidates': match(user_text, reply_text, mood, top=8),
    }


# ---------- 上传 / 待审核 / 批准 ----------

def upload(raw: bytes, original_name: str = '') -> dict:
    """上传校验：仅接受共享目录中登记的原图。"""
    if not raw or len(raw) > LIMIT:
        raise ValueError('单张图片请小于 6MB')
    try:
        with Image.open(BytesIO(raw)) as im:
            fmt = im.format
            size = im.size
            im.verify()
        if size[0] * size[1] > 25_000_000:
            raise ValueError('图片尺寸过大')
    except Exception as exc:
        raise ValueError('图片损坏或不是可识别的图片') from exc
    ext = {'PNG': '.png', 'JPEG': '.jpg', 'GIF': '.gif', 'WEBP': '.webp', 'BMP': '.bmp'}.get(fmt)
    if not ext:
        raise ValueError('请使用 PNG、JPG、GIF、WebP 或 BMP')
    digest = hashlib.sha256(raw).hexdigest()
    with _lock:
        for name, meta in _catalog().items():
            if meta.get('sha256') != digest:
                continue
            target = SHARED_DIR / _safe_name(name)
            if not target.is_file():
                target.write_bytes(raw)
            elif _digest(target) != digest:
                raise ValueError('同名文件内容不同，请重新拉取共享素材')
            return {'status': 'restored', 'name': name, 'message': '已确认这张共享表情可用'}
    raise ValueError('只接受本项目的原始共享表情')



def _clean_meta(raw: dict) -> dict:
    """批准/编辑时的元数据清洗，保证 catalog 结构稳定。"""
    tags = raw.get('tags') or []
    if isinstance(tags, str):
        tags = [t.strip() for t in re.split(r'[,，、\s]+', tags) if t.strip()]
    tags = [str(t).strip()[:20] for t in tags if str(t).strip()][:20]
    scenario = str(raw.get('scenario') or '').strip()
    if not scenario and tags:
        scenario = '、'.join(tags)
    return {
        'category': str(raw.get('category') or '未分类').strip()[:20] or '未分类',
        'description': str(raw.get('description') or '').strip()[:60],
        'emotion': str(raw.get('emotion') or raw.get('category') or '日常').strip()[:20] or '日常',
        'tags': tags,
        'scenario': scenario[:120],
    }


def update_item(name: str, patch: dict) -> dict:
    """手动分类/打标签，持久化到 catalog.json。"""
    name = _safe_name(name)
    with _lock:
        catalog = _catalog()
        if name not in catalog:
            raise ValueError('该图片不在共享素材目录中')
        current = catalog[name]
        merged = {**current, **{k: v for k, v in patch.items() if v is not None}}
        if 'tags' in patch or any(k in patch for k in ('category', 'description', 'emotion', 'scenario')):
            merged = {**current, **_clean_meta({'category': merged.get('category'),
                                                'description': merged.get('description'),
                                                'emotion': merged.get('emotion'),
                                                'tags': merged.get('tags'),
                                                'scenario': merged.get('scenario')})}
        catalog[name] = merged
        _write_catalog(catalog)
        return merged
