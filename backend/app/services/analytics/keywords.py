"""中文分词与关键词抽取（jieba + 自研轻量 TF-IDF）。"""
from __future__ import annotations

import math
import re
import threading
from collections import Counter, defaultdict

from .lexicons import DOMAIN_WORDS, STOPWORDS

_lock = threading.Lock()
_ready = False

_ASCII_BAD = re.compile(r"^[a-zA-Z]{1,2}$")
_HAS_CJK = re.compile(r"[\u4e00-\u9fff]")
_NUM = re.compile(r"^\d+(\.\d+)?$")
_WEAK_TOKEN = re.compile(
    r"^(第)?[一二三四五六七八九十百千万零两0-9]+[期集次个位条点分块元毛岁天年月周号批遍集]?$"
)
_WEAK_SUFFIX = ("一点", "一些", "一下", "两集", "几期")
_NOISE_TOKEN = re.compile(r"^(?:AAA)?[0-9A-Fa-f]{8,}$|^[A-Za-z0-9_]{16,}$")


def _ensure_jieba():
    global _ready
    if _ready:
        return
    with _lock:
        if _ready:
            return
        import logging

        import jieba

        jieba.setLogLevel(logging.WARNING)
        for w in DOMAIN_WORDS:
            jieba.add_word(w, freq=2000)
        _ready = True


def tokenize(text: str, *, keep_stop: bool = False) -> list[str]:
    """分词并过滤停用词/数字/单字噪声。"""
    if not text:
        return []
    _ensure_jieba()
    import jieba

    text = re.sub(r"\[[^\]]{1,10}\]", " ", text)
    text = re.sub(r"https?://\S+", " ", text)
    tokens = []
    for tok in jieba.cut(text, cut_all=False):
        tok = tok.strip()
        if not tok:
            continue
        if len(tok) == 1 and not _HAS_CJK.match(tok):
            continue
        if len(tok) < 2:
            continue
        if _NUM.match(tok) or _ASCII_BAD.match(tok):
            continue
        if _WEAK_TOKEN.match(tok) or tok.endswith(_WEAK_SUFFIX):
            continue
        if _NOISE_TOKEN.match(tok):
            continue
        if not keep_stop and tok in STOPWORDS:
            continue
        tokens.append(tok)
    return tokens


def noun_tokens(text: str, min_len: int = 2) -> list[str]:
    """只保留名词性词（用于需求/问题命名）。"""
    if not text:
        return []
    _ensure_jieba()
    import jieba.posseg as pseg

    cleaned = re.sub(r"\[[^\]]{1,10}\]", " ", text)
    cleaned = re.sub(r"https?://\S+", " ", cleaned)
    out: list[str] = []
    for pair in pseg.cut(cleaned):
        word, flag = pair.word.strip(), pair.flag
        if len(word) < min_len:
            continue
        if _NUM.match(word) or _ASCII_BAD.match(word) or _WEAK_TOKEN.match(word) or word.endswith(_WEAK_SUFFIX):
            continue
        if _NOISE_TOKEN.match(word):
            continue
        if word in STOPWORDS:
            continue
        if flag.startswith("n") or flag in ("vn", "an", "eng", "l", "i", "nz"):
            out.append(word)
    return out


def extract_keywords(texts: list[str], top_k: int = 40) -> list[dict]:
    """TF-IDF 关键词抽取（文档 = 单条消息）。"""
    if not texts:
        return []
    df: Counter = Counter()
    tf: Counter = Counter()
    for t in texts:
        toks = set(tokenize(t))
        for tok in toks:
            df[tok] += 1
        for tok in tokenize(t):
            tf[tok] += 1
    n_docs = max(len(texts), 1)
    scored = []
    for tok, f in tf.items():
        if f < 2:
            continue
        idf = math.log((1 + n_docs) / (1 + df.get(tok, 1))) + 1.0
        length_bonus = 1.0 if 2 <= len(tok) <= 4 else 0.7
        scored.append({"word": tok, "count": f, "doc_count": df.get(tok, 1), "score": round(f * idf * length_bonus, 4)})
    scored.sort(key=lambda x: (-x["score"], -x["count"]))
    return scored[:top_k]


def keyword_docs(texts: list[str], top_k: int = 30) -> tuple[list[dict], dict[str, set[int]]]:
    """返回关键词列表 + 每个关键词命中的消息下标集合。"""
    if not texts:
        return [], {}
    tokenized = [set(tokenize(t)) for t in texts]
    df: Counter = Counter()
    tf: Counter = Counter()
    for toks in tokenized:
        for tok in toks:
            df[tok] += 1
            tf[tok] += 1
    n_docs = max(len(texts), 1)
    scored = []
    for tok, f in tf.items():
        if f < 2:
            continue
        idf = math.log((1 + n_docs) / (1 + df.get(tok, 1))) + 1.0
        length_bonus = 1.0 if 2 <= len(tok) <= 4 else 0.7
        scored.append((tok, f, f * idf * length_bonus, df.get(tok, 1)))
    scored.sort(key=lambda x: (-x[2], -x[1]))
    words = [{"word": w, "count": c, "doc_count": d, "score": round(s, 4)} for w, c, s, d in scored[:top_k]]
    index: dict[str, set[int]] = defaultdict(set)
    for i, toks in enumerate(tokenized):
        for w in words:
            if w["word"] in toks:
                index[w["word"]].add(i)
    return words, dict(index)


def word_cloud(texts: list[str], top_k: int = 80) -> list[dict]:
    counter: Counter = Counter()
    for t in texts:
        for tok in tokenize(t):
            if len(tok) >= 2:
                counter[tok] += 1
    return [{"name": w, "value": c} for w, c in counter.most_common(top_k)]