"""
SQLite database — UpBain Control
Tables:
  channels         — kênh đích (registry)
  mappings         — mapping nguồn → đích với branch ads/noads
  bot_config       — cấu hình từng bot (scope = alias hoặc _all_)
  view_codes       — mã xem (file-to-link / broadcast / archive)
  view_codes_cfg   — cấu hình mã xem theo loại nội dung
  bot_users        — user đã dùng bot
  bot_archives     — metadata bài đã up theo ngày
  bot_file_links   — share link (file-to-link)
  broadcast_runs   — lịch sử broadcast
  topic_progress   — tiến độ up bài theo bot
  forum_config     — cấu hình forum admin chung
  userbot_config   — cấu hình userbot (API ID/Hash/session)
  ads_sources      — nguồn ads
  app_settings     — generic key/value
  forward_logs     — log forward actions
  audit_log        — admin action audit log
  backup_settings  — cấu hình backup
"""

import sqlite3
import os
import json
import time
import datetime
from typing import Any

DB_PATH = os.getenv("DB_PATH", "data/upbain.db")


def get_conn() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db():
    conn = get_conn()
    cur = conn.cursor()
    cur.executescript("""
        -- ─── Auth ────────────────────────────────────────────────────────────
        CREATE TABLE IF NOT EXISTS auth_sessions (
            token      TEXT PRIMARY KEY,
            created_at REAL DEFAULT (unixepoch()),
            expires_at REAL
        );

        -- ─── Content store ───────────────────────────────────────────────────
        -- 1 content_item = 1 nội dung thật (message IDs trong Telegram)
        CREATE TABLE IF NOT EXISTS content_items (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            type         TEXT NOT NULL,      -- today|archive|file_link|broadcast
            chat_id      TEXT,               -- chat_id nơi lưu message
            msg_ids      TEXT NOT NULL,      -- JSON array msg ids
            caption      TEXT,              -- caption gốc (không snapshot)
            mapping_id   TEXT,              -- mapping nguồn (cho today/archive)
            bot_alias    TEXT,              -- bot đã nhận
            created_at   REAL DEFAULT (unixepoch()),
            expires_at   REAL,
            max_views    INTEGER DEFAULT 0,
            view_count   INTEGER DEFAULT 0,
            is_active    INTEGER DEFAULT 1
        );

        -- 1 content_item có 2 tay cầm: deep-link token + mã xem
        CREATE TABLE IF NOT EXISTS access_handles (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            item_id      INTEGER REFERENCES content_items(id),
            handle_type  TEXT NOT NULL,      -- token|view_code
            handle_value TEXT UNIQUE NOT NULL,
            expiry_mode  TEXT DEFAULT 'fixed', -- fixed|live
            expires_at   REAL,
            auto_delete  INTEGER DEFAULT 0,
            created_at   REAL DEFAULT (unixepoch()),
            last_used_at REAL,
            use_count    INTEGER DEFAULT 0,
            is_active    INTEGER DEFAULT 1
        );
        CREATE INDEX IF NOT EXISTS idx_handle_value ON access_handles(handle_value);

        -- Mapping V2 columns added via migration below

        -- ─── Flood engine ────────────────────────────────────────────────────
        CREATE TABLE IF NOT EXISTS flood_history (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            bot_alias  TEXT,
            wait_secs  REAL NOT NULL,
            operation  TEXT,
            created_at REAL DEFAULT (unixepoch())
        );

        CREATE TABLE IF NOT EXISTS flood_profile (
            bot_alias    TEXT PRIMARY KEY,
            base_delay   REAL DEFAULT 1.5,
            last_flood   REAL,
            flood_count  INTEGER DEFAULT 0,
            clean_streak INTEGER DEFAULT 0,
            updated_at   REAL DEFAULT (unixepoch())
        );

        -- ─── Schedule jobs ────────────────────────────────────────────────────
        CREATE TABLE IF NOT EXISTS schedule_jobs (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            enabled         INTEGER DEFAULT 1,
            start_time      TEXT DEFAULT '08:00',
            timezone        TEXT DEFAULT 'Asia/Ho_Chi_Minh',
            interval_type   TEXT DEFAULT 'once',
            last_fired_slot TEXT,
            last_fired_at   REAL,
            next_run_at     REAL,
            created_at      REAL DEFAULT (unixepoch()),
            updated_at      REAL DEFAULT (unixepoch())
        );
        INSERT OR IGNORE INTO schedule_jobs (id) VALUES (1);

        -- ─── Inventory ───────────────────────────────────────────────────────
        CREATE TABLE IF NOT EXISTS inventory (
            mapping_id        TEXT PRIMARY KEY,
            remaining_posts   INTEGER DEFAULT 0,
            remaining_media   INTEGER DEFAULT 0,
            last_batch_posts  INTEGER DEFAULT 0,
            last_batch_media  INTEGER DEFAULT 0,
            updated_at        REAL DEFAULT (unixepoch())
        );

        -- ─── View codes per-function config ──────────────────────────────────
        -- Thay thế view_codes_cfg shared → keyed by function_type
        CREATE TABLE IF NOT EXISTS vcode_config (
            function_type    TEXT PRIMARY KEY,  -- today|archive|file_link|broadcast
            prefix           TEXT DEFAULT 'vnkong',
            suffix_min       INTEGER DEFAULT 4,
            suffix_max       INTEGER DEFAULT 8,
            expiry_minutes   INTEGER DEFAULT 0,
            auto_delete      INTEGER DEFAULT 0,
            delete_after_min INTEGER DEFAULT 0,
            caption_template TEXT DEFAULT '',
            expiry_mode      TEXT DEFAULT 'fixed',
            updated_at       REAL DEFAULT (unixepoch())
        );

        CREATE TABLE IF NOT EXISTS channels (
            id           TEXT PRIMARY KEY,
            chat_id      TEXT,
            title        TEXT,
            username     TEXT,
            alias        TEXT,
            link         TEXT,
            link_addlist TEXT,
            is_ads       INTEGER DEFAULT 1,
            is_dead      INTEGER DEFAULT 0,
            avatar_url   TEXT,
            folder       TEXT,
            meta_json    TEXT,
            created_at   REAL DEFAULT (unixepoch()),
            updated_at   REAL DEFAULT (unixepoch())
        );

        CREATE TABLE IF NOT EXISTS mappings (
            id               TEXT PRIMARY KEY,
            source_raw       TEXT NOT NULL,
            source_title     TEXT,
            dest_main        TEXT NOT NULL,
            dest_extra_json  TEXT DEFAULT '[]',
            branch           TEXT DEFAULT 'ads',
            media_sort       TEXT DEFAULT 'hint',
            pin_mode         TEXT DEFAULT 'latest',
            target_media     INTEGER DEFAULT 0,
            target_posts     INTEGER DEFAULT 0,
            start_link       TEXT,
            final_post_src   TEXT,
            enabled          TEXT DEFAULT 'active',
            bot_tokens_json  TEXT DEFAULT '[]',
            bot_join_channel TEXT,
            created_at       REAL DEFAULT (unixepoch()),
            updated_at       REAL DEFAULT (unixepoch())
        );

        CREATE TABLE IF NOT EXISTS bot_config (
            scope      TEXT PRIMARY KEY,
            cfg_json   TEXT NOT NULL DEFAULT '{}',
            updated_at REAL DEFAULT (unixepoch())
        );

        CREATE TABLE IF NOT EXISTS view_codes (
            code        TEXT PRIMARY KEY,
            type        TEXT DEFAULT 'default',
            content_ref TEXT,
            bot_id      TEXT,
            status      TEXT DEFAULT 'active',
            expires_at  REAL,
            created_at  REAL DEFAULT (unixepoch()),
            accessed_at REAL,
            access_cnt  INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS view_codes_cfg (
            type              TEXT PRIMARY KEY,
            prefix            TEXT DEFAULT '',
            suffix_min        INTEGER DEFAULT 4,
            suffix_max        INTEGER DEFAULT 8,
            expiry_minutes    INTEGER DEFAULT 0,
            delete_after_min  INTEGER DEFAULT 0,
            auto_delete       INTEGER DEFAULT 0,
            caption           TEXT DEFAULT '',
            updated_at        REAL DEFAULT (unixepoch())
        );

        CREATE TABLE IF NOT EXISTS bot_users (
            user_id     INTEGER PRIMARY KEY,
            username    TEXT,
            first_name  TEXT,
            last_name   TEXT,
            language    TEXT,
            is_premium  INTEGER DEFAULT 0,
            bot_alias   TEXT,
            first_seen  REAL DEFAULT (unixepoch()),
            last_seen   REAL DEFAULT (unixepoch()),
            click_cnt   INTEGER DEFAULT 0,
            is_blocked  INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS bot_archives (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            date        TEXT NOT NULL,
            source      TEXT,
            branch      TEXT DEFAULT 'ads',
            posts       INTEGER DEFAULT 0,
            named       INTEGER DEFAULT 0,
            share_token TEXT,
            bot_alias   TEXT,
            meta_json   TEXT,
            created_at  REAL DEFAULT (unixepoch())
        );

        CREATE TABLE IF NOT EXISTS bot_file_links (
            token       TEXT PRIMARY KEY,
            owner_id    INTEGER,
            owner_name  TEXT,
            status      TEXT DEFAULT 'active',
            expires_at  REAL,
            view_cnt    INTEGER DEFAULT 0,
            ads_enabled INTEGER DEFAULT 1,
            caption_txt TEXT,
            file_refs   TEXT,
            bot_alias   TEXT,
            created_at  REAL DEFAULT (unixepoch())
        );

        CREATE TABLE IF NOT EXISTS broadcast_runs (
            id          TEXT PRIMARY KEY,
            scope       TEXT DEFAULT 'all',
            bot_alias   TEXT,
            status      TEXT DEFAULT 'pending',
            total       INTEGER DEFAULT 0,
            sent        INTEGER DEFAULT 0,
            failed      INTEGER DEFAULT 0,
            started_at  REAL,
            ended_at    REAL,
            created_at  REAL DEFAULT (unixepoch())
        );

        CREATE TABLE IF NOT EXISTS topic_progress (
            bot_alias       TEXT PRIMARY KEY,
            current_topic   TEXT,
            next_topic      TEXT,
            posts_done      INTEGER DEFAULT 0,
            cursor_msg_id   INTEGER,
            updated_at      REAL DEFAULT (unixepoch()),
            meta_json       TEXT
        );

        CREATE TABLE IF NOT EXISTS forum_config (
            id              INTEGER PRIMARY KEY CHECK (id=1),
            forum_id        TEXT,
            root_topic      TEXT DEFAULT 'Bot Control Center',
            auto_create     INTEGER DEFAULT 1,
            auto_invite     INTEGER DEFAULT 1,
            updated_at      REAL DEFAULT (unixepoch())
        );

        CREATE TABLE IF NOT EXISTS userbot_config (
            id              INTEGER PRIMARY KEY CHECK (id=1),
            api_id          TEXT,
            api_hash        TEXT,
            phone           TEXT,
            session_path    TEXT DEFAULT 'data/sessions/admin_userbot.session',
            device_model    TEXT DEFAULT 'UpBain Admin',
            app_version     TEXT DEFAULT '1.0',
            stage_chat      TEXT DEFAULT 'me',
            auto_reconnect  INTEGER DEFAULT 1,
            updated_at      REAL DEFAULT (unixepoch())
        );

        CREATE TABLE IF NOT EXISTS ads_sources (
            id          TEXT PRIMARY KEY,
            source_raw  TEXT NOT NULL,
            title       TEXT,
            source_mode TEXT DEFAULT 'all',
            is_global   INTEGER DEFAULT 1,
            updated_at  REAL DEFAULT (unixepoch())
        );

        CREATE TABLE IF NOT EXISTS app_settings (
            key        TEXT PRIMARY KEY,
            value_json TEXT NOT NULL DEFAULT 'null',
            updated_at REAL DEFAULT (unixepoch())
        );

        CREATE TABLE IF NOT EXISTS forward_logs (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            action      TEXT,
            source      TEXT,
            target      TEXT,
            status      TEXT DEFAULT 'ok',
            detail      TEXT,
            bot_alias   TEXT,
            created_at  REAL DEFAULT (unixepoch())
        );

        CREATE TABLE IF NOT EXISTS audit_log (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            actor       TEXT DEFAULT 'admin',
            action      TEXT NOT NULL,
            detail      TEXT,
            created_at  REAL DEFAULT (unixepoch())
        );

        CREATE TABLE IF NOT EXISTS backup_settings (
            id              INTEGER PRIMARY KEY CHECK (id=1),
            hourly_enabled  INTEGER DEFAULT 1,
            hourly_times    TEXT DEFAULT '02:30,14:30',
            after_run       INTEGER DEFAULT 1,
            mode            TEXT DEFAULT 'data',
            updated_at      REAL DEFAULT (unixepoch())
        );

        INSERT OR IGNORE INTO forum_config (id) VALUES (1);
        INSERT OR IGNORE INTO userbot_config (id) VALUES (1);
        INSERT OR IGNORE INTO backup_settings (id) VALUES (1);
    """)

    # Default view_codes_cfg
    for vtype in ("default", "today", "archive", "file_link", "broadcast"):
        cur.execute(
            "INSERT OR IGNORE INTO view_codes_cfg (type) VALUES (?)", (vtype,)
        )

    # Default vcode_config per-function
    for vtype in ("today", "archive", "file_link", "broadcast"):
        cur.execute(
            "INSERT OR IGNORE INTO vcode_config (function_type) VALUES (?)", (vtype,)
        )

    # ── Mapping V2 migrations (ADD COLUMN if not exists) ──────────────────────
    mapping_cols = [r[1] for r in cur.execute("PRAGMA table_info(mappings)").fetchall()]
    for col, ddl in [
        ("topic_id",          "ALTER TABLE mappings ADD COLUMN topic_id TEXT"),
        ("destinations_json", "ALTER TABLE mappings ADD COLUMN destinations_json TEXT DEFAULT '[]'"),
        ("ads_mode",          "ALTER TABLE mappings ADD COLUMN ads_mode TEXT DEFAULT 'ads'"),
        ("cursor_msg_id",     "ALTER TABLE mappings ADD COLUMN cursor_msg_id INTEGER DEFAULT 0"),
        ("rr_index",          "ALTER TABLE mappings ADD COLUMN rr_index INTEGER DEFAULT 0"),
        ("order_index",       "ALTER TABLE mappings ADD COLUMN order_index INTEGER DEFAULT 0"),
        ("final_post_json",   "ALTER TABLE mappings ADD COLUMN final_post_json TEXT"),
    ]:
        if col not in mapping_cols:
            try:
                cur.execute(ddl)
            except Exception:
                pass

    conn.commit()
    conn.close()


