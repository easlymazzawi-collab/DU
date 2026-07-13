"""Userbot config + login flow."""

from fastapi import APIRouter
from pydantic import BaseModel
from typing import Optional
from core.db import userbot_config_get, userbot_config_put, audit_log_add
from fastapi import Request as _Request
from core.pyrogram_runner import (
    start_login, confirm_login, confirm_2fa, logout_userbot, get_login_status
)
from core.state import add_log, get_runtime_state

router = APIRouter()


class UserbotConfigBody(BaseModel):
    api_id: Optional[str] = None
    api_hash: Optional[str] = None
    phone: Optional[str] = None
    session_path: Optional[str] = None
    device_model: Optional[str] = None
    app_version: Optional[str] = None
    stage_chat: Optional[str] = None
    auto_reconnect: Optional[bool] = True


class LoginStartBody(BaseModel):
    phone: str


class LoginCodeBody(BaseModel):
    code: str


class Login2FABody(BaseModel):
    password: str


@router.get("/api/userbot/config")
def get_userbot_config():
    cfg = userbot_config_get()
    # Mask api_hash for security
    if cfg.get("api_hash"):
        cfg["api_hash_masked"] = cfg["api_hash"][:4] + "****" if len(cfg.get("api_hash","")) > 4 else "****"
        cfg["api_hash"] = cfg["api_hash"]  # keep for backend use, mask in display
    return {"ok": True, "data": cfg}


@router.put("/api/userbot/config")
def put_userbot_config(body: UserbotConfigBody):
    result = userbot_config_put(body.dict(exclude_none=True))
    audit_log_add("userbot.config.update", "API config đã cập nhật")
    add_log("INFO", "Userbot config đã lưu", "userbot")
    return {"ok": True, "data": result}


@router.post("/api/userbot/login/start")
def login_start(body: LoginStartBody):
    result = start_login(body.phone)
    if result.get("ok"):
        add_log("INFO", f"Gửi OTP tới {body.phone}", "userbot")
    else:
        add_log("ERROR", f"Login start fail: {result.get('error')}", "userbot")
    return result


@router.post("/api/userbot/login/code")
def login_code(body: LoginCodeBody):
    result = confirm_login(body.code)
    if result.get("done"):
        audit_log_add("userbot.login", f"Đăng nhập thành công: {result.get('name','?')}")
    return result


@router.post("/api/userbot/login/2fa")
def login_2fa(body: Login2FABody):
    result = confirm_2fa(body.password)
    if result.get("done"):
        audit_log_add("userbot.login.2fa", "Đăng nhập 2FA thành công")
    return result


@router.post("/api/userbot/logout")
def logout():
    result = logout_userbot()
    audit_log_add("userbot.logout", "Đăng xuất userbot")
    return result


@router.get("/api/userbot/status")
def userbot_status():
    rs = get_runtime_state()
    ls = get_login_status()
    return {
        "ok": True,
        "connected": rs.get("userbot_connected", False),
        "name": rs.get("userbot_name"),
        "phone": rs.get("userbot_phone"),
        "login_at": rs.get("userbot_login_at"),
        "step": ls.get("step", "idle"),
    }


# ─── Alias endpoints theo tên mà UI (app.bundle.js) gọi ──────────────────────

@router.get("/api/userbot/login-state")
def userbot_login_state():
    """
    UI gọi: GET /api/userbot/login-state
    Trả về trạng thái login hiện tại.
    status: "idle" | "code_sent" | "logged_in" | "need_2fa" | "error"
    """
    from core.pyrogram_runner import get_login_status, is_connected
    from core.state import get_runtime_state
    rs = get_runtime_state()
    ls = get_login_status()
    step = ls.get("step", "idle")

    # Map step → status mà UI hiểu
    status_map = {
        "logged_in": "logged_in",
        "otp_sent":  "code_sent",
        "need_2fa":  "need_2fa",
        "error":     "error",
    }
    return {
        "ok":         True,
        "status":     status_map.get(step, "idle"),
        "phone":      ls.get("phone"),
        "first_name": rs.get("userbot_name", "").split()[0] if rs.get("userbot_name") else None,
        "connected":  is_connected(),
        "step":       step,
    }


@router.post("/api/userbot/send-code")
async def userbot_send_code(request: _Request):
    """
    UI gọi: POST /api/userbot/send-code {phone}
    Proxy tới login/start — gửi OTP.
    """
    body  = await request.json()
    phone = body.get("phone", "").strip()
    if not phone:
        return {"ok": False, "detail": "Thiếu số điện thoại"}
    result = start_login(phone)
    if result.get("ok"):
        if result.get("already"):
            return {"ok": True, "status": "logged_in", "message": "Đã đăng nhập sẵn"}
        return {"ok": True, "status": "code_sent", "message": f"Đã gửi OTP tới {phone}"}
    return {"ok": False, "detail": result.get("error", "Lỗi không xác định")}


@router.post("/api/userbot/confirm-login")
async def userbot_confirm_login(request: _Request):
    """
    UI gọi: POST /api/userbot/confirm-login {code, password}
    Thử OTP trước, nếu cần 2FA thì dùng password.
    """
    from core.pyrogram_runner import confirm_login, confirm_2fa
    from core.db import userbot_config_put, userbot_config_get
    body     = await request.json()
    code     = body.get("code", "").strip()
    password = body.get("password", "").strip()

    # Nếu có code → thử OTP trước
    if code:
        result = confirm_login(code)
        if result.get("done"):
            return {
                "ok":         True,
                "status":     "logged_in",
                "phone":      result.get("phone", ""),
                "first_name": result.get("name", ""),
                "message":    f"Đăng nhập thành công: {result.get('name','?')}"
            }
        if result.get("need_password"):
            return {"ok": True, "status": "need_2fa", "message": "Cần nhập mật khẩu 2FA"}
        return {"ok": False, "detail": result.get("error", "Mã OTP không đúng")}

    # Nếu chỉ có password → 2FA
    if password:
        result = confirm_2fa(password)
        if result.get("done"):
            return {
                "ok":         True,
                "status":     "logged_in",
                "phone":      "",
                "first_name": result.get("name", ""),
                "message":    f"Đăng nhập 2FA thành công: {result.get('name','?')}"
            }
        return {"ok": False, "detail": result.get("error", "Mật khẩu 2FA không đúng")}

    return {"ok": False, "detail": "Cần nhập code OTP hoặc mật khẩu 2FA"}
