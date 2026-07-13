"""
Pyrogram userbot wrapper — tích hợp logic từ v30autoxep_co_all CHECK.py

Quản lý:
  - Kết nối / ngắt kết nối Pyrogram client
  - Đăng nhập (phone → OTP → 2FA)
  - Forward operations (batch, sequence)
  - Folder sync
  - Channel dead-check
"""

import asyncio
import copy
import json
import logging
import os
import random
import threading
import time
from typing import Optional

from core.state import add_log, update_runtime, get_runtime_state

logger = logging.getLogger(__name__)

# ─── Singleton client ─────────────────────────────────────────────────────────

_client = None
_client_loop: Optional[asyncio.AbstractEventLoop] = None
_client_thread: Optional[threading.Thread] = None
_client_lock = threading.Lock()

_login_state = {
    "step": "idle",   # idle | phone_sent | otp_sent | logged_in | error
    "phone": None,
    "phone_hash": None,
    "error": None,
}


def get_client():
    return _client


def is_connected() -> bool:
    c = _client
    if c is None:
        return False
    try:
        return c.is_connected
    except Exception:
        return False


# ─── Login flow ───────────────────────────────────────────────────────────────

def _get_userbot_config() -> dict:
    try:
        from core.db import userbot_config_get
        return userbot_config_get()
    except Exception:
        return {}


def start_login(phone: str) -> dict:
    """Step 1: send OTP to phone."""
    global _client, _client_loop, _client_thread

    cfg = _get_userbot_config()
    api_id   = int(cfg.get("api_id") or os.getenv("API_ID", "0") or 0)
    api_hash = cfg.get("api_hash") or os.getenv("API_HASH", "")
    session  = cfg.get("session_path") or "data/sessions/admin_userbot.session"

    if not api_id or not api_hash:
        return {"ok": False, "error": "Chưa có API_ID / API_HASH. Điền ở tab Admin userbot."}

    os.makedirs(os.path.dirname(session), exist_ok=True)

    _login_state["phone"] = phone
    _login_state["step"] = "starting"
    _login_state["error"] = None

    try:
        from pyrogram import Client as PyrogramClient
        loop = asyncio.new_event_loop()

        def _run_loop():
            asyncio.set_event_loop(loop)
            loop.run_forever()

        t = threading.Thread(target=_run_loop, daemon=True, name="pyrogram-login")
        t.start()

        async def _do():
            global _client, _client_loop, _client_thread
            try:
                c = PyrogramClient(
                    name=session,
                    api_id=api_id,
                    api_hash=api_hash,
                    phone_number=phone,
                    in_memory=False,
                )
                await c.connect()
                _client = c
                _client_loop = loop
                _client_thread = t

                if await c.is_user_authorized():
                    me = await c.get_me()
                    _login_state["step"] = "logged_in"
                    update_runtime(
                        userbot_connected=True,
                        userbot_name=f"{me.first_name} {me.last_name or ''}".strip(),
                        userbot_phone=phone,
                        userbot_login_at=time.time(),
                    )
                    return {"ok": True, "already": True,
                            "name": me.first_name, "username": me.username}

                sent = await c.send_code(phone)
                _login_state["phone_hash"] = sent.phone_code_hash
                _login_state["step"] = "otp_sent"
                add_log("INFO", f"OTP đã gửi tới {phone}", "userbot")
                return {"ok": True, "already": False}
            except Exception as e:
                _login_state["step"] = "error"
                _login_state["error"] = str(e)
                return {"ok": False, "error": str(e)}

        fut = asyncio.run_coroutine_threadsafe(_do(), loop)
        return fut.result(timeout=30)

    except Exception as e:
        _login_state["step"] = "error"
        _login_state["error"] = str(e)
        return {"ok": False, "error": str(e)}


def confirm_login(code: str) -> dict:
    """Step 2: confirm OTP."""
    global _client, _client_loop

    if not _client or not _client_loop:
        return {"ok": False, "error": "Chưa gửi OTP. Gọi start_login trước."}

    async def _do():
        try:
            from pyrogram.errors import SessionPasswordNeeded
            await _client.sign_in(
                phone_number=_login_state["phone"],
                phone_code_hash=_login_state["phone_hash"],
                phone_code=code,
            )
            me = await _client.get_me()
            _login_state["step"] = "logged_in"
            update_runtime(
                userbot_connected=True,
                userbot_name=f"{me.first_name} {me.last_name or ''}".strip(),
                userbot_phone=_login_state["phone"],
                userbot_login_at=time.time(),
            )
            add_log("INFO", f"Đăng nhập thành công: {me.first_name}", "userbot")
            return {"ok": True, "done": True,
                    "name": me.first_name, "username": me.username}
        except Exception as e:
            if "PASSWORD_HASH_INVALID" in str(e) or "SessionPasswordNeeded" in type(e).__name__:
                _login_state["step"] = "need_2fa"
                return {"ok": True, "need_password": True}
            _login_state["step"] = "error"
            _login_state["error"] = str(e)
            return {"ok": False, "error": str(e)}

    try:
        fut = asyncio.run_coroutine_threadsafe(_do(), _client_loop)
        return fut.result(timeout=30)
    except Exception as e:
        return {"ok": False, "error": str(e)}


