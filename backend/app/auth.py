"""极简访问门：局域网免登录，公网必须口令；口令 30 天记住。"""
from __future__ import annotations

import hashlib
import hmac
import html
import json
import os
import secrets
import time
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from .config import DATA_DIR

COOKIE = "zy_auth"
DAYS = 30
FAIL_WINDOW = 600
FAIL_LIMIT = 8

_STATE_FILE = Path(DATA_DIR) / "auth.json"
_router = APIRouter()
_fails: dict[str, list[float]] = {}
_tickets: dict[str, float] = {}   # 一次性扫码票据 → 过期时间


def issue_ticket(ttl: int = 900) -> str:
    """生成一次性登录票据（二维码用），用一次即失效。"""
    for key, expiry in list(_tickets.items()):
        if expiry < time.time():
            _tickets.pop(key, None)
    ticket = secrets.token_urlsafe(12)
    _tickets[ticket] = time.time() + ttl
    return ticket


def consume_ticket(ticket: str) -> bool:
    expiry = _tickets.pop(ticket, None)
    return bool(expiry) and expiry > time.time()


def _load() -> dict:
    _STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    if _STATE_FILE.exists():
        try:
            state = json.loads(_STATE_FILE.read_text(encoding="utf-8"))
            if os.environ.get('ZHIYAN_ACCESS_PASSWORD'): state['password'] = os.environ['ZHIYAN_ACCESS_PASSWORD']
            return state
        except Exception:
            pass
    state = {
        "password": os.environ.get('ZHIYAN_ACCESS_PASSWORD') or secrets.token_urlsafe(18),
        "salt": secrets.token_hex(8),
        "created": int(time.time()),
    }
    _STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    return state


def password() -> str:
    return _load()["password"]


def set_password(new: str) -> None:
    st = _load()
    st["password"] = new
    st["salt"] = secrets.token_hex(8)
    _STATE_FILE.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")


def _token() -> str:
    st = _load()
    issued = str(int(time.time()))
    key = (st['salt'] + ':' + st['password']).encode()
    signature = hmac.new(key, issued.encode(), hashlib.sha256).hexdigest()
    return issued + '.' + signature


