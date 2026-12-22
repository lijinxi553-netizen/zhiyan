"""FastAPI 入口。

启动：uvicorn app.main:app --host 127.0.0.1 --port 8000
"""
from __future__ import annotations

import sys
import os
import hashlib
import mimetypes
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

if __package__ in (None, ""):  # 允许 python app/main.py 直接运行
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import APP_NAME, APP_SLOGAN, APP_SUBTITLE, PROJECT_DIR, VERSION  # noqa: E402
from app.database import init_db  # noqa: E402
from app.routers import analysis, core, data, fans, reports, risk, greetings, qq_target, net, admin, memes  # noqa: E402

app = FastAPI(
    title=f"{APP_NAME} API",
    description=f"{APP_SUBTITLE}\n\n{APP_SLOGAN}",
    version=VERSION,
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
# 手机流量和弱网下，压缩能明显减少首屏等待
app.add_middleware(GZipMiddleware, minimum_size=1024)


@app.on_event("startup")
async def _startup():
    from .cloud_seed import restore
    restore()
    init_db()
    # 开机随项目自动加载共享表情素材，并自检损坏/缺失/重复（重复只提示不删）
    from app.services import meme_pool
    try:
        meme_pool.startup_check()
    except Exception as exc:  # 素材加载失败绝不影响主程序启动
        print(f'[shared_memes] 启动加载暂缓：{exc}')
    if os.environ.get('ZHIYAN_WEB_ONLY') == '1':
        return
    from app.services import companion

    companion.start()
    greetings.service.start()


from app import auth  # noqa: E402

auth.install(app)


@app.on_event('shutdown')
async def _shutdown():
    from app.services import companion
    companion.stop()
    greetings.service.stop()


@app.get("/api/health")
def health():
    return {
        "ok": True,
        "app": APP_NAME,
        "version": VERSION,
        # 用于启动器判断“8000 端口上的是不是本项目”，避免两个副本互相抢端口
        "project": os.environ.get("ZHIYAN_PROJECT") or PROJECT_DIR.name,
        "project_id": hashlib.sha256(os.path.normcase(str(PROJECT_DIR.resolve())).encode('utf-8')).hexdigest()[:16],
    }


app.include_router(core.router, prefix="/api", tags=["系统与社群"])
app.include_router(net.router, prefix="/api", tags=["访问方式"])
app.include_router(data.router, prefix="/api", tags=["导入与数据"])
app.include_router(analysis.router, prefix="/api", tags=["工作台与助手"])
app.include_router(fans.router, prefix="/api", tags=["粉丝看板"])
app.include_router(greetings.router, prefix="/api", tags=["温馨问候"])
app.include_router(qq_target.router, prefix="/api", tags=["当前QQ群"])
app.include_router(risk.router, prefix="/api", tags=["违规排查"])
app.include_router(reports.router, prefix="/api", tags=["报告"])
app.include_router(admin.router, prefix="/api", tags=["管理功能"])
app.include_router(memes.router, prefix="/api", tags=["共享表情池"])
if sys.platform == "win32" and os.environ.get("ZHIYAN_WEB_ONLY") != "1":
    from .routers import wechat

    app.include_router(wechat.router, prefix="/api", tags=["微信联动"])
# 生产模式：若前端已构建，则直接由后端托管（单端口运行）
_DIST = PROJECT_DIR / "frontend" / "dist"
# 补充静态资源 MIME：部分 Windows 环境的注册表没有 .webp，会退回 application/octet-stream
for _ext, _mime in ((".webp", "image/webp"), (".avif", "image/avif"), (".woff2", "font/woff2")):
    mimetypes.add_type(_mime, _ext)
if (_DIST / "assets").exists():
    app.mount("/assets", StaticFiles(directory=str(_DIST / "assets")), name="assets")


@app.get("/")
def root():
    if (_DIST / "index.html").exists():
        return RedirectResponse("/app/")
    return JSONResponse(
        {
            "app": APP_NAME,
            "subtitle": APP_SUBTITLE,
            "slogan": APP_SLOGAN,
            "version": VERSION,
            "docs": "/api/docs",
            "frontend_hint": "前端开发地址：http://127.0.0.1:5173 ｜ 后端 API 文档：http://127.0.0.1:8000/api/docs",
        }
    )


@app.get("/app")
def app_root():
    return RedirectResponse("/app/")


@app.get("/whale-reply")
def whale_reply_page():
    """蓝鲸鲸消息接话页：对导入的聊天记录让机器人接话。"""
    from fastapi.responses import FileResponse

    page = PROJECT_DIR / "frontend" / "whale-reply.html"
    if not page.is_file():
        return JSONResponse({"error": "接话页面缺失。"}, status_code=404)
    return FileResponse(str(page), media_type="text/html")


@app.get("/meme-admin")
def meme_admin_page():
    """共享表情池管理页：分类浏览、上传校验、标签持久化、开关概率、预览匹配（不发群）。"""
    from fastapi.responses import FileResponse

    page = PROJECT_DIR / "frontend" / "shared-memes.html"
    if not page.is_file():
        return JSONResponse({"error": "表情池管理页缺失。"}, status_code=404)
    return FileResponse(str(page), media_type="text/html")


@app.middleware("http")
async def _cache_headers(request, call_next):
    response = await call_next(request)
    path = request.url.path
    if path.startswith("/assets/") and response.status_code == 200:
        # 文件名带哈希，可以放心长缓存，手机二次打开几乎是秒开
        response.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
    elif path in ("/app", "/app/") or path.endswith(".html"):
        response.headers.setdefault("Cache-Control", "no-cache")
    return response


@app.get("/app/{path:path}")
def spa(path: str = ""):
    from fastapi.responses import FileResponse

    if not (_DIST / "index.html").exists():
        return JSONResponse({"error": "前端尚未构建，请先执行 npm run build。"}, status_code=404)
    target = (_DIST / (path or "index.html")).resolve()
    if target.is_relative_to(_DIST.resolve()) and target.is_file():
        return FileResponse(str(target))
    return FileResponse(str(_DIST / "index.html"))
