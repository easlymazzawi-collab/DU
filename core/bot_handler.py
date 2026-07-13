"""
core/bot_handler.py — Telegram Bot handler (python-telegram-bot)

Bot chạy LIÊN TỤC 24/7 từ lúc server start.
Auto-restart ngay lập tức nếu crash.

Commands:
  /start [token]  → serve media nếu có token, hoặc welcome
  /today          → gửi bài hôm nay (từ archive)
  /archive [date] → xem bài đã up theo ngày
  /share          → tạo view code ngày hôm nay
  /help           → hướng dẫn

File to link:
  User gửi media → gom album 2s → tạo link fl_xxx → trả link
  User click link → /start fl_xxx → bot forward file lại

Notify:
  notify_new_posts(source, count) → broadcast tới tất cả user
  Gọi từ forwarder sau khi up bài xong
"""

import asyncio
import logging
import os
import time
import threading
from typing import Optional

logger = logging.getLogger(__name__)

# ─── Singleton references ─────────────────────────────────────────────────────
_bot_app   = None
_bot_loop: Optional[asyncio.AbstractEventLoop] = None
_bot_thread: Optional[threading.Thread] = None
_bot_started = False


# ─── Public API ───────────────────────────────────────────────────────────────

def get_bot_token() -> str:
    """Lấy BOT_TOKEN từ DB config hoặc env."""
    try:
        from core.db import bot_config_get
        cfg = bot_config_get("_all_")
        if cfg:
            token = (cfg.get("cfg") or {}).get("bot_token") or ""
            if token:
                return token
    except Exception:
        pass
    return os.getenv("BOT_TOKEN", "")


def is_bot_running() -> bool:
    return _bot_thread is not None and _bot_thread.is_alive()


def start_bot() -> bool:
    """
    Khởi động bot trong thread nền.
    Tự restart nếu crash — chạy mãi mãi.
    """
    global _bot_thread, _bot_started
    token = get_bot_token()
    if not token:
        from core.state import add_log
        add_log("WARN", "BOT_TOKEN chưa set — bot Telegram chưa chạy. "
                        "Set BOT_TOKEN trong .env hoặc Admin bot config.", "bot")
        return False

    if is_bot_running():
        return True

    _bot_started = True

    def _run_forever():
        """Loop tự restart bot nếu crash."""
        while _bot_started:
            try:
                from core.state import add_log
                add_log("INFO", "Bot Telegram đang khởi động…", "bot")
                asyncio.run(_run_bot(token))
            except Exception as e:
                from core.state import add_log
                add_log("ERROR", f"Bot crash: {e} — restart sau 5s", "bot")
                logger.error(f"Bot crash: {e}", exc_info=True)
                time.sleep(5)
            if not _bot_started:
                break
            time.sleep(2)  # Brief pause trước khi restart

    _bot_thread = threading.Thread(target=_run_forever, daemon=True, name="telegram-bot")
    _bot_thread.start()
    from core.state import add_log
    add_log("INFO", "Bot thread đã start (auto-restart enabled)", "bot")
    return True


def stop_bot():
    """Dừng bot gracefully."""
    global _bot_started, _bot_app
    _bot_started = False
    if _bot_app:
        try:
            # Signal stop to polling
            asyncio.run_coroutine_threadsafe(
                _bot_app.updater.stop(),
                _bot_loop or asyncio.new_event_loop()
            )
        except Exception:
            pass


