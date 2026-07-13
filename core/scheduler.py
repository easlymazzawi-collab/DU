"""
core/scheduler.py — Lịch up bài hàng ngày (cron job)

Bot và scheduler hoàn toàn độc lập:
  - Bot: chạy 24/7 từ lúc server start, luôn nhận lệnh user
  - Scheduler: đến giờ cài đặt → up bài → bot thông báo → tiếp tục chờ

Flow:
  1. Server start → start_scheduler()
  2. Loop 30s kiểm tra giờ trong schedule_config
  3. Đến giờ → run_full_cycle() (forward + ads cuối)
  4. Sau khi xong → bot broadcast "Bài mới đã lên"
  5. Tiếp tục chờ lượt tiếp theo

schedule_config (lưu trong app_data["schedule_config"]):
  {
    "enabled": true,
    "start_time": "08:00",       # HH:MM
    "timezone": "Asia/Ho_Chi_Minh",
    "interval": "once",          # once | every_6h | every_3h | every_hour
    "stop_if_no_media": true
  }
"""

import asyncio
import threading
import time
import logging
import datetime
from typing import Optional

logger = logging.getLogger(__name__)

_scheduler_thread: Optional[threading.Thread] = None
_last_run_key: str = ""          # tránh chạy 2 lần trong cùng window


def start_scheduler():
    """Khởi động scheduler — gọi 1 lần khi server start."""
    global _scheduler_thread
    if _scheduler_thread and _scheduler_thread.is_alive():
        return
    _scheduler_thread = threading.Thread(
        target=_scheduler_loop, daemon=True, name="scheduler"
    )
    _scheduler_thread.start()
    from core.state import add_log
    add_log("INFO", "⏰ Scheduler khởi động", "scheduler")


def _scheduler_loop():
    """Kiểm tra lịch mỗi 30s (đủ chính xác, không drifting)."""
    while True:
        try:
            _tick()
        except Exception as e:
            logger.error(f"Scheduler tick error: {e}")
        time.sleep(30)


def _tick():
    """Kiểm tra xem có nên chạy không. Lưu last_fired vào DB."""
    from core.state import add_log

    cfg = _load_schedule_config()
    if not cfg.get("enabled", True):
        return

    start_time = cfg.get("start_time") or "08:00"
    interval   = cfg.get("interval") or "once"
    tz_name    = cfg.get("timezone") or "Asia/Ho_Chi_Minh"

    try:
        try:
            import zoneinfo
            tz  = zoneinfo.ZoneInfo(tz_name)
            now = datetime.datetime.now(tz)
        except Exception:
            now = datetime.datetime.now()

        hhmm     = now.strftime("%H:%M")
        date_str = now.strftime("%Y-%m-%d")
        hour     = now.hour

        run_key = _make_run_key(interval, date_str, hour, start_time)

        if hhmm != start_time:
            return

        # Kiểm tra last_fired từ DB (persist qua restart)
        db_key = _get_db_last_fired()
        if db_key == run_key:
            return

        # Cập nhật DB trước khi chạy (tránh fire 2 lần khi tick overlap)
        _set_db_last_fired(run_key)

        add_log("INFO", f"⏰ Scheduler trigger — {hhmm} [{interval}] (key={run_key})", "scheduler")
        _launch_job()

    except Exception as e:
        logger.error(f"_tick: {e}")


def _load_schedule_config() -> dict:
    """Đọc config từ DB (app_data['schedule_config']) hoặc schedule_jobs."""
    try:
        from core.db import app_data_get, get_conn
        cfg = app_data_get("schedule_config") or {}
        if cfg:
            return cfg
        # Fallback từ schedule_jobs table
        conn = get_conn()
        row  = conn.execute("SELECT * FROM schedule_jobs WHERE id=1").fetchone()
        conn.close()
        if row:
            return {
                "enabled":    bool(row["enabled"]),
                "start_time": row["start_time"],
                "timezone":   row["timezone"],
                "interval":   row["interval_type"],
            }
    except Exception:
        pass
    return {"enabled": True, "start_time": "08:00", "timezone": "Asia/Ho_Chi_Minh", "interval": "once"}


def _get_db_last_fired() -> str:
    """Lấy last_fired_slot từ schedule_jobs (persist qua restart)."""
    try:
        from core.db import get_conn
        conn = get_conn()
        row  = conn.execute("SELECT last_fired_slot FROM schedule_jobs WHERE id=1").fetchone()
        conn.close()
        return row["last_fired_slot"] or "" if row else ""
    except Exception:
        return ""


def _set_db_last_fired(slot: str):
    """Lưu last_fired_slot vào DB."""
    try:
        from core.db import get_conn, now_ts
        conn = get_conn()
        conn.execute("""
            UPDATE schedule_jobs SET last_fired_slot=?, last_fired_at=?, updated_at=? WHERE id=1
        """, (slot, now_ts(), now_ts()))
        conn.commit()
        conn.close()
    except Exception:
        pass