# ─── Generic helpers ──────────────────────────────────────────────────────────

def _row_to_dict(row) -> dict:
    if row is None:
        return {}
    d = dict(row)
    for k, v in d.items():
        if isinstance(v, str) and v.startswith(("{", "[", "null", "true", "false")):
            try:
                d[k] = json.loads(v)
            except Exception:
                pass
    return d


def now_ts() -> float:
    return time.time()


# ─── Channels ─────────────────────────────────────────────────────────────────

def channel_list() -> list[dict]:
    conn = get_conn()
    rows = conn.execute("SELECT * FROM channels ORDER BY created_at ASC").fetchall()
    conn.close()
    return [_row_to_dict(r) for r in rows]


def channel_get(cid: str) -> dict | None:
    conn = get_conn()
    row = conn.execute("SELECT * FROM channels WHERE id=?", (cid,)).fetchone()
    conn.close()
    return _row_to_dict(row) if row else None


def channel_upsert(cid: str, data: dict) -> dict:
    conn = get_conn()
    conn.execute("""
        INSERT INTO channels (id, chat_id, title, username, alias, link, link_addlist,
                              is_ads, is_dead, avatar_url, folder, meta_json, updated_at)
        VALUES (:id, :chat_id, :title, :username, :alias, :link, :link_addlist,
                :is_ads, :is_dead, :avatar_url, :folder, :meta_json, :updated_at)
        ON CONFLICT(id) DO UPDATE SET
            chat_id=excluded.chat_id, title=excluded.title, username=excluded.username,
            alias=excluded.alias, link=excluded.link, link_addlist=excluded.link_addlist,
            is_ads=excluded.is_ads, is_dead=excluded.is_dead, avatar_url=excluded.avatar_url,
            folder=excluded.folder, meta_json=excluded.meta_json, updated_at=excluded.updated_at
    """, {
        "id": cid,
        "chat_id": data.get("chat_id") or data.get("chatId") or "",
        "title": data.get("title") or "",
        "username": data.get("username") or "",
        "alias": data.get("alias") or "",
        "link": data.get("link") or data.get("channelLink") or "",
        "link_addlist": data.get("link_addlist") or data.get("linkList") or "",
        "is_ads": int(data.get("is_ads", 1)),
        "is_dead": int(data.get("is_dead", 0)),
        "avatar_url": data.get("avatar_url") or "",
        "folder": data.get("folder") or "",
        "meta_json": json.dumps(data.get("meta") or {}),
        "updated_at": now_ts(),
    })
    conn.commit()
    conn.close()
    return channel_get(cid) or {}


