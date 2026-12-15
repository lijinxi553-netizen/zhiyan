"""局域网/手机访问信息：给“设置 → 手机与电脑访问”提供地址与一次性二维码。

- 只有本机请求能看到口令与二维码票据（手机扫码用票据换 Cookie，不需要手动输入口令）
- 通过反向代理访问时，按请求的 Host 组装对外地址
"""
from __future__ import annotations

import base64
import io
import socket
import subprocess
import time

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from .. import auth

router = APIRouter()

TICKET_TTL = 900  # 二维码 15 分钟内有效
_VIRTUAL = (
    "vethernet", "vmware", "virtualbox", "hyper-v", "loopback", "wsl", "tailscale",
    "zerotier", "clash", "tun", "tap", "wintun", "utun", "radmin", "npcap", "bluetooth",
    "docker", "vpn",
)
_cache: dict = {"at": 0.0, "ips": []}


def _from_socket() -> list[str]:
    ips: list[str] = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("223.5.5.5", 80))
            ips.append(probe.getsockname()[0])
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    return ips


def _lan_ips() -> list[str]:
    """只给出手机真的能连上的地址：排除 Docker / Hyper-V / VPN / TUN 之类的虚拟网卡。"""
    now = time.time()
    if _cache["ips"] and now - _cache["at"] < 60:
        return list(_cache["ips"])
    ips: list[str] = []
    try:
        script = (
            "Get-NetIPAddress -AddressFamily IPv4 -ErrorAction Stop | "
            "Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' -and $_.PrefixOrigin -ne 'WellKnown' } | "
            "Sort-Object InterfaceMetric | "
            "ForEach-Object { $a=(Get-NetAdapter -InterfaceIndex $_.InterfaceIndex -ErrorAction SilentlyContinue); "
            "if ($a -and $a.Status -eq 'Up') { \"$($a.InterfaceDescription)|$($_.IPAddress)\" } }"
        )
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=8,
        ).stdout
        for line in out.splitlines():
            if "|" not in line:
                continue
            desc, ip = line.split("|", 1)
            ip = ip.strip()
            if not ip or any(v in desc.lower() for v in _VIRTUAL):
                continue
            if ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    if not ips:
        ips = [ip for ip in _from_socket() if not ip.startswith(("127.", "169.254.", "0.", "198.18.", "198.19."))]
    _cache.update({"at": now, "ips": ips[:4]})
    return list(_cache["ips"])


def _base_url(request: Request) -> str:
    host = request.headers.get("host") or ""
    scheme = request.headers.get("x-forwarded-proto") or request.url.scheme or "http"
    if host:
        return f"{scheme}://{host}".rstrip("/")
    return f"{scheme}://127.0.0.1:{request.url.port or 8000}"


def _qr_png(text: str) -> bytes | None:
    try:
        import qrcode

        img = qrcode.make(text, box_size=8, border=2)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()
    except Exception:
        return None


def _payload(request: Request) -> dict:
    local = auth.is_local(request)
    base = _base_url(request)
    lan = _lan_ips()
    port = request.url.port or 8000
    if request.headers.get("host", "").count(":") == 1:
        try:
            port = int(request.headers["host"].split(":")[1])
        except ValueError:
            pass
    lan_urls = [f"http://{ip}:{port}/app/" for ip in lan]
    data: dict = {
        "local": local,
        "base": base,
        "port": port,
        "lan_ips": lan,
        "lan_urls": lan_urls,
        "pc_url": f"{base}/app/",
        "tip": "手机与电脑连同一个 WiFi/热点，扫码或输入地址即可。",
    }
    if local:
        ticket = auth.issue_ticket(TICKET_TTL)
        link = f"{base}/login?k={ticket}&next=%2Fapp%2F"
        png = _qr_png(link)
        data.update(
            {
                "password": auth.password(),
                "login_link": link,
                "expires_in": TICKET_TTL,
                "qr": ("data:image/png;base64," + base64.b64encode(png).decode()) if png else "",
                "phone_qr": [],
            }
        )
        # 每个局域网地址一张二维码，手机扫哪个都能进
        for url in lan_urls:
            t = auth.issue_ticket(TICKET_TTL)
            qlink = f"{url.replace('/app/', '/')}login?k={t}&next=%2Fapp%2F"
            img = _qr_png(qlink)
            if img:
                data["phone_qr"].append(
                    {"url": url, "qr": "data:image/png;base64," + base64.b64encode(img).decode()}
                )
    return data


@router.get("/net/access")
def access_info(request: Request):
    return JSONResponse(_payload(request))


@router.get("/net/qr.png")
def access_qr(request: Request):
    """可直接被 <img src> 引用：手机扫这张图即登录。"""
    png = _qr_png(f"{_base_url(request)}/login?k={auth.issue_ticket(TICKET_TTL)}&next=%2Fapp%2F")
    if not png:
        return JSONResponse({"detail": "本机没有安装 qrcode，请改用地址+口令登录。"}, status_code=503)
    return Response(content=png, media_type="image/png", headers={"Cache-Control": "no-store"})
