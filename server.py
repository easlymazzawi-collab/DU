"""
UpBain Control — FastAPI backend server
API Base: http://127.0.0.1:8000

Chạy:
  python server.py
  uvicorn server:app --host 0.0.0.0 --port 8000 --reload
"""

import os
import logging
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from contextlib import asynccontextmanager

from core.db import init_db
from core.state import add_log

# Configure logging
logging.basicConfig(
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    level=logging.INFO
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    logger.info("UpBain Control server đang khởi động…")
    init_db()
    add_log("INFO", "Server khởi động, DB đã init", "server")

    # Auto-reconnect userbot nếu session đã có
    try:
        from core.db import userbot_config_get
        cfg = userbot_config_get()
        session = cfg.get("session_path") or "data/sessions/admin_userbot.session"
        session_file = session if session.endswith(".session") else session + ".session"
        if os.path.exists(session_file):
            add_log("INFO", f"Session file tìm thấy: {session_file} — đang kết nối…", "userbot")
            try:
                from core.pyrogram_runner import _auto_connect
                _auto_connect(cfg)
            except Exception as e:
                add_log("WARN", f"Auto-connect userbot: {e}", "userbot")
        else:
            add_log("INFO", "Session chưa có — đăng nhập ở tab Admin userbot", "userbot")
    except Exception as e:
        logger.warning(f"Auto-reconnect check: {e}")

    # Khởi động Telegram Bot 24/7 (độc lập với runtime START/STOP)
    try:
        from core.bot_handler import start_bot
        started = start_bot()
        if not started:
            add_log("INFO", "BOT_TOKEN chưa set — cấu hình trong .env hoặc tab Admin bot", "bot")
    except Exception as e:
        add_log("WARN", f"Bot startup: {e}", "bot")

    # Khởi động scheduler
    try:
        from core.scheduler import start_scheduler
        start_scheduler()
    except Exception as e:
        add_log("WARN", f"Scheduler startup: {e}", "scheduler")

    logger.info("Server sẵn sàng tại http://0.0.0.0:8000")
    yield

    # Shutdown
    add_log("INFO", "Server đang tắt", "server")
    try:
        from core.bot_handler import stop_bot
        stop_bot()
    except Exception:
        pass
    logger.info("Server đã tắt")


def _check_bot_token() -> bool:
    try:
        from core.db import bot_config_get
        cfg = bot_config_get("_all_")
        return bool(cfg and (cfg.get("cfg") or {}).get("bot_token"))
    except Exception:
        return False


app = FastAPI(
    title="UpBain Control API",
    description="Backend API cho UpBain Control Web Dashboard",
    version="1.0.0",
    lifespan=lifespan,
)

# CORS — cho phép index.html (file://) và mọi origin gọi API
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    """Bảo vệ tất cả /api/* route (trừ exempt list)."""
    from core.auth import check_auth, is_auth_exempt, _is_disabled
    path = request.url.path
    # Chỉ bảo vệ /api/* và không phải exempt
    if path.startswith("/api/") and not is_auth_exempt(path):
        if not _is_disabled() and not check_auth(request):
            return JSONResponse(
                {"ok": False, "error": "Chưa đăng nhập", "code": "auth_required"},
                status_code=401,
            )
    return await call_next(request)

# ─── Register routers ─────────────────────────────────────────────────────────

from core.auth import auth_router
from routers.health import router as health_router
from routers.runtime import router as runtime_router
from routers.channels import router as channels_router
from routers.mappings import router as mappings_router
from routers.registry import router as registry_router
from routers.bot_config import router as bot_config_router
from routers.view_codes import router as view_codes_router
from routers.broadcast import router as broadcast_router
from routers.bot_admin import router as bot_admin_router
from routers.userbot import router as userbot_router
from routers.settings import router as settings_router
from routers.ads import router as ads_router
from routers.backup import router as backup_router
from routers.logs_router import router as logs_router
from routers.telegram_api import router as telegram_router
from routers.channel_meta import router as channel_meta_router
from routers.app_data import router as app_data_router
from routers.botops import router as botops_router

for r in [
    auth_router, health_router, runtime_router, channels_router, mappings_router,
    registry_router, bot_config_router, view_codes_router, broadcast_router,
    bot_admin_router, userbot_router, settings_router, ads_router,
    backup_router, logs_router, telegram_router, channel_meta_router,
    app_data_router, botops_router,
]:
    app.include_router(r)

# ─── Static files ─────────────────────────────────────────────────────────────
_base_dir = os.path.dirname(__file__)
_static_dir = os.path.join(_base_dir, "static")
if os.path.isdir(_static_dir):
    app.mount("/static", StaticFiles(directory=_static_dir), name="static")


# ─── Serve UI ─────────────────────────────────────────────────────────────────

@app.get("/")
def serve_ui():
    """Serve the clean UpBain Control web dashboard (app.html with external CSS/JS)."""
    base = os.path.dirname(__file__)
    # Prefer the clean separated version
    for name in ("app.html", "index.html"):
        p = os.path.join(base, name)
        if os.path.exists(p):
            return FileResponse(p, media_type="text/html")
    return JSONResponse({"error": "UI not found. Ensure app.html or index.html is present."}, status_code=404)


@app.get("/dashboard")
def serve_dashboard():
    return serve_ui()


# ─── Global error handler ─────────────────────────────────────────────────────

@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.error(f"Unhandled exception: {exc}", exc_info=exc)
    add_log("ERROR", f"Server error: {exc}", "server")
    return JSONResponse(
        status_code=500,
        content={"ok": False, "error": str(exc)},
    )


if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", "8000"))
    host = os.getenv("HOST", "0.0.0.0")
    uvicorn.run(
        "server:app",
        host=host,
        port=port,
        reload=os.getenv("DEV", "0") == "1",
        log_level="info",
    )
