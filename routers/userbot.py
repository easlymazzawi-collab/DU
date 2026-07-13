"""Userbot config + login flow."""

from fastapi import APIRouter
from pydantic import BaseModel
from typing import Optional
from core.db import userbot_config_get, userbot_config_put, audit_log_add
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