def confirm_2fa(password: str) -> dict:
    """Step 3: confirm 2FA password."""
    if not _client or not _client_loop:
        return {"ok": False, "error": "Session không hợp lệ."}

    async def _do():
        try:
            await _client.check_password(password)
            me = await _client.get_me()
            _login_state["step"] = "logged_in"
            update_runtime(
                userbot_connected=True,
                userbot_name=f"{me.first_name} {me.last_name or ''}".strip(),
                userbot_phone=_login_state["phone"],
                userbot_login_at=time.time(),
            )
            add_log("INFO", f"Đăng nhập 2FA thành công: {me.first_name}", "userbot")
            return {"ok": True, "done": True,
                    "name": me.first_name, "username": me.username}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    try:
        fut = asyncio.run_coroutine_threadsafe(_do(), _client_loop)
        return fut.result(timeout=30)
    except Exception as e:
        return {"ok": False, "error": str(e)}


def logout_userbot() -> dict:
    global _client, _client_loop

    if not _client or not _client_loop:
        update_runtime(userbot_connected=False, userbot_name=None, userbot_phone=None)
        _login_state["step"] = "idle"
        return {"ok": True}

    async def _do():
        try:
            await _client.log_out()
        except Exception:
            pass
        finally:
            try:
                await _client.disconnect()
            except Exception:
                pass

    try:
        fut = asyncio.run_coroutine_threadsafe(_do(), _client_loop)
        fut.result(timeout=10)
    except Exception:
        pass

    _client = None
    _login_state["step"] = "idle"
    update_runtime(userbot_connected=False, userbot_name=None, userbot_phone=None)
    add_log("INFO", "Đã đăng xuất userbot", "userbot")
    return {"ok": True}


def get_login_status() -> dict:
    return {
        "step": _login_state["step"],
        "phone": _login_state["phone"],
        "connected": is_connected(),
        "error": _login_state.get("error"),
    }


def _auto_connect(cfg: dict):
    """
    Tự kết nối lại userbot khi server start nếu session đã có.
    Không cần OTP vì session đã được lưu trước đó.
    """
    global _client, _client_loop, _client_thread
    api_id   = int(cfg.get("api_id") or os.getenv("API_ID", "0") or 0)
    api_hash = cfg.get("api_hash") or os.getenv("API_HASH", "")
    session  = cfg.get("session_path") or "data/sessions/admin_userbot.session"

    if not api_id or not api_hash:
        add_log("WARN", "API_ID/API_HASH chưa set — không thể auto-connect", "userbot")
        return

    loop = asyncio.new_event_loop()

    def _run_loop():
        asyncio.set_event_loop(loop)
        loop.run_forever()

    t = threading.Thread(target=_run_loop, daemon=True, name="pyrogram-auto")
    t.start()

    async def _do():
        try:
            from pyrogram import Client as PyrogramClient
            c = PyrogramClient(name=session, api_id=api_id, api_hash=api_hash)
            await c.connect()
            if await c.is_user_authorized():
                me = await c.get_me()
                global _client, _client_loop, _client_thread
                _client = c
                _client_loop = loop
                _client_thread = t
                _login_state["step"] = "logged_in"
                update_runtime(
                    userbot_connected=True,
                    userbot_name=f"{me.first_name} {me.last_name or ''}".strip(),
                    userbot_phone=_login_state.get("phone") or cfg.get("phone") or "",
                    userbot_login_at=time.time(),
                )
                add_log("INFO", f"Auto-connect thành công: {me.first_name} (@{me.username})", "userbot")
            else:
                await c.disconnect()
                add_log("WARN", "Session hết hạn — cần đăng nhập lại", "userbot")
        except Exception as e:
            add_log("ERROR", f"Auto-connect lỗi: {e}", "userbot")

    fut = asyncio.run_coroutine_threadsafe(_do(), loop)
    try:
        fut.result(timeout=15)
    except Exception as e:
        add_log("ERROR", f"Auto-connect timeout: {e}", "userbot")


# ─── Channel operations ───────────────────────────────────────────────────────

def _run_in_loop(coro, timeout: float = 30):
    """Run a coroutine in the Pyrogram event loop and return result."""
    if not _client_loop:
        raise RuntimeError("Pyrogram client chưa kết nối.")
    fut = asyncio.run_coroutine_threadsafe(coro, _client_loop)
    return fut.result(timeout=timeout)


