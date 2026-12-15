"""OpenAI 兼容大模型客户端（DeepSeek / 通义千问 / 任意兼容服务）。

密钥只保存在服务端（数据库 settings 表或环境变量），接口返回时一律掩码。
任何调用失败都会被上层捕获并回落基础分析模式，绝不伪造模型输出。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

import httpx
from sqlalchemy.orm import Session

from ..config import BASIC_MODE_BANNER, LLM_API_KEY, LLM_BASE_URL, LLM_MAX_TOKENS, LLM_MODEL, LLM_TIMEOUT
from ..models import Setting

KEYS = ("llm_base_url", "llm_api_key", "llm_model", "llm_enabled")


@dataclass
class LLMConfig:
    base_url: str
    api_key: str
    model: str
    enabled: bool

    @property
    def usable(self) -> bool:
        return bool(self.enabled and self.api_key and self.base_url and self.model)

    @property
    def mode(self) -> str:
        return "llm" if self.usable else "basic"

    def masked(self) -> dict:
        key = self.api_key or ""
        masked = ""
        if key:
            masked = key[:4] + "*" * max(len(key) - 8, 4) + key[-4:] if len(key) > 8 else "*" * len(key)
        return {
            "base_url": self.base_url,
            "model": self.model,
            "enabled": self.enabled,
            "has_key": bool(key),
            "api_key_masked": masked,
            "usable": self.usable,
            "mode": self.mode,
            "banner": "" if self.usable else BASIC_MODE_BANNER,
        }


def get_llm_config(db: Session) -> LLMConfig:
    rows = {s.key: s.value for s in db.query(Setting).filter(Setting.key.in_(KEYS)).all()}

    def pick(key: str, env_default: str) -> str:
        v = rows.get(key)
        return v if v not in (None, "") else env_default

    enabled_raw = rows.get("llm_enabled")
    enabled = True if enabled_raw is None else enabled_raw.lower() in ("1", "true", "yes", "on")
    return LLMConfig(
        base_url=pick("llm_base_url", LLM_BASE_URL).rstrip("/"),
        api_key=pick("llm_api_key", LLM_API_KEY),
        model=pick("llm_model", LLM_MODEL),
        enabled=enabled,
    )


def save_llm_config(db: Session, base_url: str | None, api_key: str | None, model: str | None, enabled: bool | None) -> LLMConfig:
    def upsert(key: str, value: str):
        obj = db.get(Setting, key)
        if obj is None:
            db.add(Setting(key=key, value=value))
        else:
            obj.value = value

    if base_url is not None:
        upsert("llm_base_url", base_url.strip())
    if model is not None:
        upsert("llm_model", model.strip())
    if enabled is not None:
        upsert("llm_enabled", "1" if enabled else "0")
    if api_key is not None:
        # 传入空字符串表示清除；传入掩码值（含 *）表示不修改
        if "*" in api_key:
            pass
        else:
            upsert("llm_api_key", api_key.strip())
    db.commit()
    return get_llm_config(db)


class LLMError(RuntimeError):
    pass


def _extract_json(text: str) -> dict | None:
    t = text.strip()
    t = re.sub(r"^```(?:json)?", "", t).strip()
    t = re.sub(r"```$", "", t).strip()
    try:
        return json.loads(t)
    except Exception:
        pass
    start = t.find("{")
    end = t.rfind("}")
    if start >= 0 and end > start:
        snippet = t[start:end + 1]
        try:
            return json.loads(snippet)
        except Exception:
            snippet2 = re.sub(r",\s*([}\]])", r"\1", snippet)
            try:
                return json.loads(snippet2)
            except Exception:
                return None
    return None


def _is_reasoner(model: str) -> bool:
    """识别带思维链(reasoning_content)的推理模型，走差异化参数。

    覆盖：deepseek-reasoner / R1、腾讯混元 hy4 / hy4-flash / hy3 等。
    """
    m = (model or "").lower()
    return ("reasoner" in m or m in ("deepseek-r1", "r1")
            or m.startswith("hy4") or m.startswith("hy3")
            or m.startswith("hunyuan"))


def chat(cfg: LLMConfig, system: str, user: str, *, max_tokens: int | None = None, temperature: float = 0.3) -> dict:
    """调用 /chat/completions，返回 {'content': str, 'usage': {...}}。失败抛 LLMError。"""
    if not cfg.usable:
        raise LLMError("未配置可用的大模型（缺少 API Key 或未启用）。")
    url = f"{cfg.base_url}/chat/completions"
    payload = {
        "model": cfg.model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens or LLM_MAX_TOKENS,
        "stream": False,
    }
    reasoner = _is_reasoner(cfg.model)
    if reasoner:
        # 推理模型：思维链(reasoning_content)会占用 max_tokens，需留足空间，
        # 否则正文被挤空。content 才是给用户的干净回答。
        payload["max_tokens"] = max(payload["max_tokens"], 2000)
        # DeepSeek reasoner 官方建议不传 temperature；Hy4 兼容 temperature，保留。
        m = (cfg.model or "").lower()
        if "reasoner" in m or m in ("deepseek-r1", "r1"):
            payload.pop("temperature", None)
    headers = {"Authorization": f"Bearer {cfg.api_key}", "Content-Type": "application/json"}
    try:
        with httpx.Client(timeout=LLM_TIMEOUT) as client:
            resp = client.post(url, headers=headers, json=payload)
    except httpx.HTTPError as exc:
        raise LLMError(f"网络请求失败：{exc}") from exc
    if resp.status_code >= 400:
        detail = resp.text[:300]
        raise LLMError(f"模型接口返回 {resp.status_code}：{detail}")
    try:
        data = resp.json()
        message = data["choices"][0]["message"]
        # 只读 content：reasoning_content 是内部思维链，绝不外泄给用户。
        content = message.get("content") or ""
    except Exception as exc:  # noqa: BLE001
        raise LLMError(f"模型返回格式异常：{exc}") from exc
    usage = data.get("usage") or {}
    if reasoner and not content:
        raise LLMError("推理模型本次未产出正文（思维链可能耗尽 token），请重试。")
    return {"content": content, "usage": usage}


def chat_json(cfg: LLMConfig, system: str, user: str, *, max_tokens: int | None = None) -> dict:
    res = chat(cfg, system, user, max_tokens=max_tokens)
    parsed = _extract_json(res["content"])
    if parsed is None:
        raise LLMError("模型未返回可解析的 JSON。")
    parsed["_usage"] = res.get("usage") or {}
    return parsed


def test_connection(cfg: LLMConfig) -> dict:
    """真实发起一次最小请求，用于「测试连接」。"""
    if not cfg.api_key:
        return {"ok": False, "message": "尚未填写 API Key。"}
    try:
        res = chat(cfg, "你是一个测试助手，请只回复两个字：可用", "请回复：可用", max_tokens=16, temperature=0)
        return {
            "ok": True,
            "message": "连接成功，大模型可用。",
            "reply": (res["content"] or "").strip()[:40],
            "usage": res.get("usage") or {},
        }
    except LLMError as exc:
        return {"ok": False, "message": str(exc)}
