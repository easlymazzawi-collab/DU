"""
core/auth.py — Auth gate: password + session cookie

Flow:
  1. Mở web → kiểm tra cookie "upbain_session"
  2. Cookie hợp lệ → vào app
  3. Cookie sai/thiếu → redirect /login
  4. POST /api/auth/login {password} → kiểm tra VCB_ADMIN_PASSWORD → set cookie
  5. GET /api/auth/logout → xóa cookie

Mặc định:
  - VCB_ADMIN_PASSWORD="" → cần_setup=True, web nhắc đặt mật khẩu lần đầu
  - VCB_AUTH_DISABLED=1 → bỏ qua toàn bộ (dev mode)
  - Session cookie: HttpOnly, SameSite=Lax, 30 ngày

Protect:
  - Mọi route /api/* trừ /api/auth/* và /api/health
  - Mọi route tĩnh không cần auth (CSS/JS)
  - HTML trang / → serve app, JS check auth trước khi render
"""

import os
import secrets
import time
from fastapi import Request, Response
from fastapi.responses import JSONResponse

SESSION_COOKIE = "upbain_session"
SESSION_TTL    = 30 * 24 * 3600  # 30 ngày

# In-memory store (đủ cho 1 người dùng duy nhất)
_valid_tokens: dict[str, float] = {}  # token → expires_at


def _get_password() -> str:
    return os.getenv("VCB_ADMIN_PASSWORD", "")


def _is_disabled() -> bool:
    return os.getenv("VCB_AUTH_DISABLED", "0") == "1"


def _needs_setup() -> bool:
    return not _get_password() and not _is_disabled()


def create_session() -> str:
    token = secrets.token_urlsafe(32)
    _valid_tokens[token] = time.time() + SESSION_TTL
    return token


def is_valid_session(token: str) -> bool:
    if not token:
        return False
    exp = _valid_tokens.get(token)
    if exp is None:
        return False
    if time.time() > exp:
        _valid_tokens.pop(token, None)
        return False
    return True


def revoke_session(token: str):
    _valid_tokens.pop(token, None)


def check_auth(request: Request) -> bool:
    """True nếu được phép truy cập."""
    if _is_disabled():
        return True
    token = request.cookies.get(SESSION_COOKIE, "")
    return is_valid_session(token)


# ─── Auth routes (thêm vào server.py) ────────────────────────────────────────

from fastapi import APIRouter

auth_router = APIRouter()


@auth_router.get("/api/auth/status")
def auth_status(request: Request):
    disabled = _is_disabled()
    needs    = _needs_setup()
    token    = request.cookies.get(SESSION_COOKIE, "")
    authed   = is_valid_session(token) or disabled
    return {
        "ok":         True,
        "enabled":    not disabled,
        "needs_setup": needs,
        "authed":     authed,
    }


@auth_router.post("/api/auth/login")
async def auth_login(request: Request, response: Response):
    body     = await request.json()
    password = body.get("password", "")

    if _is_disabled():
        return {"ok": True, "authed": True, "note": "auth disabled"}

    if _needs_setup():
        # Lần đầu: đặt mật khẩu mới
        if not password:
            return JSONResponse({"ok": False, "error": "Cần đặt mật khẩu"}, 400)
        # Lưu vào .env
        _write_password_to_env(password)
        os.environ["VCB_ADMIN_PASSWORD"] = password

    correct = _get_password()
    if not correct or password != correct:
        return JSONResponse({"ok": False, "error": "Sai mật khẩu"}, 401)

    token = create_session()
    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        max_age=SESSION_TTL,
        httponly=True,
        samesite="lax",
        secure=False,  # True nếu HTTPS
    )
    return {"ok": True, "authed": True}


@auth_router.post("/api/auth/logout")
def auth_logout(request: Request, response: Response):
    token = request.cookies.get(SESSION_COOKIE, "")
    revoke_session(token)
    response.delete_cookie(SESSION_COOKIE)
    return {"ok": True}


def _write_password_to_env(password: str):
    """Ghi VCB_ADMIN_PASSWORD vào .env."""
    env_path = os.getenv("ENV_FILE", ".env")
    try:
        lines = []
        found = False
        if os.path.exists(env_path):
            with open(env_path, "r", encoding="utf-8") as f:
                for line in f.read().splitlines():
                    if line.strip().startswith("VCB_ADMIN_PASSWORD"):
                        lines.append(f"VCB_ADMIN_PASSWORD={password}")
                        found = True
                    else:
                        lines.append(line)
        if not found:
            lines.append(f"VCB_ADMIN_PASSWORD={password}")
        with open(env_path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    except Exception:
        pass


# ─── Middleware helper ────────────────────────────────────────────────────────

AUTH_EXEMPT_PREFIXES = (
    "/static/",
    "/api/auth/",
    "/api/health",
    "/api/realtime/",   # SSE stream — UI cần trước khi auth
    "/api/logs/stream", # SSE log stream
    "/api/runtime/logs",# Log history HTTP fallback
)


def is_auth_exempt(path: str) -> bool:
    """True nếu đường dẫn không cần auth."""
    for prefix in AUTH_EXEMPT_PREFIXES:
        if path.startswith(prefix):
            return True
    if path in ("/", "/dashboard", "/favicon.ico"):
        return True  # trang HTML tự check auth qua JS
    return False
