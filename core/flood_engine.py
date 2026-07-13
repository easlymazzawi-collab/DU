"""
core/flood_engine.py — Flood engine tự học

Cải thiện so với v30:
  - 1 TokenBucket DUY NHẤT dùng chung cho toàn bộ (v30 tạo per-channel → không ép thật)
  - flood_history: ghi lại mỗi lần FloodWait
  - flood_profile: học delay thích nghi từ lịch sử
    * Dính flood → nâng base_delay
    * Sạch nhiều lượt → hạ dần về nền
  - Delay có thể cấu hình: min_delay + max_delay (chỉnh được trên web)

Config (lấy từ app_settings["flood_config"]):
  {
    "base_delay": 1.5,      # delay nền (s)
    "max_delay": 30.0,      # delay tối đa sau flood
    "learn_rate": 0.3,      # tốc độ nâng khi flood
    "decay_rate": 0.1,      # tốc độ giảm khi sạch
    "clean_streak_goal": 10 # số lượt sạch cần để giảm delay
  }
"""

import asyncio
import time
import logging
from typing import Optional

logger = logging.getLogger(__name__)

# ─── Global shared TokenBucket (1 DUY NHẤT) ──────────────────────────────────

_global_bucket: Optional["TokenBucket"] = None
_flood_gate   = asyncio.Lock()
_flood_until  = 0.0


class TokenBucket:
    def __init__(self, rate: float, capacity: float):
        self.rate     = rate
        self.capacity = capacity
        self.tokens   = capacity
        self.last     = time.monotonic()
        self._lock    = asyncio.Lock()

    async def acquire(self, n: float = 1.0):
        async with self._lock:
            now     = time.monotonic()
            elapsed = now - self.last
            self.tokens = min(self.capacity, self.tokens + elapsed * self.rate)
            self.last   = now
            if self.tokens >= n:
                self.tokens -= n
                return
            need = n - self.tokens
            wait = need / self.rate
            self.tokens = 0
            self.last   = now + wait
        await asyncio.sleep(wait)


def get_global_bucket() -> TokenBucket:
    global _global_bucket
    if _global_bucket is None:
        cfg = _load_flood_config()
        rate = cfg.get("rate", 10.0)
        burst = cfg.get("burst", 15.0)
        _global_bucket = TokenBucket(rate, burst)
    return _global_bucket


# ─── Flood wait globally ──────────────────────────────────────────────────────

async def flood_wait_globally(seconds: float, source: str = "", bot_alias: str = ""):
    """
    Global flood gate — tất cả coroutine xếp hàng chờ chung.
    Ghi flood_history → cập nhật flood_profile.
    """
    global _flood_until
    async with _flood_gate:
        now       = time.monotonic()
        remaining = _flood_until - now
        if remaining > 0:
            from core.state import add_log
            add_log("WARN", f"[{source}] flood gate chờ {remaining:.0f}s (xếp hàng)", "flood")
            await asyncio.sleep(remaining)
            return
        _flood_until = time.monotonic() + seconds
        from core.state import add_log
        add_log("WARN", f"[{source}] FloodWait toàn cục {seconds:.0f}s", "flood")
        await asyncio.sleep(seconds)
        _flood_until = 0.0

    # Ghi lịch sử + cập nhật profile (ngoài lock để không block)
    try:
        _record_flood(bot_alias or "userbot", seconds, source)
        _update_profile_on_flood(bot_alias or "userbot", seconds)
    except Exception:
        pass


async def acquire_rate_limit():
    """Acquire 1 token từ bucket global trước mỗi request."""
    bucket = get_global_bucket()
    await bucket.acquire(1)

    # Flood gate check
    global _flood_until
    while True:
        remain = _flood_until - time.monotonic()
        if remain <= 0:
            break
        await asyncio.sleep(remain)


def record_clean(bot_alias: str = "userbot"):
    """Ghi nhận 1 lượt chạy sạch (không flood) → giảm delay theo thời gian."""
    try:
        _update_profile_on_clean(bot_alias)
    except Exception:
        pass


# ─── Adaptive delay ───────────────────────────────────────────────────────────