def channel_delete(cid: str) -> bool:
    conn = get_conn()
    conn.execute("DELETE FROM channels WHERE id=?", (cid,))
    conn.commit()
    conn.close()
    return True


# ─── Mappings ─────────────────────────────────────────────────────────────────

def mapping_list() -> list[dict]:
    conn = get_conn()
    rows = conn.execute("SELECT * FROM mappings ORDER BY created_at ASC").fetchall()
    conn.close()
    result = []
    for r in rows:
        d = dict(r)
        d["dest_extra"] = json.loads(d.get("dest_extra_json") or "[]")
        d["bot_tokens"] = json.loads(d.get("bot_tokens_json") or "[]")
        result.append(d)
    return result


def mapping_get(mid: str) -> dict | None:
    conn = get_conn()
    row = conn.execute("SELECT * FROM mappings WHERE id=?", (mid,)).fetchone()
    conn.close()
    if not row:
        return None
    d = dict(row)
    d["dest_extra"] = json.loads(d.get("dest_extra_json") or "[]")
    d["bot_tokens"] = json.loads(d.get("bot_tokens_json") or "[]")
    return d


def mapping_upsert(mid: str, data: dict) -> dict:
    conn = get_conn()
    conn.execute("""
        INSERT INTO mappings
            (id, source_raw, source_title, dest_main, dest_extra_json,
             branch, media_sort, pin_mode, target_media, target_posts,
             start_link, final_post_src, enabled, bot_tokens_json, bot_join_channel, updated_at)
        VALUES (?,?,?,?,?, ?,?,?,?,?, ?,?,?,?,?, ?)
        ON CONFLICT(id) DO UPDATE SET
            source_raw=excluded.source_raw, source_title=excluded.source_title,
            dest_main=excluded.dest_main, dest_extra_json=excluded.dest_extra_json,
            branch=excluded.branch, media_sort=excluded.media_sort,
            pin_mode=excluded.pin_mode, target_media=excluded.target_media,
            target_posts=excluded.target_posts, start_link=excluded.start_link,
            final_post_src=excluded.final_post_src, enabled=excluded.enabled,
            bot_tokens_json=excluded.bot_tokens_json,
            bot_join_channel=excluded.bot_join_channel, updated_at=excluded.updated_at
    """, (
        mid,
        data.get("source_raw") or data.get("topicSource") or "",
        data.get("source_title") or data.get("topicTitle") or "",
        data.get("dest_main") or data.get("channelCmd") or "",
        json.dumps(data.get("dest_extra") or data.get("topicDestinations") or []),
        data.get("branch") or data.get("topicBranch") or "ads",
        data.get("media_sort") or data.get("topicMediaSort") or "hint",
        data.get("pin_mode") or data.get("pinMode") or "latest",
        int(data.get("target_media") or data.get("targetMedia") or 0),
        int(data.get("target_posts") or data.get("targetPosts") or 0),
        data.get("start_link") or data.get("startLink") or "",
        data.get("final_post_src") or data.get("finalPostSource") or "",
        data.get("enabled") or data.get("topicEnabled") or "active",
        json.dumps(data.get("bot_tokens") or data.get("topicBotTokens") or []),
        data.get("bot_join_channel") or data.get("topicBotJoinChannel") or "",
        now_ts(),
    ))
    conn.commit()
    conn.close()
    return mapping_get(mid) or {}