def notify_new_posts(source: str, total_sent: int, channels: list):
    """
    Gọi sau khi up bài xong — broadcast thông báo tới tất cả user bot.
    source: tên nguồn bài
    total_sent: số bài đã forward
    channels: list tên kênh đích
    """
    if not _bot_loop or not _bot_app:
        from core.state import add_log
        add_log("WARN", "notify_new_posts: bot chưa sẵn sàng", "bot")
        return

    async def _do():
        from core.db import bot_user_list
        from core.state import add_log
        import datetime

        today   = datetime.date.today().strftime("%d/%m/%Y")
        ch_text = ", ".join(channels[:3]) + (f" +{len(channels)-3} kênh" if len(channels) > 3 else "")
        text = (
            f"📢 *Bài mới đã lên hôm nay!*\n\n"
            f"📅 {today}\n"
            f"📁 Nguồn: {source}\n"
            f"📤 Số bài: {total_sent}\n"
            f"📡 Kênh: {ch_text}\n\n"
            f"Bấm /today để xem bài hôm nay."
        )

        users = bot_user_list()
        sent = 0
        failed = 0
        for user in users:
            try:
                await _bot_app.bot.send_message(
                    chat_id=user["user_id"],
                    text=text,
                    parse_mode="Markdown",
                )
                sent += 1
                await asyncio.sleep(0.05)   # tránh flood Bot API
            except Exception as e:
                failed += 1
                err = str(e).lower()
                if "blocked" in err or "deactivated" in err:
                    from core.db import get_conn
                    conn = get_conn()
                    conn.execute("UPDATE bot_users SET is_blocked=1 WHERE user_id=?", (user["user_id"],))
                    conn.commit()
                    conn.close()

        add_log("INFO", f"📢 Đã broadcast thông báo bài mới: {sent} user, {failed} lỗi", "bot")

    asyncio.run_coroutine_threadsafe(_do(), _bot_loop)


# ─── Internal bot runner ──────────────────────────────────────────────────────

async def _run_bot(token: str):
    """Main async bot runner."""
    global _bot_app, _bot_loop
    from telegram.ext import (
        ApplicationBuilder, CommandHandler, MessageHandler,
        CallbackQueryHandler, filters,
    )

    _bot_loop = asyncio.get_event_loop()

    app = (
        ApplicationBuilder()
        .token(token)
        .build()
    )
    _bot_app = app

    app.add_handler(CommandHandler("start",   cmd_start))
    app.add_handler(CommandHandler("help",    cmd_help))
    app.add_handler(CommandHandler("today",   cmd_today))
    app.add_handler(CommandHandler("archive", cmd_archive))
    app.add_handler(CommandHandler("share",   cmd_share))

    # Media handler
    app.add_handler(MessageHandler(
        filters.ChatType.PRIVATE & (
            filters.PHOTO | filters.VIDEO | filters.Document.ALL |
            filters.AUDIO | filters.VOICE | filters.VIDEO_NOTE | filters.ANIMATION
        ),
        handle_media,
    ))

    app.add_handler(CallbackQueryHandler(handle_callback))
    app.add_error_handler(_error_handler)

    from core.state import add_log
    try:
        me = await app.bot.get_me()
        add_log("INFO", f"✅ Bot @{me.username} đang chạy (polling)", "bot")
    except Exception as e:
        add_log("ERROR", f"Bot get_me failed: {e}", "bot")
        raise

    # run_polling không return cho đến khi stop
    await app.run_polling(
        drop_pending_updates=True,
        allowed_updates=["message", "callback_query"],
    )


# ─── Helpers ──────────────────────────────────────────────────────────────────

def _is_admin(user_id: int) -> bool:
    admin_ids = [int(x) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip().isdigit()]
    return user_id in admin_ids


def _record_user(user):
    try:
        from core.db import bot_user_upsert
        bot_user_upsert(user.id, {
            "username":   user.username or "",
            "first_name": user.first_name or "",
            "last_name":  user.last_name or "",
            "language":   user.language_code or "",
            "is_premium": getattr(user, "is_premium", False),
        })
    except Exception:
        pass


