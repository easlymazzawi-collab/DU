"""
core/content_store.py — Kho nội dung dùng chung

1 content_item = 1 nội dung thật (message IDs trong Telegram chat user↔bot)
  - type: today|archive|file_link|broadcast
  - chat_id: chat_id nơi lưu messages (với file_link = chat user↔bot)
  - msg_ids: JSON array message IDs

1 nội dung có 2 tay cầm:
  - token (deep-link): t.me/bot?start=TOKEN → handle_type="token"
  - mã xem (view_code): gõ vào bot → handle_type="view_code"

Cả 2 tay cầm trỏ về cùng content_item → dùng chung resolver.

NGUYÊN TẮC:
  - caption đọc LIVE từ config tại thời điểm serve (không snapshot)
  - token unique với retry khi trùng
  - view_count tăng nguyên tử (1 SQL UPDATE)
  - expiry check tích hợp trong resolve
"""

import json
import random
import secrets
import string
import time
from typing import Optional

from core.db import get_conn, now_ts


# ─── Mã xem per-function config ───────────────────────────────────────────────

PREFIX_DEFAULTS = {
    "today":     "vnkong",
    "archive":   "vnkong",
    "file_link": "vnkong",
    "broadcast": "vnkong",
}

_DEFAULT_CFG = {
    "prefix": "vnkong", "suffix_min": 4, "suffix_max": 8,
    "expiry_minutes": 0, "auto_delete": 0, "delete_after_min": 0,
    "caption_template": "", "expiry_mode": "fixed",
}


def get_vcode_config(function_type: str) -> dict:
    """Đọc cấu hình mã xem cho loại nội dung, fallback về default."""
    conn = get_conn()
    row  = conn.execute(
        "SELECT * FROM vcode_config WHERE function_type=?", (function_type,)
    ).fetchone()
    conn.close()
    if row:
        d = dict(row)
        d.setdefault("prefix", PREFIX_DEFAULTS.get(function_type, "vnkong"))
        return d
    return {**_DEFAULT_CFG, "function_type": function_type,
            "prefix": PREFIX_DEFAULTS.get(function_type, "vnkong")}


def save_vcode_config(function_type: str, data: dict) -> dict:
    conn = get_conn()
    conn.execute("""
        INSERT INTO vcode_config (function_type, prefix, suffix_min, suffix_max,
            expiry_minutes, auto_delete, delete_after_min, caption_template,
            expiry_mode, updated_at)
        VALUES (?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(function_type) DO UPDATE SET
            prefix=excluded.prefix, suffix_min=excluded.suffix_min,
            suffix_max=excluded.suffix_max, expiry_minutes=excluded.expiry_minutes,
            auto_delete=excluded.auto_delete, delete_after_min=excluded.delete_after_min,
            caption_template=excluded.caption_template, expiry_mode=excluded.expiry_mode,
            updated_at=excluded.updated_at
    """, (
        function_type,
        data.get("prefix") or PREFIX_DEFAULTS.get(function_type, "vnkong"),
        int(data.get("suffix_min") or 4),
        int(data.get("suffix_max") or 8),
        int(data.get("expiry_minutes") or 0),
        int(bool(data.get("auto_delete"))),
        int(data.get("delete_after_min") or 0),
        data.get("caption_template") or "",
        data.get("expiry_mode") or "fixed",
        now_ts(),
    ))
    conn.commit()
    conn.close()
    return get_vcode_config(function_type)


# ─── Content items ─────────────────────────────────────────────────────────────

def create_content_item(
    item_type: str,
    chat_id: str,
    msg_ids: list[int],
    caption: str = "",
    mapping_id: str = "",
    bot_alias: str = "",
    expires_at: Optional[float] = None,
    max_views: int = 0,
) -> dict:
    """Tạo 1 content item, trả về dict với id."""
    conn = get_conn()
    conn.execute("""
        INSERT INTO content_items
            (type, chat_id, msg_ids, caption, mapping_id, bot_alias, expires_at, max_views)
        VALUES (?,?,?,?,?,?,?,?)
    """, (
        item_type, str(chat_id), json.dumps(msg_ids),
        caption, mapping_id, bot_alias, expires_at, max_views,
    ))
    conn.commit()
    row = conn.execute("SELECT last_insert_rowid()").fetchone()
    item_id = row[0]
    item = conn.execute("SELECT * FROM content_items WHERE id=?", (item_id,)).fetchone()
    conn.close()
    return _item_to_dict(item) if item else {}


def get_content_item(item_id: int) -> Optional[dict]:
    conn = get_conn()
    row  = conn.execute(
        "SELECT * FROM content_items WHERE id=? AND is_active=1", (item_id,)
    ).fetchone()
    conn.close()
    return _item_to_dict(row) if row else None


def _item_to_dict(row) -> dict:
    if not row:
        return {}
    d = dict(row)
    try:
        d["msg_ids"] = json.loads(d.get("msg_ids") or "[]")
    except Exception:
        d["msg_ids"] = []
    return d


# ─── Access handles ────────────────────────────────────────────────────────────

def _gen_view_code(cfg: dict) -> str:
    prefix = cfg.get("prefix") or "vnkong"
    s_min  = int(cfg.get("suffix_min") or 4)
    s_max  = int(cfg.get("suffix_max") or 8)
    chars  = string.ascii_lowercase + string.digits
    suffix = "".join(random.choices(chars, k=random.randint(s_min, s_max)))
    return f"{prefix}{suffix}"


