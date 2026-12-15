"""知言 Zhiyan —— 全局配置。"""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent  # backend/
PROJECT_DIR = BASE_DIR.parent

# 读取 .env（项目根目录或 backend 目录下的都可以），没有则忽略
try:  # pragma: no cover - 环境相关
    from dotenv import load_dotenv

    for _candidate in (PROJECT_DIR / ".env", BASE_DIR / ".env"):
        if _candidate.exists():
            load_dotenv(_candidate, override=False)
except Exception:  # pragma: no cover
    pass

DATA_DIR = Path(os.environ.get("ZHIYAN_DATA_DIR", BASE_DIR / "data"))
UPLOAD_DIR = DATA_DIR / "uploads"
EXPORT_DIR = DATA_DIR / "exports"
SAMPLES_DIR = BASE_DIR / "samples"
DOCS_DIR = PROJECT_DIR / "docs"
DELIVER_DIR = PROJECT_DIR / "deliverables"

for _d in (DATA_DIR, UPLOAD_DIR, EXPORT_DIR, SAMPLES_DIR, DOCS_DIR, DELIVER_DIR):
    _d.mkdir(parents=True, exist_ok=True)

DATABASE_URL = os.environ.get("ZHIYAN_DATABASE_URL", f"sqlite:///{(DATA_DIR / 'zhiyan.db').as_posix()}")

APP_NAME = "月玖的宝藏群"
APP_SUBTITLE = "AI 智能社群洞察与运营助手"
APP_SLOGAN = "听懂每一句群聊，发现每一个值得关注的声音。"
VERSION = "1.0.0"

# ---- LLM（服务端持有，绝不返回给前端明文）----
LLM_BASE_URL = os.environ.get("ZHIYAN_LLM_BASE_URL", "https://api.deepseek.com/v1")
LLM_API_KEY = os.environ.get("ZHIYAN_LLM_API_KEY", "")
LLM_MODEL = os.environ.get("ZHIYAN_LLM_MODEL", "deepseek-chat")
LLM_TIMEOUT = float(os.environ.get("ZHIYAN_LLM_TIMEOUT", "90"))
LLM_MAX_TOKENS = int(os.environ.get("ZHIYAN_LLM_MAX_TOKENS", "3000"))

# ---- 分析参数 ----
MAX_LLM_SAMPLE_MESSAGES = 220          # 单次送入模型的消息上限（控制成本）
MIN_MESSAGES_FOR_HEALTH = 20           # 数据不足时不计算健康度
SUPPORTED_EXTS = {".txt", ".csv", ".xlsx", ".xls", ".json", ".log"}
MAX_UPLOAD_MB = 64

BASIC_MODE_BANNER = "当前为基础分析模式，尚未启用大语言模型。"