def get_adaptive_delay(bot_alias: str = "userbot") -> float:
    """Lấy base_delay hiện tại (đã học từ flood_profile)."""
    try:
        from core.db import get_conn
        conn = get_conn()
        row  = conn.execute(
            "SELECT base_delay FROM flood_profile WHERE bot_alias=?", (bot_alias,)
        ).fetchone()
        conn.close()
        if row:
            return float(row["base_delay"])
    except Exception:
        pass
    return _load_flood_config().get("base_delay", 1.5)


def _record_flood(bot_alias: str, wait_secs: float, operation: str = ""):
    """Ghi 1 FloodWait vào flood_history."""
    try:
        from core.db import get_conn
        conn = get_conn()
        conn.execute("""
            INSERT INTO flood_history (bot_alias, wait_secs, operation) VALUES (?,?,?)
        """, (bot_alias, wait_secs, operation))
        conn.commit()
        conn.close()
    except Exception:
        pass


def _update_profile_on_flood(bot_alias: str, wait_secs: float):
    """Sau mỗi flood: nâng base_delay."""
    cfg        = _load_flood_config()
    learn_rate = float(cfg.get("learn_rate", 0.3))
    max_delay  = float(cfg.get("max_delay", 30.0))

    try:
        from core.db import get_conn, now_ts
        conn = get_conn()
        conn.execute("""
            INSERT INTO flood_profile (bot_alias, base_delay, last_flood, flood_count, clean_streak, updated_at)
            VALUES (?, ?, ?, 1, 0, ?)
            ON CONFLICT(bot_alias) DO UPDATE SET
                base_delay = MIN(?, base_delay + ? * ?),
                last_flood = excluded.last_flood,
                flood_count = flood_count + 1,
                clean_streak = 0,
                updated_at = excluded.updated_at
        """, (
            bot_alias, min(max_delay, 1.5 + learn_rate * wait_secs),
            now_ts(), now_ts(),
            max_delay, learn_rate, wait_secs,
        ))
        conn.commit()
        conn.close()
    except Exception:
        pass


def _update_profile_on_clean(bot_alias: str):
    """Sau lượt sạch: tăng streak, đủ streak → hạ base_delay."""
    cfg        = _load_flood_config()
    decay_rate = float(cfg.get("decay_rate", 0.1))
    min_delay  = float(cfg.get("base_delay", 1.5))
    goal       = int(cfg.get("clean_streak_goal", 10))

    try:
        from core.db import get_conn, now_ts
        conn = get_conn()
        conn.execute("""
            INSERT INTO flood_profile (bot_alias, base_delay, clean_streak, updated_at)
            VALUES (?, ?, 1, ?)
            ON CONFLICT(bot_alias) DO UPDATE SET
                base_delay = CASE
                    WHEN clean_streak + 1 >= ?
                    THEN MAX(?, base_delay - ?)
                    ELSE base_delay
                END,
                clean_streak = CASE
                    WHEN clean_streak + 1 >= ? THEN 0
                    ELSE clean_streak + 1
                END,
                updated_at = excluded.updated_at
        """, (bot_alias, min_delay, now_ts(), goal, min_delay, decay_rate, goal))
        conn.commit()
        conn.close()
    except Exception:
        pass


def get_flood_stats(bot_alias: str = "userbot", days: int = 7) -> dict:
    """Thống kê flood trong N ngày gần đây."""
    try:
        from core.db import get_conn
        conn  = get_conn()
        since = time.time() - days * 86400
        rows  = conn.execute("""
            SELECT COUNT(*) as cnt, SUM(wait_secs) as total_wait, MAX(wait_secs) as max_wait
            FROM flood_history WHERE bot_alias=? AND created_at >= ?
        """, (bot_alias, since)).fetchone()
        profile = conn.execute(
            "SELECT * FROM flood_profile WHERE bot_alias=?", (bot_alias,)
        ).fetchone()
        conn.close()
        return {
            "flood_count":   int(rows["cnt"] or 0),
            "total_wait_s":  float(rows["total_wait"] or 0),
            "max_wait_s":    float(rows["max_wait"] or 0),
            "current_delay": float(profile["base_delay"] if profile else 1.5),
            "clean_streak":  int(profile["clean_streak"] if profile else 0),
        }
    except Exception:
        return {}


# ─── Config ───────────────────────────────────────────────────────────────────

def _load_flood_config() -> dict:
    try:
        from core.db import app_data_get
        cfg = app_data_get("flood_config") or {}
        return cfg
    except Exception:
        return {}