def _make_run_key(interval: str, date_str: str, hour: int, start_time: str) -> str:
    if interval == "once":
        return date_str
    elif interval == "every_6h":
        return f"{date_str}_{hour // 6}"
    elif interval == "every_3h":
        return f"{date_str}_{hour // 3}"
    elif interval == "every_hour":
        return f"{date_str}_{hour}"
    return date_str


def _launch_job():
    """Chạy full cycle trong thread + asyncio loop riêng."""
    def _run():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(_run_cycle())
        except Exception as e:
            from core.state import add_log
            add_log("ERROR", f"Scheduler job crash: {e}", "scheduler")
            logger.error(f"Scheduler job: {e}", exc_info=True)
        finally:
            loop.close()

    t = threading.Thread(target=_run, daemon=True, name="scheduler-job")
    t.start()


async def _run_cycle():
    """
    Toàn bộ chu kỳ up bài:
      1. Chạy từng mapping TUẦN TỰ (không song song — flood tính theo account userbot)
      2. Ads cuối phiên
      3. Bot thông báo "Bài mới đã lên"
    """
    from core.state import add_log, update_runtime
    from core.pyrogram_runner import is_connected, get_client
    from core.mapping_engine import get_active_mappings_ordered
    from core.forwarder import run_mapping_job, run_final_ads
    from core.flood_engine import record_clean
    from core.db import archive_upsert
    import datetime

    add_log("INFO", "⏰ Bắt đầu chu kỳ up bài theo lịch", "scheduler")
    update_runtime(current_action="scheduled_run")

    if not is_connected():
        add_log("WARN", "Userbot chưa kết nối — bỏ qua lượt này", "scheduler")
        update_runtime(current_action=None)
        return

    client    = get_client()
    today     = datetime.date.today().isoformat()
    total_fwd = 0
    results   = []
    stop      = asyncio.Event()

    try:
        # ─ 1. Forward TUẦN TỰ từng mapping (theo order_index) ─────────────────
        mappings = get_active_mappings_ordered()
        add_log("INFO", f"Chạy {len(mappings)} mapping(s) tuần tự", "scheduler")

        for mapping in mappings:
            if stop.is_set():
                break
            src = mapping.get("source_raw") or "?"
            add_log("INFO", f"→ Mapping: {src} [{mapping.get('ads_mode','ads')}]", "scheduler")
            try:
                result = await run_mapping_job(client, mapping, stop)
                if result:
                    summary = result.get("_summary") or {}
                    sent    = summary.get("total_sent", 0)
                    total_fwd += sent
                    results.append(summary)
                    # Lưu archive
                    if sent > 0:
                        archive_upsert(
                            date=today, source=src,
                            branch=mapping.get("ads_mode", "ads"), posts=sent,
                        )
                    record_clean("userbot")  # Ghi nhận lượt sạch
            except Exception as e:
                add_log("ERROR", f"Mapping {src} lỗi: {e} — tiếp tục mapping kế", "scheduler")
                # KHÔNG dừng: 1 lỗi không kẹt cả lượt

            # Delay giữa các mapping (tôn trọng flood engine)
            from core.flood_engine import get_adaptive_delay
            await asyncio.sleep(get_adaptive_delay("userbot") + 1.0)

        # ─ 2. Ads cuối phiên ──────────────────────────────────────────────────
        try:
            await run_final_ads(client, stop_event=stop)
        except Exception as e:
            add_log("WARN", f"Ads cuối: {e}", "scheduler")

        # ─ 3. Bot broadcast thông báo ─────────────────────────────────────────
        if total_fwd > 0:
            try:
                from core.bot_handler import notify_new_posts
                sources   = ", ".join(set(r.get("source", "?") for r in results if r.get("source")))
                all_chans = []
                for r in results:
                    all_chans.extend(r.get("channels") or [])
                notify_new_posts(sources, total_fwd, list(set(all_chans)))
            except Exception as e:
                add_log("WARN", f"notify_new_posts: {e}", "scheduler")

        add_log("INFO", f"✅ Chu kỳ hoàn thành. Tổng {total_fwd} bài. {len(mappings)} mapping.", "scheduler")

    finally:
        update_runtime(current_action=None)


async def _run_mapping_and_collect(client, mapping: dict, stop: asyncio.Event) -> Optional[dict]:
    """Chạy 1 mapping, thu thập kết quả để thông báo."""
    from core.forwarder import run_mapping_job

    source   = mapping.get("source_raw") or "?"
    branch   = mapping.get("branch") or "ads"
    channels = []
    total    = 0

    # Monkey-patch để lấy kết quả
    orig_run = run_mapping_job

    async def _tracked(*args, **kwargs):
        nonlocal channels, total
        result = await orig_run(*args, **kwargs)
        if result:
            for ch_id, info in result.items():
                if not info.get("dead"):
                    total += info.get("sent", 0)
                    channels.append(str(ch_id))
        return result

    await _tracked(client, mapping, stop)
    return {"source": source, "branch": branch, "total_sent": total, "channels": channels}
