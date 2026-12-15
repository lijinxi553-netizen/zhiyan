"""一键安装 qq-chat-exporter（官方 Shell 模式安装包，无需任何交互）。"""
from __future__ import annotations

import zipfile
from pathlib import Path

import httpx

from .qq_exporter import ASSET_HINT, INSTALL_DIR, RELEASES_API

LOG: list[str] = []

FALLBACK = {
    "version": "v6.3.2",
    "name": "NapCat-QCE-Windows-x64-v6.3.2.zip",
    "url": "https://github.com/shuakami/qq-chat-exporter/releases/download/v6.3.2/NapCat-QCE-Windows-x64-v6.3.2.zip",
    "size": 42346596,
}


def _say(msg: str) -> None:
    LOG.append(msg)
    print(f"[install] {msg}", flush=True)


def latest_asset() -> dict:
    try:
        with httpx.Client(timeout=30.0, follow_redirects=True) as c:
            resp = c.get(
                RELEASES_API,
                headers={
                    "Accept": "application/vnd.github+json",
                    "User-Agent": "zhiyan-zhiyan/1.0 (+local desktop app)",
                },
            )
            if resp.status_code == 200:
                data = resp.json()
                for asset in data.get("assets") or []:
                    name = str(asset.get("name", "")).lower()
                    if ASSET_HINT in name and name.endswith(".zip"):
                        return {
                            "version": data.get("tag_name", ""),
                            "name": asset["name"],
                            "url": asset["browser_download_url"],
                            "size": int(asset.get("size") or 0),
                        }
            _say(f"版本查询返回 {resp.status_code}，改用内置直链下载。")
    except httpx.HTTPError as exc:
        _say(f"版本查询失败（{exc.__class__.__name__}），改用内置直链下载。")
    return FALLBACK


def find_launcher() -> Path | None:
    for cand in ("launcher-user.bat", "NapCat-QCE-Windows-x64/launcher-user.bat"):
        p = INSTALL_DIR / cand
        if p.exists():
            return p
    hits = sorted(INSTALL_DIR.rglob("launcher-user.bat")) if INSTALL_DIR.exists() else []
    return hits[0] if hits else None


def install() -> dict:
    LOG.clear()
    _say("查询最新版本…")
    asset = latest_asset()
    _say(f"准备安装 {asset['version']}（{asset['name']}，{round(asset['size'] / 1048576, 1)} MB）")
    INSTALL_DIR.mkdir(parents=True, exist_ok=True)
    tmp = INSTALL_DIR / asset["name"]
    _say("下载中…")
    with httpx.Client(timeout=600.0, follow_redirects=True) as c:
        with c.stream("GET", asset["url"]) as r:
            if r.status_code != 200:
                raise RuntimeError(f"下载失败（HTTP {r.status_code}）")
            with tmp.open("wb") as fh:
                for chunk in r.iter_bytes(1 << 20):
                    fh.write(chunk)
    _say(f"下载完成 {round(tmp.stat().st_size / 1048576, 1)} MB，解压中…")
    with zipfile.ZipFile(tmp) as zf:
        zf.extractall(INSTALL_DIR)
    tmp.unlink(missing_ok=True)
    launcher = find_launcher()
    if launcher:
        _say(f"安装完成，启动脚本：{launcher}")
    else:
        _say("已解压，但没找到 launcher-user.bat，请手动查看目录。")
    return {
        "ok": bool(launcher),
        "version": asset["version"],
        "dir": str(INSTALL_DIR),
        "launcher": str(launcher) if launcher else "",
        "log": LOG[-12:],
        "message": (
            f"qq-chat-exporter {asset['version']} 已安装到 tools/QQChatExporter。"
            "点「帮我启动」运行它，首次要在弹出的窗口里用 QQ 扫码登录。"
            if launcher
            else "安装包已解压，但未找到启动脚本。"
        ),
    }


if __name__ == "__main__":
    print(install()["message"])