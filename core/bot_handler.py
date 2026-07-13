"""
core/bot_handler.py — Telegram Bot handler (python-telegram-bot)

Handles user-facing commands:
  /start [token]  → serve media nếu có token, hoặc welcome
  /today          → gửi bài hôm nay (từ archive)
  /archive [date] → xem bài đã up theo ngày
  /share          → tạo view code cho ngày hôm nay
  /help           → hướng dẫn

File to link:
  User gửi media → bot gom album → tạo link → trả token
  /start fl_xxxxx → bot gửi lại file đó

Bot quản lý user:
  Ghi nhận user khi start/interact
  Force-join: kiểm tra kênh bắt buộc

Chạy: bot.run_polling() trong thread riêng
"""

import asyncio
import logging
import os
import time
import threading
from typing import Optional

logger = logging.getLogger(__name__)

_bot_app = None
_bot_thread: Optional[threading.Thread] = None


def get_bot_token() -> str:
    from core.db import bot_config_get
    # Lấy từ bot_config scope "_all_" hoặc env
    cfg = bot_config_get("_all_")
    if cfg and cfg.get("cfg", {}).get("bot_token"):
        return cfg["cfg"]["bot_token"]
    return os.getenv("BOT_TOKEN", "")


def is_bot_running() -> bool:
    return _bot_thread is not None and _bot_thread.is_alive()


def start_bot():
    """Khởi động Telegram bot trong thread nền."""
    global _bot_thread
    token = get_bot_token()
    if not token:
        from core.state import add_log
        add_log("WARN", "BOT_TOKEN chưa set — bot Telegram không chạy", "bot")
        return False

    if is_bot_running():
        return True

    def _run():
        asyncio.run(_run_bot(token))

    _bot_thread = threading.Thread(target=_run, daemon=True, name="telegram-bot")
    _bot_thread.start()
    from core.state import add_log
    add_log("INFO", "Telegram bot đã khởi động", "bot")
    return True


def stop_bot():
    """Dừng bot (sẽ dừng sau polling tick tiếp theo)."""
    global _bot_app
    if _bot_app:
        try:
            _bot_app.stop_running()
        except Exception:
            pass


async def _run_bot(token: str):
    """Main async bot runner."""
    from telegram.ext import (
        ApplicationBuilder, CommandHandler, MessageHandler,
        CallbackQueryHandler, filters,
    )
    global _bot_app

    app = ApplicationBuilder().token(token).build()
    _bot_app = app

    app.add_handler(CommandHandler("start",   cmd_start))
    app.add_handler(CommandHandler("help",    cmd_help))
    app.add_handler(CommandHandler("today",   cmd_today))
    app.add_handler(CommandHandler("archive", cmd_archive))
    app.add_handler(CommandHandler("share",   cmd_share))

    # Media handler — user gửi file để tạo link
    app.add_handler(MessageHandler(
        filters.ChatType.PRIVATE & (
            filters.PHOTO | filters.VIDEO | filters.Document.ALL |
            filters.AUDIO | filters.VOICE | filters.VIDEO_NOTE | filters.ANIMATION
        ),
        handle_media,
    ))

    app.add_error_handler(_error_handler)

    logger.info("Bot polling started")
    await app.run_polling(drop_pending_updates=True)


# ─── Helpers ──────────────────────────────────────────────────────────────────

def _is_admin(user_id: int) -> bool:
    admin_ids = [int(x) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip().isdigit()]
    return user_id in admin_ids


async def _force_join_check(update, context) -> bool:
    """Kiểm tra user đã tham gia kênh bắt buộc chưa."""
    from core.db import bot_config_get
    cfg = bot_config_get("_all_") or {}
    channel = (cfg.get("cfg") or {}).get("force_join_channel") or os.getenv("FORCE_JOIN_CHANNEL", "")
    if not channel:
        return True  # không bắt buộc

    user = update.effective_user
    if _is_admin(user.id):
        return True

    try:
        member = await context.bot.get_chat_member(channel, user.id)
        status = str(member.status).lower()
        if any(s in status for s in ["member", "admin", "owner", "creator"]):
            return True
    except Exception:
        return True  # fail-open

    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    link = f"https://t.me/{channel.lstrip('@')}" if channel.startswith("@") else None
    buttons = []
    if link:
        buttons.append([InlineKeyboardButton("📢 Tham gia kênh", url=link)])
    buttons.append([InlineKeyboardButton("✅ Đã tham gia — kiểm tra lại", callback_data="check_join")])

    msg = update.message or (update.callback_query.message if update.callback_query else None)
    if msg:
        await msg.reply_text(
            "🔒 Bạn cần tham gia kênh trước khi dùng bot.\nNhấn nút bên dưới rồi bấm Kiểm tra lại.",
            reply_markup=InlineKeyboardMarkup(buttons),
        )
    return False