async def _force_join_check(update, context, mapping: dict | None = None) -> bool:
    """
    FAIL-CLOSED: nếu không check được → CHẶN + cảnh báo admin.
    mapping=None → dùng global force_join_channel.
    """
    from core.mapping_engine import get_join_channel_for_mapping
    from core.state import add_log

    user = update.effective_user
    if _is_admin(user.id):
        return True

    # Lấy kênh force-join (per-mapping hoặc global)
    if mapping is not None:
        channel = get_join_channel_for_mapping(mapping)
    else:
        from core.db import bot_config_get
        cfg     = (bot_config_get("_all_") or {}).get("cfg") or {}
        channel = cfg.get("force_join_channel") or os.getenv("FORCE_JOIN_CHANNEL", "")

    if not channel:
        return True  # force-join không bật

    # Cache membership: {user_id: (ok, expires_at)}
    cached = _join_cache.get(user.id)
    if cached:
        ok, exp = cached
        if time.time() < exp:
            if not ok:
                _send_join_prompt(update, context, channel, user)
            return ok

    try:
        member = await context.bot.get_chat_member(channel, user.id)
        is_member = any(s in str(member.status).lower()
                        for s in ["member", "admin", "owner", "creator"])
        ttl = 300 if is_member else 60
        _join_cache[user.id] = (is_member, time.time() + ttl)

        if not is_member:
            await _send_join_prompt_async(update, context, channel)
        return is_member

    except Exception as e:
        # FAIL-CLOSED: không check được → CHẶN
        err_msg = str(e)
        add_log("ERROR",
                f"⚠️ FORCE-JOIN: không check được kênh '{channel}': {err_msg}. "
                "CẤU HÌNH SAI? Bot phải là admin trong kênh này.", "bot")
        # Cảnh báo admin qua SSE
        from core.state import add_log
        add_log("WARN",
                f"FORCE-JOIN FAIL-CLOSED: user {user.id} bị chặn vì không check được kênh '{channel}'",
                "bot")
        msg = update.message or (update.callback_query.message if update.callback_query else None)
        if msg:
            await msg.reply_text(
                "⚙️ Hệ thống đang bảo trì. Vui lòng thử lại sau ít phút.",
            )
        return False


# Join cache: {user_id: (is_member, expires_at)}
_join_cache: dict = {}


async def _send_join_prompt_async(update, context, channel: str):
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    link = f"https://t.me/{channel.lstrip('@')}" if channel.startswith("@") else None
    btns = []
    if link:
        btns.append([InlineKeyboardButton("📢 Tham gia kênh", url=link)])
    btns.append([InlineKeyboardButton("✅ Đã tham gia — kiểm tra lại", callback_data=f"check_join:{channel}")])
    msg = update.message or (update.callback_query.message if update.callback_query else None)
    if msg:
        await msg.reply_text(
            "🔒 Bạn cần tham gia kênh để dùng bot.\n"
            "Nhấn *Tham gia kênh* rồi bấm *Kiểm tra lại*.",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(btns),
        )


def _send_join_prompt(update, context, channel, user):
    pass  # sync wrapper — không dùng trong async context


# ─── Command handlers ─────────────────────────────────────────────────────────

async def cmd_start(update, context):
    user = update.effective_user
    _record_user(user)
    if not await _force_join_check(update, context):
        return

    args = context.args
    if args:
        token = args[0]
        # Lưu pending trước khi check force-join
        _pending_tokens[user.id] = token
        if not await _force_join_check(update, context):
            return  # sẽ resume khi user join
        _pending_tokens.pop(user.id, None)
        await _serve_token(update, context, token)
        return

    from core.state import add_log
    add_log("INFO", f"/start: @{user.username or user.id}", "bot")
    await update.message.reply_text(
        f"👋 Xin chào *{user.first_name}*!\n\n"
        "📋 Các lệnh:\n"
        "/today — Xem bài hôm nay\n"
        "/archive — Xem bài đã up theo ngày\n"
        "/share — Tạo link share hôm nay\n"
        "/help — Hướng dẫn\n\n"
        "💡 Gửi ảnh/video/file để tạo link chia sẻ.",
        parse_mode="Markdown",
    )


async def cmd_help(update, context):
    user = update.effective_user
    _record_user(user)
    await update.message.reply_text(
        "📖 *Hướng dẫn*\n\n"
        "*/today* — Nhận bài hôm nay\n"
        "*/archive* — Danh sách 5 ngày gần nhất\n"
        "*/archive DD/MM/YYYY* — Xem ngày cụ thể\n"
        "*/share* — Tạo link share ngày hôm nay\n\n"
        "*Gửi file/ảnh/video* → Bot tạo link tạm để chia sẻ\n\n"
        "📢 Bot tự thông báo khi có bài mới.",
        parse_mode="Markdown",
    )


async def cmd_today(update, context):
    user = update.effective_user
    _record_user(user)
    if not await _force_join_check(update, context):
        return

    import datetime
    today = datetime.date.today().isoformat()
    from core.db import archive_list
    entries = archive_list(date_from=today, date_to=today)

    if not entries:
        await update.message.reply_text(
            f"📅 Hôm nay ({today}) chưa có bài.\n"
            "Bot sẽ thông báo ngay khi có bài mới. 🔔"
        )
        return

    entry = entries[0]
    token = entry.get("share_token") or f"day_{today.replace('-','')}"
    await update.message.reply_text(
        f"📅 *Bài hôm nay — {today}*\n\n"
        f"Nguồn: {entry.get('source','?')}\n"
        f"Số bài: {entry.get('posts', 0)}\n\n"
        f"Token xem: `{token}`\n"
        f"/start {token} — xem lại bất kỳ lúc nào",
        parse_mode="Markdown",
    )


