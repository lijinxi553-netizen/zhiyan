"""联网搜索：给「知言模型」提供实时信息，不伪造结果。

搜索源优先级：360 搜索（中文时效性好）> Bing（国际兜底）。
网络不可用或结果跑偏时返回空，由调用方降级为纯模型回答，
绝不让机器人假装"查过了"。
"""
from __future__ import annotations

import html
import re
import time
from urllib.parse import quote

import httpx

_CACHE: dict[str, tuple[float, list[dict]]] = {}
_TTL = 240.0  # 同一查询 4 分钟内复用
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept-Language": "zh-CN,zh;q=0.9",
}
_STOP = ("阅读更多", "了解更多", "广告", "相关搜索", "抢首评")


def _clean(fragment: str) -> str:
    text = re.sub(r"<[^>]+>", "", fragment)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    for word in _STOP:
        text = text.replace(word, "")
    return text.strip(" ·-—|：:")


def _looks_off_topic(query: str, title: str) -> bool:
    """过滤明显跑偏的结果：如把「薛之谦演唱会」匹配成「薛字百科」。"""
    core = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", query)
    # 取查询里最长的中文实体（通常是要查的人名/主题）
    entities = re.findall(r"[\u4e00-\u9fff]{2,}", query)
    if not entities:
        return False
    key = max(entities, key=len)
    # 若标题里连查询的核心实体都没有，判为跑偏
    return key not in title and key[:2] not in title


def _from_so(query: str, limit: int) -> list[dict]:
    """360 搜索：中文时效性结果质量最好。"""
    url = "https://www.so.com/s?q=" + quote(query)
    with httpx.Client(timeout=15, follow_redirects=True) as client:
        resp = client.get(url, headers=_HEADERS)
    results = []
    for block in re.findall(r'<li[^>]*class="res-list[^"]*"[^>]*>(.*?)</li>', resp.text, re.S):
        tm = re.search(r'<h3[^>]*class="res-title[^"]*"[^>]*>(.*?)</h3>', block, re.S)
        dm = re.search(r'<p[^>]*class="res-desc[^"]*"[^>]*>(.*?)</p>', block, re.S)
        lm = re.search(r'<h3[^>]*res-title[^"]*"[^>]*>.*?href="([^"]+)"', block, re.S)
        title = _clean(tm.group(1)) if tm else ""
        snippet = _clean(dm.group(1)) if dm else ""
        if not title or not snippet or _looks_off_topic(query, title):
            continue
        results.append({"title": title[:120], "snippet": snippet[:300], "url": (lm.group(1) if lm else "")[:400]})
        if len(results) >= limit:
            break
    return results


def _from_bing(query: str, limit: int) -> list[dict]:
    """Bing 兜底。"""
    url = "https://cn.bing.com/search?q=" + quote(query)
    with httpx.Client(timeout=15, follow_redirects=True) as client:
        resp = client.get(url, headers=_HEADERS)
    results = []
    for block in re.findall(r'<li class="b_algo".*?</li>', resp.text, re.S):
        title_m = re.search(r"<h2[^>]*>.*?<a[^>]*>(.*?)</a>", block, re.S)
        cap_m = re.search(r'<p[^>]*>(.*?)</p>', block, re.S)
        link_m = re.search(r'<h2[^>]*>.*?<a[^>]+href="([^"]+)"', block, re.S)
        title = _clean(title_m.group(1)) if title_m else ""
        snippet = _clean(cap_m.group(1)) if cap_m else ""
        if not title or not snippet or _looks_off_topic(query, title):
            continue
        results.append({"title": title[:120], "snippet": snippet[:240], "url": (link_m.group(1) if link_m else "")[:300]})
        if len(results) >= limit:
            break
    return results


def _smart_query(query: str) -> str:
    """把口语问句改写成更利于搜索的关键词串。"""
    q = query.strip()
    # 补年份：问「下一场」这类时效性问题时带上当前/明年，提高命中率
    import datetime
    year = datetime.datetime.now().year
    if re.search(r"下一场|最近|近期|最新|现在|今年", q) and not re.search(r"20\d{2}", q):
        q = f"{q} {year}"
    return q


def search(query: str, limit: int = 5) -> list[dict]:
    """返回 [{'title','snippet','url'}]；失败返回空列表。"""
    query = (query or "").strip()
    if not query:
        return []
    now = time.monotonic()
    cached = _CACHE.get(query)
    if cached and now - cached[0] < _TTL:
        return list(cached[1])
    query = _smart_query(query)
    results: list[dict] = []
    for fetch in (_from_so, _from_bing):
        try:
            results = fetch(query, limit)
        except Exception:  # noqa: BLE001 - 单源失败就试下一个
            results = []
        if results:
            break
    # 只缓存有效结果，避免把跑偏/空结果缓存下来
    if results:
        _CACHE[query] = (now, results)
        return list(results)
    return list(cached[1]) if cached else []


def brief(query: str, limit: int = 5) -> str:
    """给模型看的精简文本块；无结果返回空串。"""
    results = search(query, limit)
    if not results:
        return ""
    lines = [f"{i+1}. {r['title']}：{r['snippet']}" for i, r in enumerate(results)]
    return "\n".join(lines)
