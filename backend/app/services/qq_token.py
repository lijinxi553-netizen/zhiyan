"""自动读取 qq-chat-exporter 的本地访问令牌（免去手动复制安全码）。"""
from __future__ import annotations

import json
import os
from pathlib import Path

from .qq_exporter import INSTALL_DIR
from ..config import DATA_DIR
from . import qq_native


def _candidates() -> list[Path]:
    if qq_native.enabled():
        return [DATA_DIR / 'qce-runtime' / 'data' / 'security.json']
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    appdata = Path(os.environ.get("APPDATA") or home / "AppData/Roaming")
    local = DATA_DIR / 'qce-runtime' / 'data' / 'security.json'
    mounted = None
    if not local.is_file():
        from .qq_exporter_runtime import mounted_file

        mounted = mounted_file('/app/.qq-chat-exporter', 'security.json')
    return [
        mounted or local,
        home / ".qq-chat-exporter" / "security.json",
        INSTALL_DIR / "config" / "security.json",
        INSTALL_DIR / "NapCat-QCE-Windows-x64" / "config" / "security.json",
        appdata / "QQChatExporter" / "security.json",
    ]


def read_token() -> str:
    for p in _candidates():
        try:
            if not p.exists():
                continue
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        for key in ("accessToken", "access_token", "token"):
            val = data.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return ""


def token_source() -> str:
    for p in _candidates():
        if p.exists():
            return str(p)
    return ""