async def cmd_archive(update, context):
    user = update.effective_user
    _record_user(user)
    if not await _force_join_check(update, context):
        return

    from core.db import archive_list
    args = context.args

    if not args:
        entries = archive_list()[:7]
        if not entries:
            await update.message.reply_text("📂 Chưa có bài nào được lưu.")
            return
        lines = ["📂 *Bài đã up gần đây:*\n"]
        for e in entries:
            lines.append(f"• `{e['date']}` — {e.get('source','?')} — {e.get('posts',0)} bài")
        lines.append("\n_Gõ /archive DD/MM/YYYY để xem ngày cụ thể_")
        await update.message.reply_text("\n".join(lines), parse_mode="Markdown")
        return

    import re
    date_str = args[0]
    m = re.match(r"(\d{1,2})[/\-\.](\d{1,2})[/\-\.](\d{2,4})", date_str)
    if m:
        dd, mm, yy = m.groups()
        if len(yy) == 2:
            yy = "20" + yy
        iso = f"{yy}-{mm.zfill(2)}-{dd.zfill(2)}"
    else:
        iso = date_str

    entries = archive_list(date_from=iso, date_to=iso)
    if not entries:
        await update.message.reply_text(f"❌ Không có bài nào cho ngày {date_str}.")
        return

    entry = entries[0]
    token = entry.get("share_token") or f"day_{iso.replace('-','')}"
    await update.message.reply_text(
        f"📂 *Bài ngày {date_str}*\n\n"
        f"Nguồn: {entry.get('source','?')}\n"
        f"Số bài: {entry.get('posts', 0)}\n"
        f"Token: `{token}`",
        parse_mode="Markdown",
    )


async def cmd_share(update, context):
    user = update.effective_user
    _record_user(user)
    if not await _force_join_check(update, context):
        return

    import datetime
    today = datetime.date.today().isoformat()
    code  = f"day_{today.replace('-','')}"
    from core.db import view_code_create
    view_code_create(code, "today", content_ref=today)
    await update.message.reply_text(
        f"🔗 *Link share hôm nay*\n\n"
        f"Mã: `{code}`\n\n"
        f"Gửi mã này vào bot để xem bài hôm nay.",
        parse_mode="Markdown",
    )


# ─── Callback handler ─────────────────────────────────────────────────────────

async def handle_callback(update, context):
    q = update.callback_query
    await q.answer()
    data = q.data or ""
    if data.startswith("check_join"):
        # Xóa cache để force re-check
        user = q.from_user
        _join_cache.pop(user.id, None)
        channel = data.split(":", 1)[1] if ":" in data else ""
        ok = await _force_join_check(update, context)
        if ok:
            # Resume: kiểm tra pending token
            pending = _pending_tokens.pop(user.id, None)
            if pending:
                await _serve_token(update, context, pending)
            else:
                await q.message.edit_text("✅ Đã xác nhận. Gửi /start để bắt đầu.")
        # else: prompt đã gửi lại


# Pending token: user chưa join → join xong → resume
_pending_tokens: dict = {}


# ─── Media handler (file-to-link) ────────────────────────────────────────────

_album_pending: dict = {}
_album_timers: dict  = {}


async def handle_media(update, context):
    user = update.effective_user
    if not update.message:
        return
    _record_user(user)
    if not await _force_join_check(update, context):
        return

    msg      = update.message
    chat_id  = msg.chat_id
    group_id = msg.media_group_id

    if group_id:
        _album_pending.setdefault(chat_id, {}).setdefault(group_id, []).append(msg)
        key = (chat_id, group_id)
        if key in _album_timers:
            _album_timers[key].cancel()
        loop = asyncio.get_event_loop()
        _album_timers[key] = loop.call_later(
            2.0,
            lambda: asyncio.ensure_future(_flush_album(context, chat_id, group_id, user))
        )
    else:
        await _create_file_link(context, [msg], user)