def resolve_channel_info(peer: str) -> dict:
    """Resolve channel info from peer (id/username/link)."""
    if not _client or not is_connected():
        return {"ok": False, "error": "Chưa kết nối userbot."}
    try:
        async def _do():
            chat = await _client.get_chat(peer)
            return {
                "ok": True,
                "id": chat.id,
                "title": getattr(chat, "title", "") or "",
                "username": getattr(chat, "username", "") or "",
            }
        return _run_in_loop(_do())
    except Exception as e:
        return {"ok": False, "error": str(e)}


def check_channels_dead(chat_ids: list[str]) -> dict:
    """Check which channels are dead/inaccessible."""
    if not _client or not is_connected():
        return {"ok": False, "error": "Chưa kết nối userbot.", "dead": [], "alive": chat_ids}
    dead, alive = [], []

    async def _do():
        for cid in chat_ids:
            try:
                await _client.get_chat(cid)
                alive.append(cid)
            except Exception as e:
                err = str(e).lower()
                if any(x in err for x in ["invalid", "private", "not found", "banned", "forbidden"]):
                    dead.append(cid)
                else:
                    alive.append(cid)

    try:
        _run_in_loop(_do(), timeout=60)
        return {"ok": True, "dead": dead, "alive": alive}
    except Exception as e:
        return {"ok": False, "error": str(e), "dead": [], "alive": chat_ids}


def sync_folders_from_telegram(folder_links: list[str]) -> dict:
    """Sync channels from addlist folder links."""
    if not _client or not is_connected():
        return {"ok": False, "error": "Chưa kết nối userbot.", "added": []}

    added = []

    async def _do():
        from pyrogram.raw import functions as raw_fn
        import re
        for link in folder_links:
            m = re.search(r"addlist/([A-Za-z0-9_+=-]+)", link.strip())
            if not m:
                continue
            slug = m.group(1)
            try:
                result = await _client.invoke(
                    raw_fn.chatlists.CheckChatlistInvite(slug=slug)
                )
                chats = getattr(result, "chats", [])
                for chat in chats:
                    title = getattr(chat, "title", "") or ""
                    chat_id = getattr(chat, "id", None)
                    if chat_id and title:
                        added.append({
                            "id": str(-100 * 10**10 - int(chat_id)) if chat_id > 0 else str(chat_id),
                            "title": title,
                            "username": getattr(chat, "username", "") or "",
                        })
            except Exception as e:
                add_log("WARN", f"sync_folder({slug}): {e}", "userbot")

    try:
        _run_in_loop(_do(), timeout=60)
        return {"ok": True, "added": added}
    except Exception as e:
        return {"ok": False, "error": str(e), "added": added}


def probe_ads_source(source: str) -> dict:
    """Probe an ads source — return count/title."""
    if not _client or not is_connected():
        return {"ok": False, "error": "Chưa kết nối userbot.", "count": 0, "title": ""}
    try:
        async def _do():
            chat = await _client.get_chat(source)
            count = 0
            async for _ in _client.get_chat_history(source, limit=200):
                count += 1
            return {
                "ok": True,
                "title": getattr(chat, "title", source),
                "count": count,
            }
        return _run_in_loop(_do(), timeout=30)
    except Exception as e:
        return {"ok": False, "error": str(e), "count": 0, "title": ""}


def get_system_stats() -> dict:
    """Get machine CPU/RAM/disk stats."""
    try:
        import psutil
        cpu = psutil.cpu_percent(interval=0.1)
        mem = psutil.virtual_memory()
        disk = psutil.disk_usage("/")
        return {
            "source": "psutil",
            "cpu": {"load": cpu, "cores": psutil.cpu_count(), "label": f"{cpu:.0f}%"},
            "ram": {
                "used": round(mem.used / 1e9, 2),
                "total": round(mem.total / 1e9, 2),
                "unit": "GB",
                "percent": mem.percent,
            },
            "disk": {
                "used": round(disk.used / 1e9, 1),
                "total": round(disk.total / 1e9, 1),
                "unit": "GB",
                "percent": disk.percent,
            },
            "updatedAt": time.strftime("%H:%M:%S"),
        }
    except ImportError:
        return {
            "source": "unavailable",
            "cpu": {"load": 0, "cores": 0, "label": "N/A"},
            "ram": {"used": 0, "total": 0, "unit": "GB"},
            "disk": {"used": 0, "total": 0, "unit": "GB"},
            "updatedAt": "psutil not installed",
        }


# ─── Telegram API wrappers (for botops) ──────────────────────────────────────