def _gen_token() -> str:
    return secrets.token_urlsafe(8)


def _handle_exists(value: str) -> bool:
    conn = get_conn()
    row  = conn.execute(
        "SELECT 1 FROM access_handles WHERE handle_value=?", (value,)
    ).fetchone()
    conn.close()
    return row is not None


def create_handles_for_item(
    item_id: int,
    function_type: str,
) -> dict:
    """Tạo token + view_code cho 1 content_item. Retry nếu trùng."""
    cfg        = get_vcode_config(function_type)
    expiry_min = int(cfg.get("expiry_minutes") or 0)
    expires_at = time.time() + expiry_min * 60 if expiry_min > 0 else None

    # Tạo token (deep-link)
    for _ in range(10):
        token = _gen_token()
        if not _handle_exists(token):
            break

    # Tạo view_code
    for _ in range(10):
        vcode = _gen_view_code(cfg)
        if not _handle_exists(vcode):
            break

    conn = get_conn()
    conn.execute("""
        INSERT INTO access_handles (item_id, handle_type, handle_value, expiry_mode, expires_at, auto_delete)
        VALUES (?,?,?,?,?,?)
    """, (item_id, "token", token, cfg.get("expiry_mode", "fixed"), expires_at, int(bool(cfg.get("auto_delete")))))
    conn.execute("""
        INSERT INTO access_handles (item_id, handle_type, handle_value, expiry_mode, expires_at, auto_delete)
        VALUES (?,?,?,?,?,?)
    """, (item_id, "view_code", vcode, cfg.get("expiry_mode", "fixed"), expires_at, int(bool(cfg.get("auto_delete")))))
    conn.commit()
    conn.close()
    return {"token": token, "view_code": vcode, "item_id": item_id}


# ─── Resolver ─────────────────────────────────────────────────────────────────

def resolve_handle(value: str) -> Optional[dict]:
    """
    Tìm content từ token hoặc mã xem.
    Kiểm tra hạn + tăng use_count nguyên tử.
    Trả về {item, handle} hoặc None nếu không hợp lệ.
    """
    conn = get_conn()
    row  = conn.execute("""
        SELECT h.*, ci.type, ci.chat_id, ci.msg_ids, ci.caption,
               ci.mapping_id, ci.bot_alias, ci.expires_at AS item_expires_at,
               ci.max_views, ci.view_count, ci.is_active AS item_active
        FROM access_handles h
        JOIN content_items ci ON h.item_id = ci.id
        WHERE h.handle_value=? AND h.is_active=1 AND ci.is_active=1
    """, (value,)).fetchone()
    conn.close()

    if not row:
        return None

    d = dict(row)

    # Kiểm tra hạn handle
    exp_h = d.get("expires_at")
    if exp_h and time.time() > exp_h:
        _deactivate_handle(value)
        return None

    # Kiểm tra hạn content item
    exp_i = d.get("item_expires_at")
    if exp_i and time.time() > exp_i:
        return None

    # Kiểm tra max_views nguyên tử
    max_v = int(d.get("max_views") or 0)
    if max_v > 0:
        conn2 = get_conn()
        updated = conn2.execute("""
            UPDATE content_items
            SET view_count = view_count + 1
            WHERE id=? AND (max_views=0 OR view_count < max_views)
        """, (d["item_id"],)).rowcount
        conn2.commit()
        # Cập nhật use_count handle
        conn2.execute("""
            UPDATE access_handles SET use_count=use_count+1, last_used_at=? WHERE handle_value=?
        """, (now_ts(), value))
        conn2.commit()
        conn2.close()
        if updated == 0:
            return None  # đã đạt giới hạn
    else:
        conn2 = get_conn()
        conn2.execute("""
            UPDATE access_handles SET use_count=use_count+1, last_used_at=? WHERE handle_value=?
        """, (now_ts(), value))
        conn2.execute("UPDATE content_items SET view_count=view_count+1 WHERE id=?", (d["item_id"],))
        conn2.commit()
        conn2.close()

    # Parse msg_ids
    try:
        d["msg_ids"] = json.loads(d.get("msg_ids") or "[]")
    except Exception:
        d["msg_ids"] = []

    return d


def _deactivate_handle(value: str):
    conn = get_conn()
    conn.execute("UPDATE access_handles SET is_active=0 WHERE handle_value=?", (value,))
    conn.commit()
    conn.close()


def get_handles_for_item(item_id: int) -> list[dict]:
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM access_handles WHERE item_id=? AND is_active=1", (item_id,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def delete_handle(value: str):
    conn = get_conn()
    conn.execute("UPDATE access_handles SET is_active=0 WHERE handle_value=?", (value,))
    conn.commit()
    conn.close()


# ─── Convenience: create item + handles in 1 call ─────────────────────────────

def store_and_link(
    item_type: str,
    chat_id: str,
    msg_ids: list[int],
    caption: str = "",
    mapping_id: str = "",
    bot_alias: str = "",
) -> dict:
    """
    Tạo content_item + 2 access_handles (token + view_code).
    Trả về {item, token, view_code}.
    """
    item    = create_content_item(item_type, chat_id, msg_ids, caption, mapping_id, bot_alias)
    handles = create_handles_for_item(item["id"], item_type)
    return {"item": item, "token": handles["token"], "view_code": handles["view_code"]}