def _record_user(user):
    """Ghi nhận user vào DB."""
    try:
        from core.db import bot_user_upsert
        bot_user_upsert(user.id, {
            "username": user.username or "",
            "first_name": user.first_name or "",
            "last_name": user.last_name or "",
            "language": user.language_code or "",
            "is_premium": getattr(user, "is_premium", False),
        })
    except Exception:
        pass


# ─── Command Handlers ─────────────────────────────────────────────────────────

async def cmd_start(update, context):
    """
    /start          → welcome message
    /start TOKEN    → serve media (file-to-link / view code)
    /start fl_xxx   → file link
    /start vc_xxx   → view code
    """
    user = update.effective_user
    _record_user(user)

    if not await _force_join_check(update, context):
        return

    args = context.args
    if args:
        token = args[0]
        await _serve_token(update, context, token)
        return

    from core.state import add_log
    add_log("INFO", f"User /start: @{user.username or user.id}", "bot")

    await update.message.reply_text(
        f"👋 Xin chào {user.first_name}!\n\n"
        "Tôi là bot hỗ trợ xem bài và share media.\n\n"
        "Các lệnh:\n"
        "/today — Xem bài hôm nay\n"
        "/archive — Xem bài đã up\n"
        "/share — Tạo link share ngày hôm nay\n"
        "/help — Hướng dẫn\n\n"
        "💡 Gửi ảnh/video/file cho tôi để tạo link chia sẻ."
    )


async def cmd_help(update, context):
    user = update.effective_user
    _record_user(user)
    await update.message.reply_text(
        "📖 *Hướng dẫn sử dụng*\n\n"
        "*/today* — Nhận bài hôm nay từ bot\n"
        "*/archive [ngày]* — Xem bài đã up (VD: `/archive 13/07/2026`)\n"
        "*/share* — Tạo link share archive ngày hôm nay\n\n"
        "*Gửi file trực tiếp* → Bot tạo link tạm thời để chia sẻ\n\n"
        "_Nội dung có thể hết hạn sau một thời gian._",
        parse_mode="Markdown",
    )


async def cmd_today(update, context):
    """Gửi bài hôm nay từ archive."""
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
            f"📅 Hôm nay ({today}) chưa có bài nào được lưu.\n"
            "Bot sẽ cập nhật sau khi admin up bài."
        )
        return

    entry = entries[0]
    share_token = entry.get("share_token") or f"day_{today.replace('-','')}"

    from core.state import add_log
    add_log("INFO", f"User /today: @{user.username or user.id} → {today}", "bot")

    await update.message.reply_text(
        f"📅 *Bài hôm nay — {today}*\n\n"
        f"Nguồn: {entry.get('source','?')}\n"
        f"Số bài: {entry.get('posts', 0)}\n"
        f"Token: `{share_token}`\n\n"
        f"Gõ `/start {share_token}` để xem lại bất kỳ lúc nào.",
        parse_mode="Markdown",
    )


async def cmd_archive(update, context):
    """Xem bài đã up theo ngày."""
    user = update.effective_user
    _record_user(user)

    if not await _force_join_check(update, context):
        return

    from core.db import archive_list

    args = context.args
    if not args:
        # Hiện 5 ngày gần nhất
        entries = archive_list()[:5]
        if not entries:
            await update.message.reply_text("📂 Chưa có bài nào được lưu.")
            return
        lines = ["📂 *Kho bài đã up:*\n"]
        for e in entries:
            lines.append(f"• {e['date']} — {e.get('source','?')} — {e.get('posts',0)} bài")
        lines.append(f"\nGõ `/archive DD/MM/YYYY` để xem ngày cụ thể.")
        await update.message.reply_text("\n".join(lines), parse_mode="Markdown")
        return

    # Parse date
    date_str = args[0]
    import re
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
    share_token = entry.get("share_token") or f"day_{iso.replace('-','')}"
    await update.message.reply_text(
        f"📂 *Bài ngày {date_str}*\n\n"
        f"Nguồn: {entry.get('source','?')}\n"
        f"Số bài: {entry.get('posts', 0)}\n"
        f"Token xem: `{share_token}`",
        parse_mode="Markdown",
    )


