"""轻量联网搜索：给「知言模型」提供实时信息，不伪造结果。

走 Bing 网页结果（无需额外 API Key），提取标题与摘要。网络不可用时返回空，
由调用方降级为纯模型回答，绝不让机器人假装"查过了"。
"""
from __future__ import annotations

import html
import re
import time
from urllib.parse import quote

import httpx

_CACHE: dict[str, tuple[float, list[dict]]] = {}
_TTL = 300.0  # 同一查询 5 分钟内复用，避免频繁请求
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept-Language": "zh-CN,zh;q=0.9",
}
_STOP = ("阅读更多", "了解更多", "广告", "相关搜索")


def _clean(fragment: str) -> str:
    text = re.sub(r"<[^>]+>", "", fragment)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    for word in _STOP:
        text = text.replace(word, "")
    return text.strip(" ·-—|")


def search(query: str, limit: int = 5) -> list[dict]:
    """返回 [{'title','snippet','url'}]；失败返回空列表。"""
    query = (query or "").strip()
    if not query:
        return []
    now = time.monotonic()
    cached = _CACHE.get(query)
    if cached and now - cached[0] < _TTL:
        return list(cached[1])
    try:
        url = "https://cn.bing.com/search?q=" + quote(query)
        with httpx.Client(timeout=15, follow_redirects=True) as client:
            resp = client.get(url, headers=_HEADERS)
        blocks = re.findall(r'<li class="b_algo".*?</li>', resp.text, re.S)
        results = []
        for block in blocks:
            title_m = re.search(r"<h2[^>]*>.*?<a[^>]*>(.*?)</a>", block, re.S)
            cap_m = re.search(r'<p[^>]*>(.*?)</p>', block, re.S)
            link_m = re.search(r'<h2[^>]*>.*?<a[^>]+href="([^"]+)"', block, re.S)
            title = _clean(title_m.group(1)) if title_m else ""
            snippet = _clean(cap_m.group(1)) if cap_m else ""
            if not title or not snippet:
                continue
            results.append({"title": title[:120], "snippet": snippet[:240], "url": (link_m.group(1) if link_m else "")[:300]})
            if len(results) >= limit:
                break
        _CACHE[query] = (now, results)
        return list(results)
    except Exception:  # noqa: BLE001 - 联网失败就降级
        return list(cached[1]) if cached else []


def brief(query: str, limit: int = 5) -> str:
    """给模型看的精简文本块；无结果返回空串。"""
    results = search(query, limit)
    if not results:
        return ""
    lines = [f"{i+1}. {r['title']}：{r['snippet']}" for i, r in enumerate(results)]
    return "\n".join(lines)