def mapping_delete(mid: str) -> bool:
    conn = get_conn()
    conn.execute("DELETE FROM mappings WHERE id=?", (mid,))
    conn.commit()
    conn.close()
    return True


# ─── Bot Config ───────────────────────────────────────────────────────────────

def bot_config_list() -> list[dict]:
    conn = get_conn()
    rows = conn.execute("SELECT * FROM bot_config").fetchall()
    conn.close()
    result = []
    for r in rows:
        d = dict(r)
        try:
            d["cfg"] = json.loads(d.get("cfg_json") or "{}")
        except Exception:
            d["cfg"] = {}
        result.append(d)
    return result


def bot_config_get(scope: str) -> dict | None:
    conn = get_conn()
    row = conn.execute("SELECT * FROM bot_config WHERE scope=?", (scope,)).fetchone()
    conn.close()
    if not row:
        return None
    d = dict(row)
    try:
        d["cfg"] = json.loads(d.get("cfg_json") or "{}")
    except Exception:
        d["cfg"] = {}
    return d


def bot_config_put(scope: str, cfg: dict) -> dict:
    conn = get_conn()
    conn.execute("""
        INSERT INTO bot_config (scope, cfg_json, updated_at) VALUES (?,?,?)
        ON CONFLICT(scope) DO UPDATE SET cfg_json=excluded.cfg_json, updated_at=excluded.updated_at
    """, (scope, json.dumps(cfg), now_ts()))
    conn.commit()
    conn.close()
    return bot_config_get(scope) or {}