async def cmd_share(update, context):
    """Tạo view code cho ngày hôm nay."""
    user = update.effective_user
    _record_user(user)

    if not await _force_join_check(update, context):
        return

    import datetime
    today = datetime.date.today().isoformat()
    code  = f"day_{today.replace('-','')}"

    from core.db import view_code_create
    view_code_create(code, "today", content_ref=today, expires_at=None)

    await update.message.reply_text(
        f"🔗 *Link share hôm nay ({today})*\n\n"
        f"Mã xem: `{code}`\n"
        f"Gửi mã này vào bất kỳ bot nào trong hệ thống để xem bài.",
        parse_mode="Markdown",
    )


# ─── Media handler (file to link) ────────────────────────────────────────────

_album_pending: dict = {}  # chat_id: {group_id: [Message]}
_album_timers: dict  = {}  # chat_id: {group_id: asyncio.Handle}


async def handle_media(update, context):
    """Nhận media → gom album → tạo file link."""
    user = update.effective_user
    if not update.message:
        return

    _record_user(user)

    if not await _force_join_check(update, context):
        return

    msg = update.message
    chat_id   = msg.chat_id
    group_id  = msg.media_group_id

    if group_id:
        # Album — gom lại rồi flush sau 2s
        if chat_id not in _album_pending:
            _album_pending[chat_id] = {}
        if group_id not in _album_pending[chat_id]:
            _album_pending[chat_id][group_id] = []
        _album_pending[chat_id][group_id].append(msg)

        # Cancel timer cũ
        key = (chat_id, group_id)
        if key in _album_timers:
            _album_timers[key].cancel()

        # Đặt timer flush sau 2s
        loop = asyncio.get_event_loop()
        handle = loop.call_later(2.0, lambda: asyncio.ensure_future(
            _flush_album(context, chat_id, group_id, user)
        ))
        _album_timers[key] = handle
    else:
        # Single media
        await _create_single_link(context, msg, user)


async def _flush_album(context, chat_id: int, group_id: str, user):
    """Flush album sau khi gom đủ."""
    msgs = _album_pending.get(chat_id, {}).pop(group_id, [])
    key  = (chat_id, group_id)
    _album_timers.pop(key, None)
    if not msgs:
        return
    await _create_album_link(context, msgs, user)


async def _create_single_link(context, msg, user):
    """Tạo link cho 1 media đơn."""
    import uuid
    from core.db import file_link_create
    from core.db import bot_config_get
    from core.state import add_log

    cfg = (bot_config_get("_all_") or {}).get("cfg") or {}
    expiry_min = int(cfg.get("fileToLinkAutoDeleteMinutes") or 60)
    expires_at = time.time() + expiry_min * 60 if expiry_min > 0 else None

    token = f"fl_{uuid.uuid4().hex[:8]}"
    file_ref = _get_file_ref(msg)

    file_link_create(
        token=token,
        owner_id=user.id,
        owner_name=user.username or user.first_name or str(user.id),
        expires_at=expires_at,
        bot_alias="",
        caption_txt="",
        file_refs=file_ref,
    )

    bot_username = (await context.bot.get_me()).username
    link = f"https://t.me/{bot_username}?start={token}"

    add_log("INFO", f"File link: @{user.username or user.id} → {token}", "bot")

    await msg.reply_text(
        f"🔗 *Link chia sẻ của bạn:*\n\n`{link}`\n\n"
        + (f"⏱ Hết hạn sau {expiry_min} phút." if expiry_min else ""),
        parse_mode="Markdown",
    )