async def _flush_album(context, chat_id, group_id, user):
    msgs = _album_pending.get(chat_id, {}).pop(group_id, [])
    _album_timers.pop((chat_id, group_id), None)
    if msgs:
        await _create_file_link(context, msgs, user)


async def _create_file_link(context, msgs: list, user):
    """
    Tạo file link với content_store.
    Caption: đọc LIVE từ config tại lúc serve (KHÔNG snapshot vào content_item).
    """
    from core.content_store import store_and_link
    from core.state import add_log

    chat_id = msgs[0].chat_id
    msg_ids = [m.message_id for m in msgs]

    # Lưu content_item + tạo token + view_code
    result  = store_and_link(
        item_type  = "file_link",
        chat_id    = str(chat_id),
        msg_ids    = msg_ids,
        caption    = "",  # KHÔNG lưu caption — đọc LIVE tại lúc serve
        bot_alias  = "",
    )
    token    = result["token"]
    view_code = result["view_code"]

    try:
        me   = await context.bot.get_me()
        link = f"https://t.me/{me.username}?start={token}"
    except Exception:
        link = f"?start={token}"

    count = len(msgs)
    label = f"{count} media" if count > 1 else "1 file"
    add_log("INFO", f"File link: @{user.username or user.id} → token={token} view_code={view_code}", "bot")

    await msgs[-1].reply_text(
        f"🔗 *Link {label}:*\n\n"
        f"Deep-link: `{link}`\n"
        f"Mã xem: `{view_code}`\n\n"
        f"_Gõ mã xem vào bot này để xem lại bất cứ lúc nào._",
        parse_mode="Markdown",
    )


def _get_file_ref(msg) -> str:
    for attr in ["photo", "video", "document", "audio", "voice", "video_note", "animation"]:
        obj = getattr(msg, attr, None)
        if obj:
            return obj[-1].file_id if isinstance(obj, list) and obj else getattr(obj, "file_id", "")
    return ""


# ─── Serve token (/start TOKEN) ───────────────────────────────────────────────

async def _serve_token(update, context, token: str):
    """
    Resolve token hoặc mã xem → serve nội dung.
    Caption đọc LIVE từ config tại thời điểm serve.
    """
    from core.content_store import resolve_handle
    from core.db import bot_config_get
    from core.state import add_log

    user = update.effective_user
    add_log("INFO", f"serve token={token} user=@{user.username or user.id}", "bot")

    record = resolve_handle(token)
    if not record:
        await update.message.reply_text(
            f"❌ Token/mã `{token}` không hợp lệ hoặc đã hết hạn.",
            parse_mode="Markdown",
        )
        return

    msg_ids = record.get("msg_ids") or []
    chat_id = record.get("chat_id") or ""
    itype   = record.get("type") or ""

    if not msg_ids:
        await update.message.reply_text("❌ Nội dung không còn khả dụng.")
        return

    # Đọc LIVE caption config
    cfg        = (bot_config_get("_all_") or {}).get("cfg") or {}
    link_cap_on  = bool(cfg.get("fileToLinkCaptionToggle"))
    link_cap_txt = cfg.get("fileToLinkCaptionText") or ""

    # Copy messages từ nguồn (giữ nguyên album + premium emoji)
    try:
        from_chat = int(chat_id) if chat_id and chat_id.lstrip("-").isdigit() else chat_id
        for mid in msg_ids:
            try:
                await context.bot.copy_message(
                    chat_id=update.effective_chat.id,
                    from_chat_id=from_chat,
                    message_id=mid,
                    caption=link_cap_txt if (link_cap_on and link_cap_txt) else None,
                )
            except Exception:
                pass  # Nếu user xóa tin → skip
    except Exception as e:
        await update.message.reply_text(
            "⚠️ Không gửi được nội dung. "
            "Nếu bạn là người đã tạo link: hãy đảm bảo tin nhắn gốc chưa bị xóa.\n"
            f"(_Mẹo: forward/lưu vào Saved Messages để link bền hơn_)",
            parse_mode="Markdown",
        )


# ─── Error handler ────────────────────────────────────────────────────────────

async def _error_handler(update, context):
    from core.state import add_log
    add_log("ERROR", f"Bot error: {str(context.error)[:150]}", "bot")
    logger.error(f"Bot error: {context.error}", exc_info=context.error)