def bot_config_delete(scope: str) -> bool:
    conn = get_conn()
    conn.execute("DELETE FROM bot_config WHERE scope=?", (scope,))
    conn.commit()
    conn.close()
    return True


# ─── View Codes ───────────────────────────────────────────────────────────────

def view_code_list(status: str | None = None) -> list[dict]:
    conn = get_conn()
    if status:
        rows = conn.execute(
            "SELECT * FROM view_codes WHERE status=? ORDER BY created_at DESC", (status,)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM view_codes WHERE status='active' ORDER BY created_at DESC"
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def view_code_get(code: str) -> dict | None:
    conn = get_conn()
    row = conn.execute("SELECT * FROM view_codes WHERE code=?", (code,)).fetchone()
    conn.close()
    return dict(row) if row else None


def view_code_create(code: str, vtype: str, content_ref: str = "",
                     bot_id: str = "", expires_at: float | None = None) -> dict:
    conn = get_conn()
    conn.execute("""
        INSERT OR IGNORE INTO view_codes (code, type, content_ref, bot_id, expires_at)
        VALUES (?,?,?,?,?)
    """, (code, vtype, content_ref, bot_id, expires_at))
    conn.commit()
    conn.close()
    return view_code_get(code) or {}


def view_code_delete(code: str) -> bool:
    conn = get_conn()
    conn.execute("UPDATE view_codes SET status='deleted' WHERE code=?", (code,))
    conn.commit()
    conn.close()
    return True


def view_code_resolve(code: str, bot_id: str | None = None) -> dict | None:
    conn = get_conn()
    row = conn.execute(
        "SELECT * FROM view_codes WHERE code=? AND status='active'", (code,)
    ).fetchone()
    if not row:
        conn.close()
        return None
    d = dict(row)
    if d.get("expires_at") and time.time() > d["expires_at"]:
        conn.execute("UPDATE view_codes SET status='expired' WHERE code=?", (code,))
        conn.commit()
        conn.close()
        return None
    conn.execute("""
        UPDATE view_codes SET access_cnt=access_cnt+1, accessed_at=? WHERE code=?
    """, (now_ts(), code))
    conn.commit()
    conn.close()
    return d


# ─── View Codes Config ────────────────────────────────────────────────────────

def view_codes_cfg_get(vtype: str) -> dict:
    conn = get_conn()
    row = conn.execute(
        "SELECT * FROM view_codes_cfg WHERE type=?", (vtype,)
    ).fetchone()
    conn.close()
    return dict(row) if row else {}


def view_codes_cfg_list() -> list[dict]:
    conn = get_conn()
    rows = conn.execute("SELECT * FROM view_codes_cfg ORDER BY type").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def view_codes_cfg_put(vtype: str, data: dict) -> dict:
    conn = get_conn()
    conn.execute("""
        INSERT INTO view_codes_cfg (type, prefix, suffix_min, suffix_max, expiry_minutes,
                                    delete_after_min, auto_delete, caption, updated_at)
        VALUES (?,?,?,?,?,?,?,?,?)
        ON CONFLICT(type) DO UPDATE SET
            prefix=excluded.prefix, suffix_min=excluded.suffix_min,
            suffix_max=excluded.suffix_max, expiry_minutes=excluded.expiry_minutes,
            delete_after_min=excluded.delete_after_min, auto_delete=excluded.auto_delete,
            caption=excluded.caption, updated_at=excluded.updated_at
    """, (
        vtype,
        data.get("prefix") or "",
        int(data.get("suffix_min") or 4),
        int(data.get("suffix_max") or 8),
        int(data.get("expiry_minutes") or 0),
        int(data.get("delete_after_min") or 0),
        int(bool(data.get("auto_delete"))),
        data.get("caption") or "",
        now_ts(),
    ))
    conn.commit()
    conn.close()
    return view_codes_cfg_get(vtype)


# ─── Bot Users ────────────────────────────────────────────────────────────────

def bot_user_list(bot_alias: str | None = None) -> list[dict]:
    conn = get_conn()
    if bot_alias and bot_alias != "_all_":
        rows = conn.execute(
            "SELECT * FROM bot_users WHERE bot_alias=? ORDER BY last_seen DESC",
            (bot_alias,)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM bot_users ORDER BY last_seen DESC"
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def bot_user_upsert(user_id: int, data: dict) -> dict:
    conn = get_conn()
    conn.execute("""
        INSERT INTO bot_users (user_id, username, first_name, last_name, language,
                               is_premium, bot_alias, last_seen, click_cnt)
        VALUES (?,?,?,?,?,?,?,?,1)
        ON CONFLICT(user_id) DO UPDATE SET
            username=excluded.username, first_name=excluded.first_name,
            last_name=excluded.last_name, language=excluded.language,
            is_premium=excluded.is_premium, bot_alias=excluded.bot_alias,
            last_seen=excluded.last_seen, click_cnt=click_cnt+1
    """, (
        user_id,
        data.get("username") or "",
        data.get("first_name") or "",
        data.get("last_name") or "",
        data.get("language") or "",
        int(bool(data.get("is_premium"))),
        data.get("bot_alias") or "",
        now_ts(),
    ))
    conn.commit()
    conn.close()
    row = conn.execute("SELECT * FROM bot_users WHERE user_id=?", (user_id,)).fetchone()
    conn.close()
    return dict(row) if row else {}


# ─── Bot Archives ─────────────────────────────────────────────────────────────

def archive_list(bot_alias: str | None = None, date_from: str | None = None,
                 date_to: str | None = None, branch: str | None = None) -> list[dict]:
    conn = get_conn()
    conditions = []
    params = []
    if bot_alias:
        conditions.append("bot_alias=?"); params.append(bot_alias)
    if date_from:
        conditions.append("date >= ?"); params.append(date_from)
    if date_to:
        conditions.append("date <= ?"); params.append(date_to)
    if branch:
        conditions.append("branch=?"); params.append(branch)
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    rows = conn.execute(
        f"SELECT * FROM bot_archives {where} ORDER BY date DESC, id DESC",
        params
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def archive_upsert(date: str, source: str, branch: str = "ads", posts: int = 0,
                   named: int = 0, share_token: str = "", bot_alias: str = "") -> dict:
    conn = get_conn()
    conn.execute("""
        INSERT INTO bot_archives (date, source, branch, posts, named, share_token, bot_alias)
        VALUES (?,?,?,?,?,?,?)
    """, (date, source, branch, posts, named, share_token, bot_alias))
    conn.commit()
    row_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    row = conn.execute("SELECT * FROM bot_archives WHERE id=?", (row_id,)).fetchone()
    conn.close()
    return dict(row) if row else {}


# ─── Bot File Links ───────────────────────────────────────────────────────────

def file_link_list(status: str | None = None, search: str | None = None,
                   sort: str = "newest") -> list[dict]:
    conn = get_conn()
    conds, params = [], []
    if status:
        conds.append("status=?"); params.append(status)
    if search:
        conds.append("(owner_name LIKE ? OR token LIKE ?)"); params += [f"%{search}%", f"%{search}%"]
    where = f"WHERE {' AND '.join(conds)}" if conds else ""
    order = {
        "newest": "created_at DESC",
        "oldest": "created_at ASC",
        "most_views": "view_cnt DESC",
    }.get(sort, "created_at DESC")
    rows = conn.execute(
        f"SELECT * FROM bot_file_links {where} ORDER BY {order}", params
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def file_link_create(token: str, owner_id: int = 0, owner_name: str = "",
                     expires_at: float | None = None, bot_alias: str = "",
                     caption_txt: str = "", file_refs: str = "") -> dict:
    conn = get_conn()
    conn.execute("""
        INSERT OR IGNORE INTO bot_file_links
            (token, owner_id, owner_name, expires_at, bot_alias, caption_txt, file_refs)
        VALUES (?,?,?,?,?,?,?)
    """, (token, owner_id, owner_name, expires_at, bot_alias, caption_txt, file_refs))
    conn.commit()
    row = conn.execute("SELECT * FROM bot_file_links WHERE token=?", (token,)).fetchone()
    conn.close()
    return dict(row) if row else {}


def file_link_delete(token: str) -> bool:
    conn = get_conn()
    conn.execute("DELETE FROM bot_file_links WHERE token=?", (token,))
    conn.commit()
    conn.close()
    return True


# ─── Broadcast Runs ───────────────────────────────────────────────────────────

def broadcast_create(run_id: str, scope: str = "all", bot_alias: str = "") -> dict:
    conn = get_conn()
    conn.execute("""
        INSERT OR IGNORE INTO broadcast_runs (id, scope, bot_alias, status, started_at)
        VALUES (?,?,?,'running',?)
    """, (run_id, scope, bot_alias, now_ts()))
    conn.commit()
    row = conn.execute("SELECT * FROM broadcast_runs WHERE id=?", (run_id,)).fetchone()
    conn.close()
    return dict(row) if row else {}


def broadcast_update(run_id: str, status: str, sent: int = 0, failed: int = 0,
                     total: int = 0) -> dict:
    conn = get_conn()
    conn.execute("""
        UPDATE broadcast_runs
        SET status=?, sent=?, failed=?, total=?, ended_at=?
        WHERE id=?
    """, (status, sent, failed, total, now_ts() if status != "running" else None, run_id))
    conn.commit()
    row = conn.execute("SELECT * FROM broadcast_runs WHERE id=?", (run_id,)).fetchone()
    conn.close()
    return dict(row) if row else {}


def broadcast_list(limit: int = 20) -> list[dict]:
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM broadcast_runs ORDER BY created_at DESC LIMIT ?", (limit,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ─── Topic Progress ───────────────────────────────────────────────────────────

def topic_progress_list() -> list[dict]:
    conn = get_conn()
    rows = conn.execute("SELECT * FROM topic_progress ORDER BY updated_at DESC").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def topic_progress_get(bot_alias: str) -> dict | None:
    conn = get_conn()
    row = conn.execute("SELECT * FROM topic_progress WHERE bot_alias=?", (bot_alias,)).fetchone()
    conn.close()
    return dict(row) if row else None


def topic_progress_put(bot_alias: str, data: dict) -> dict:
    conn = get_conn()
    conn.execute("""
        INSERT INTO topic_progress
            (bot_alias, current_topic, next_topic, posts_done, cursor_msg_id, updated_at, meta_json)
        VALUES (?,?,?,?,?,?,?)
        ON CONFLICT(bot_alias) DO UPDATE SET
            current_topic=excluded.current_topic, next_topic=excluded.next_topic,
            posts_done=excluded.posts_done, cursor_msg_id=excluded.cursor_msg_id,
            updated_at=excluded.updated_at, meta_json=excluded.meta_json
    """, (
        bot_alias,
        data.get("current_topic") or "",
        data.get("next_topic") or "",
        int(data.get("posts_done") or 0),
        data.get("cursor_msg_id"),
        now_ts(),
        json.dumps(data.get("meta") or {}),
    ))
    conn.commit()
    conn.close()
    return topic_progress_get(bot_alias) or {}


def topic_progress_delete(bot_alias: str) -> bool:
    conn = get_conn()
    conn.execute("DELETE FROM topic_progress WHERE bot_alias=?", (bot_alias,))
    conn.commit()
    conn.close()
    return True


# ─── Forum Config ─────────────────────────────────────────────────────────────

def forum_config_get() -> dict:
    conn = get_conn()
    row = conn.execute("SELECT * FROM forum_config WHERE id=1").fetchone()
    conn.close()
    return dict(row) if row else {}


def forum_config_put(data: dict) -> dict:
    conn = get_conn()
    conn.execute("""
        UPDATE forum_config SET
            forum_id=?, root_topic=?, auto_create=?, auto_invite=?, updated_at=?
        WHERE id=1
    """, (
        data.get("forum_id") or data.get("adminForumId") or "",
        data.get("root_topic") or data.get("adminRootTopic") or "Bot Control Center",
        int(bool(data.get("auto_create") if "auto_create" in data else data.get("adminAutoCreateTopics", True))),
        int(bool(data.get("auto_invite") if "auto_invite" in data else data.get("adminInviteBots", True))),
        now_ts(),
    ))
    conn.commit()
    conn.close()
    return forum_config_get()


# ─── Userbot Config ───────────────────────────────────────────────────────────

def userbot_config_get() -> dict:
    conn = get_conn()
    row = conn.execute("SELECT * FROM userbot_config WHERE id=1").fetchone()
    conn.close()
    return dict(row) if row else {}


def userbot_config_put(data: dict) -> dict:
    conn = get_conn()
    conn.execute("""
        UPDATE userbot_config SET
            api_id=?, api_hash=?, phone=?, session_path=?,
            device_model=?, app_version=?, stage_chat=?,
            auto_reconnect=?, updated_at=?
        WHERE id=1
    """, (
        data.get("api_id") or "",
        data.get("api_hash") or "",
        data.get("phone") or "",
        data.get("session_path") or "data/sessions/admin_userbot.session",
        data.get("device_model") or "UpBain Admin",
        data.get("app_version") or "1.0",
        data.get("stage_chat") or "me",
        int(bool(data.get("auto_reconnect", True))),
        now_ts(),
    ))
    conn.commit()
    conn.close()
    return userbot_config_get()


# ─── Ads Sources ──────────────────────────────────────────────────────────────

def ads_source_list() -> list[dict]:
    conn = get_conn()
    rows = conn.execute("SELECT * FROM ads_sources ORDER BY updated_at DESC").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def ads_source_upsert(sid: str, data: dict) -> dict:
    conn = get_conn()
    conn.execute("""
        INSERT INTO ads_sources (id, source_raw, title, source_mode, is_global, updated_at)
        VALUES (?,?,?,?,?,?)
        ON CONFLICT(id) DO UPDATE SET
            source_raw=excluded.source_raw, title=excluded.title,
            source_mode=excluded.source_mode, is_global=excluded.is_global,
            updated_at=excluded.updated_at
    """, (
        sid,
        data.get("source_raw") or data.get("adSourceInput") or "",
        data.get("title") or "",
        data.get("source_mode") or "all",
        int(bool(data.get("is_global", True))),
        now_ts(),
    ))
    conn.commit()
    row = conn.execute("SELECT * FROM ads_sources WHERE id=?", (sid,)).fetchone()
    conn.close()
    return dict(row) if row else {}


def ads_source_delete(sid: str) -> bool:
    conn = get_conn()
    conn.execute("DELETE FROM ads_sources WHERE id=?", (sid,))
    conn.commit()
    conn.close()
    return True


# ─── App Settings (generic key/value) ─────────────────────────────────────────

def app_data_list() -> list[dict]:
    conn = get_conn()
    rows = conn.execute("SELECT key, value_json, updated_at FROM app_settings ORDER BY key").fetchall()
    conn.close()
    result = []
    for r in rows:
        try:
            value = json.loads(r["value_json"])
        except Exception:
            value = r["value_json"]
        result.append({"key": r["key"], "value": value, "updated_at": r["updated_at"]})
    return result


def app_data_get(key: str) -> Any:
    conn = get_conn()
    row = conn.execute("SELECT value_json FROM app_settings WHERE key=?", (key,)).fetchone()
    conn.close()
    if not row:
        return None
    try:
        return json.loads(row["value_json"])
    except Exception:
        return row["value_json"]


def app_data_put(key: str, value: Any) -> dict:
    conn = get_conn()
    conn.execute("""
        INSERT INTO app_settings (key, value_json, updated_at) VALUES (?,?,?)
        ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at
    """, (key, json.dumps(value), now_ts()))
    conn.commit()
    conn.close()
    return {"key": key, "value": value}


def app_data_delete(key: str) -> bool:
    conn = get_conn()
    conn.execute("DELETE FROM app_settings WHERE key=?", (key,))
    conn.commit()
    conn.close()
    return True


# ─── Forward Logs ─────────────────────────────────────────────────────────────

def log_forward_action(action: str, source: str = "", target: str = "",
                       status: str = "ok", detail: str = "", bot_alias: str = ""):
    conn = get_conn()
    conn.execute("""
        INSERT INTO forward_logs (action, source, target, status, detail, bot_alias)
        VALUES (?,?,?,?,?,?)
    """, (action, source, target, status, detail, bot_alias))
    conn.commit()
    conn.close()


def forward_logs_list(limit: int = 100, offset: int = 0,
                      action: str | None = None) -> list[dict]:
    conn = get_conn()
    if action:
        rows = conn.execute(
            "SELECT * FROM forward_logs WHERE action=? ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (action, limit, offset)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM forward_logs ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (limit, offset)
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def forward_logs_clear():
    conn = get_conn()
    conn.execute("DELETE FROM forward_logs")
    conn.commit()
    conn.close()


# ─── Audit Log ────────────────────────────────────────────────────────────────

def audit_log_add(action: str, detail: str = "", actor: str = "admin"):
    conn = get_conn()
    conn.execute(
        "INSERT INTO audit_log (actor, action, detail) VALUES (?,?,?)",
        (actor, action, detail)
    )
    conn.commit()
    conn.close()


def audit_log_list(limit: int = 200) -> list[dict]:
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM audit_log ORDER BY created_at DESC LIMIT ?", (limit,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def audit_log_clear():
    conn = get_conn()
    conn.execute("DELETE FROM audit_log")
    conn.commit()
    conn.close()


# ─── Backup Settings ──────────────────────────────────────────────────────────

def backup_settings_get() -> dict:
    conn = get_conn()
    row = conn.execute("SELECT * FROM backup_settings WHERE id=1").fetchone()
    conn.close()
    return dict(row) if row else {}


def backup_settings_put(data: dict) -> dict:
    conn = get_conn()
    conn.execute("""
        UPDATE backup_settings SET
            hourly_enabled=?, hourly_times=?, after_run=?, mode=?, updated_at=?
        WHERE id=1
    """, (
        int(bool(data.get("hourly_enabled", True))),
        data.get("hourly_times") or "02:30,14:30",
        int(bool(data.get("after_run", True))),
        data.get("mode") or "data",
        now_ts(),
    ))
    conn.commit()
    conn.close()
    return backup_settings_get()