async def _create_album_link(context, msgs: list, user):
    """Tạo link cho album."""
    import uuid
    from core.db import file_link_create
    from core.db import bot_config_get
    from core.state import add_log

    cfg = (bot_config_get("_all_") or {}).get("cfg") or {}
    expiry_min = int(cfg.get("fileToLinkAutoDeleteMinutes") or 60)
    expires_at = time.time() + expiry_min * 60 if expiry_min > 0 else None

    token    = f"fl_{uuid.uuid4().hex[:8]}"
    file_refs = ",".join(_get_file_ref(m) for m in msgs if _get_file_ref(m))

    file_link_create(
        token=token,
        owner_id=user.id,
        owner_name=user.username or user.first_name or str(user.id),
        expires_at=expires_at,
        bot_alias="",
        caption_txt="",
        file_refs=file_refs,
    )

    bot_username = (await context.bot.get_me()).username
    link = f"https://t.me/{bot_username}?start={token}"

    add_log("INFO", f"Album link: @{user.username or user.id} → {token} ({len(msgs)} media)", "bot")

    await msgs[-1].reply_text(
        f"🔗 *Link album {len(msgs)} media:*\n\n`{link}`\n\n"
        + (f"⏱ Hết hạn sau {expiry_min} phút." if expiry_min else ""),
        parse_mode="Markdown",
    )


def _get_file_ref(msg) -> str:
    """Lấy file_id từ message."""
    for attr in ["photo", "video", "document", "audio", "voice", "video_note", "animation"]:
        obj = getattr(msg, attr, None)
        if obj:
            if isinstance(obj, list):
                return obj[-1].file_id if obj else ""
            return getattr(obj, "file_id", "")
    return ""


# ─── Serve token ──────────────────────────────────────────────────────────────

async def _serve_token(update, context, token: str):
    """Serve media khi user click /start TOKEN."""
    from core.db import file_link_list, view_code_resolve, archive_list
    from core.state import add_log

    user = update.effective_user
    add_log("INFO", f"Serve token: {token} → @{user.username or user.id}", "bot")

    # 1. File link (fl_xxx)
    if token.startswith("fl_"):
        links = file_link_list()
        link = next((l for l in links if l["token"] == token), None)
        if not link:
            await update.message.reply_text("❌ Link không tồn tại hoặc đã hết hạn.")
            return
        if link.get("expires_at") and time.time() > link["expires_at"]:
            await update.message.reply_text("⏱ Link này đã hết hạn.")
            return
        file_refs = (link.get("file_refs") or "").split(",")
        if not file_refs or not file_refs[0]:
            await update.message.reply_text("❌ File không còn khả dụng.")
            return
        for file_ref in file_refs:
            if file_ref:
                try:
                    await context.bot.copy_message(
                        chat_id=update.effective_chat.id,
                        from_chat_id=link["owner_id"],
                        message_id=int(file_ref) if file_ref.isdigit() else None,
                    )
                except Exception:
                    # Fallback: send file_id trực tiếp
                    try:
                        await context.bot.send_document(
                            chat_id=update.effective_chat.id,
                            document=file_ref,
                        )
                    except Exception as e:
                        await update.message.reply_text(f"❌ Không gửi được file: {e}")
        return

    # 2. View code (day_xxx)
    if token.startswith("day_"):
        date_part = token[4:]  # YYYYMMDD
        if len(date_part) == 8:
            iso = f"{date_part[:4]}-{date_part[4:6]}-{date_part[6:]}"
            entries = archive_list(date_from=iso, date_to=iso)
            if entries:
                entry = entries[0]
                await update.message.reply_text(
                    f"📅 *Bài ngày {iso}*\n\n"
                    f"Nguồn: {entry.get('source','?')}\n"
                    f"Số bài: {entry.get('posts', 0)}\n"
                    f"Nhánh: {entry.get('branch', '?')}",
                    parse_mode="Markdown",
                )
                return

    # 3. Generic view code
    record = view_code_resolve(token)
    if record:
        await update.message.reply_text(
            f"✅ Mã `{token}` hợp lệ.\nNội dung: {record.get('content_ref', '?')}",
            parse_mode="Markdown",
        )
        return

    await update.message.reply_text(
        f"❌ Token `{token}` không hợp lệ hoặc đã hết hạn.",
        parse_mode="Markdown",
    )


# ─── Error handler ────────────────────────────────────────────────────────────

async def _error_handler(update, context):
    from core.state import add_log
    err = str(context.error)
    add_log("ERROR", f"Bot error: {err[:200]}", "bot")
    logger.error(f"Bot error: {context.error}", exc_info=context.error)