def telegram_send(chat_id: str, text: str) -> dict:
    if not _client or not is_connected():
        return {"ok": False, "error": "Userbot chưa kết nối.", "mode": "offline"}
    try:
        async def _do():
            msg = await _client.send_message(chat_id, text)
            return {"ok": True, "mode": "live", "message_id": msg.id}
        return _run_in_loop(_do())
    except Exception as e:
        return {"ok": False, "error": str(e), "mode": "error"}


def telegram_edit(chat_id: str, message_id: int, text: str) -> dict:
    if not _client or not is_connected():
        return {"ok": False, "error": "Userbot chưa kết nối.", "mode": "offline"}
    try:
        async def _do():
            await _client.edit_message_text(chat_id, message_id, text)
            return {"ok": True, "mode": "live"}
        return _run_in_loop(_do())
    except Exception as e:
        return {"ok": False, "error": str(e), "mode": "error"}


def telegram_delete(chat_id: str, message_id: int) -> dict:
    if not _client or not is_connected():
        return {"ok": False, "error": "Userbot chưa kết nối.", "mode": "offline"}
    try:
        async def _do():
            await _client.delete_messages(chat_id, [message_id])
            return {"ok": True, "mode": "live"}
        return _run_in_loop(_do())
    except Exception as e:
        return {"ok": False, "error": str(e), "mode": "error"}


def telegram_forward(from_chat_id: str, to_chat_id: str, message_id: int) -> dict:
    if not _client or not is_connected():
        return {"ok": False, "error": "Userbot chưa kết nối.", "mode": "offline"}
    try:
        async def _do():
            msgs = await _client.forward_messages(to_chat_id, from_chat_id, [message_id])
            return {"ok": True, "mode": "live", "forwarded": len(msgs)}
        return _run_in_loop(_do())
    except Exception as e:
        return {"ok": False, "error": str(e), "mode": "error"}


def telegram_chat_member(chat_id: str, user_id: int) -> dict:
    if not _client or not is_connected():
        return {"ok": False, "error": "Userbot chưa kết nối.", "mode": "offline", "status": "unknown"}
    try:
        async def _do():
            member = await _client.get_chat_member(chat_id, user_id)
            return {
                "ok": True, "mode": "live",
                "status": str(member.status).lower(),
                "member": {"user_id": user_id, "status": str(member.status)},
            }
        return _run_in_loop(_do())
    except Exception as e:
        return {"ok": False, "error": str(e), "mode": "error", "status": "unknown"}


def telegram_self_delete(chat_id: str, message_id: int,
                         minutes: int, on_expire_text: str | None = None) -> dict:
    """Schedule a message for deletion after `minutes`."""
    # Real implementation would use a background task / APScheduler
    # For now we register in app_data and rely on a background sweep
    from core.db import app_data_get, app_data_put
    tasks = app_data_get("_self_delete_tasks") or []
    task_id = f"sd_{int(time.time())}_{message_id}"
    tasks.append({
        "task_id": task_id,
        "chat_id": chat_id,
        "message_id": message_id,
        "delete_at": time.time() + minutes * 60,
        "on_expire_text": on_expire_text,
        "status": "pending",
    })
    app_data_put("_self_delete_tasks", tasks)
    return {"ok": True, "mode": "scheduled", "task_id": task_id}


def telegram_resolve_file_link(chat_id: str, message_id: int | None,
                               file_ref: str, bot_token_alias: str = "") -> dict:
    """Resolve a Telegram file to a CDN URL."""
    if not _client or not is_connected():
        return {"ok": False, "error": "Userbot chưa kết nối.", "mode": "offline", "tg_url": None}
    try:
        async def _do():
            if message_id:
                msg = await _client.get_messages(chat_id, message_id)
                if msg and msg.document:
                    return {
                        "ok": True, "mode": "live",
                        "tg_url": f"https://t.me/c/{str(chat_id).replace('-100','')}/" + str(message_id),
                        "file_ref": file_ref,
                    }
            return {"ok": False, "error": "Không tìm thấy file", "mode": "error", "tg_url": None}
        return _run_in_loop(_do())
    except Exception as e:
        return {"ok": False, "error": str(e), "mode": "error", "tg_url": None}


def telegram_collect_album(chat_id: str, group_id: str) -> dict:
    """Collect album messages by media_group_id."""
    if not _client or not is_connected():
        return {"ok": False, "error": "Userbot chưa kết nối.", "mode": "offline", "messages": []}
    try:
        async def _do():
            msgs = await _client.get_media_group(chat_id, int(group_id))
            return {
                "ok": True, "mode": "live",
                "messages": [{"id": m.id, "type": str(m.media)} for m in msgs],
            }
        return _run_in_loop(_do())
    except Exception as e:
        return {"ok": False, "error": str(e), "mode": "error", "messages": []}