def _valid_token(value: str) -> bool:
    try:
        issued, signature = value.split('.', 1)
        age = time.time() - int(issued)
        if age < 0 or age > DAYS * 86400: return False
        st = _load()
        key = (st['salt'] + ':' + st['password']).encode()
        expected = hmac.new(key, issued.encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(signature, expected)
    except (ValueError, TypeError): return False


def _is_private(ip: str) -> bool:
    return ip.startswith(("127.", "10.", "192.168.", "::1", "172.16.", "172.17.", "172.18.",
                          "172.19.", "172.2", "172.30.", "172.31."))


def _client_ip(request: Request) -> str:
    # Proxy headers must not determine whether a request is allowed in.
    return request.client.host if request.client else ""


def is_local(request: Request) -> bool:
    """是否本机访问（用于决定能否显示口令与扫码票据）。"""
    ip = _client_ip(request)
    forwarded = any(h in request.headers for h in ('cf-connecting-ip', 'x-forwarded-for', 'forwarded', 'x-forwarded-proto'))
    return ip in ('127.0.0.1', '::1', 'localhost') and not forwarded



def ok(request: Request) -> bool:
    ip = _client_ip(request)
    cloud = os.environ.get('ZHIYAN_REQUIRE_AUTH', '').lower() in ('1', 'true', 'yes')
    forwarded = any(h in request.headers for h in ('cf-connecting-ip','x-forwarded-for','forwarded','x-forwarded-proto'))
    if not cloud and ip in ('127.0.0.1', '::1') and not forwarded:
        return True
    got = request.cookies.get(COOKIE, "")
    return bool(got) and _valid_token(got)


LOGIN_HTML = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>知言 · 访问验证</title>
<style>
body{margin:0;min-height:100vh;min-height:100svh;display:grid;place-items:center;padding:20px;box-sizing:border-box;
background-image:linear-gradient(105deg,rgba(238,246,255,.88) 0%,rgba(220,236,255,.72) 46%,rgba(120,140,220,.38) 100%),url('/assets/mizuki-wallpaper.webp');
background-size:cover;background-position:center,72% 20%;
font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;color:#172b52}
.card{box-sizing:border-box;width:min(calc(100vw - 40px),410px);background:rgba(255,255,255,.86);border:1px solid rgba(255,255,255,.78);border-radius:28px;padding:34px 28px;
box-shadow:0 26px 70px rgba(24,48,110,.28);backdrop-filter:blur(22px) saturate(1.35);-webkit-backdrop-filter:blur(22px) saturate(1.35)}
h1{font-size:24px;margin:0 0 10px;letter-spacing:-.5px}p{font-size:14px;color:#48658f;margin:0 0 24px;line-height:1.8}.eyebrow{font-size:12px;color:#3d7bd6;font-weight:700;margin-bottom:16px;letter-spacing:1px}label{font-size:13px;color:#33517f;display:block;margin-bottom:8px}.input-wrap{position:relative}.input-wrap input{padding-right:65px}.reveal{position:absolute;right:6px;top:2px;width:54px;margin:0;padding:12px 0;background:transparent;color:#3d7bd6;font-size:12px}.reveal:active{background:transparent}button:disabled{opacity:.65;cursor:wait}.foot{font-size:12px;margin:18px 0 0;text-align:center;color:#6d88ad}input:focus-visible,button:focus-visible{outline:3px solid #a9c8f1;outline-offset:3px}
input{width:100%;box-sizing:border-box;padding:13px 15px;border:1px solid rgba(126,168,224,.55);border-radius:14px;
font:inherit;font-size:16px;outline:none;background:rgba(255,255,255,.94);color:#172b52}
input:focus{border-color:#3d7bd6;box-shadow:0 0 0 4px rgba(61,123,214,.16)}
button{width:100%;margin-top:12px;padding:13px;border:0;border-radius:14px;background:linear-gradient(120deg,#3d7bd6,#6a6ad4);color:#fff;box-shadow:0 10px 24px rgba(61,112,205,.36);cursor:pointer;
font:inherit;font-size:15px;font-weight:600}
button:active{filter:brightness(.94)}
.err{color:#c2414f;font-size:12px;margin-top:10px;min-height:16px}
</style></head><body>
<form class="card" method="post" action="/login">
  <div class="eyebrow">月玖的私有工作台</div><h1>欢迎回来</h1>
  <p>输入访问口令，继续整理你的群聊和小收藏。</p>
  <input type="hidden" name="next" value="__NEXT__">
  <label for="pwd">访问口令</label><div class="input-wrap"><input id="pwd" name="pwd" type="password" placeholder="粘贴或输入口令" required autofocus autocomplete="current-password" aria-describedby="login-error"><button class="reveal" type="button" aria-label="显示口令" aria-pressed="false">显示</button></div>
  <button class="submit" type="submit">进入工作台</button>
  <div id="login-error" class="err" role="status" aria-live="polite">__ERR__</div>
  <p class="foot">验证后保留登录 30 天 · 只有持有口令的人能进入</p>
</form><script>
const form=document.querySelector('form'),field=document.querySelector('#pwd'),error=document.querySelector('#login-error'),button=document.querySelector('.submit'),reveal=document.querySelector('.reveal');
reveal.addEventListener('click',()=>{const show=field.type==='password';field.type=show?'text':'password';reveal.textContent=show?'隐藏':'显示';reveal.setAttribute('aria-label',show?'隐藏口令':'显示口令');reveal.setAttribute('aria-pressed',String(show));});
form.addEventListener('submit',async(event)=>{
 event.preventDefault();if(button.disabled)return;button.disabled=true;button.textContent='正在验证…';error.textContent='';
 const controller=new AbortController(),timeout=setTimeout(()=>controller.abort(),30000),hint=setTimeout(()=>{error.textContent='服务可能刚刚唤醒，正在连接，请稍等一下。'},8000);
 try{const response=await fetch('/login',{method:'POST',body:new FormData(form),headers:{Accept:'application/json'},signal:controller.signal});const result=await response.json();if(response.ok&&result.ok){window.location.assign(result.next);return;}error.textContent=result.message||'暂未完成验证，请稍后重试。';}
 catch{error.textContent='连接暂未完成，可能正在唤醒服务。口令已保留，你可以稍后再点一次。';}
 finally{clearTimeout(timeout);clearTimeout(hint);button.disabled=false;button.textContent='进入工作台';}
});
</script></body></html>"""


def _next_path(value):
    value = str(value or '')
    return value if value.startswith('/app/') and not any(x in value for x in ('\\', '\r', '\n')) else '/app/'


@_router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, e: int = 0, next: str = '/app/', k: str = ''):
    target = _next_path(next)
    if k and consume_ticket(k):
        resp = RedirectResponse(target, status_code=303)
        secure = request.url.scheme == 'https' or os.environ.get('ZHIYAN_REQUIRE_AUTH') == '1'
        resp.set_cookie(COOKIE, _token(), max_age=DAYS * 86400, httponly=True, samesite="lax", secure=secure)
        return resp
    if ok(request):
        return RedirectResponse(target, status_code=303)
    err = "尝试次数较多，请10分钟后再试。" if e == 2 else "口令不对，再试一次。" if e else ""
    return HTMLResponse(LOGIN_HTML.replace("__ERR__", err).replace('__NEXT__',html.escape(target,quote=True)))


@_router.post("/login")
async def login_submit(request: Request):
    ip = _client_ip(request)
    now = time.time()
    hits = [t for t in _fails.get(ip, []) if now - t < FAIL_WINDOW]
    json_response = 'application/json' in request.headers.get('accept', '')
    if len(hits) >= FAIL_LIMIT:
        if json_response: return JSONResponse({'ok':False,'message':'尝试次数较多，请10分钟后再试。'},status_code=429,headers={'Retry-After':'600'})
        return RedirectResponse("/login?e=2", status_code=303)
    form = await request.form()
    target = _next_path(form.get('next'))
    pwd = str(form.get("pwd") or "")
    if hmac.compare_digest(pwd.encode(), password().encode()):
        _fails.pop(ip, None)
        resp = JSONResponse({'ok':True,'next':target}) if json_response else RedirectResponse(target, status_code=303)
        secure = request.url.scheme == 'https' or os.environ.get('ZHIYAN_REQUIRE_AUTH') == '1'
        resp.set_cookie(COOKIE, _token(), max_age=DAYS * 86400, httponly=True, samesite="lax", secure=secure)
        return resp
    hits.append(now)
    _fails[ip] = hits
    if json_response:return JSONResponse({'ok':False,'message':'口令不对，请检查大小写，或重新粘贴完整口令。'},status_code=401)
    return RedirectResponse('/login?e=1&next='+quote(target,safe=''), status_code=303)


@_router.get("/api/auth/state")
def auth_state(request: Request):
    return JSONResponse({"ok": ok(request), "ip": _client_ip(request)})


@_router.post('/logout')
def logout():
    response = RedirectResponse('/login',status_code=303)
    response.delete_cookie(COOKIE)
    return response


def install(app) -> None:
    """挂载登录页 + 全局拦截。"""
    from starlette.middleware.base import BaseHTTPMiddleware

    app.include_router(_router)

    # 扫码登录相关的都是「换取登录」的前置接口，本身不持有 Cookie，必须放行
    pass_through = ("/login", "/api/health", "/assets", "/favicon")

    @app.middleware("http")
    async def _gate(request: Request, call_next):
        path = request.url.path
        if any(path.startswith(p) for p in pass_through):
            return await call_next(request)
        if ok(request):
            return await call_next(request)
        if path.startswith("/api/"):
            return JSONResponse({"detail": "需要访问口令", "login": "/login"}, status_code=401)
        return RedirectResponse('/login?next='+quote(str(request.url.path)+('?' + request.url.query if request.url.query else ''),safe=''), status_code=303)
