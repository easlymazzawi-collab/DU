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
    """Kiểm tra xem có nên chạy không."""
    from core.db import app_data_get
    from core.state import add_log

    cfg = app_data_get("schedule_config") or {}

    # Mặc định: enabled, 08:00, Asia/Ho_Chi_Minh, once
    enabled    = cfg.get("enabled", True)
    start_time = cfg.get("start_time") or "08:00"
    interval   = cfg.get("interval") or "once"
    tz_name    = cfg.get("timezone") or "Asia/Ho_Chi_Minh"

    if not enabled:
        return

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

        global _last_run_key
        run_key = _make_run_key(interval, date_str, hour, start_time)

        # Chỉ chạy khi đúng giờ và chưa chạy trong window này
        if hhmm != start_time:
            return
        if _last_run_key == run_key:
            return

        _last_run_key = run_key
        add_log("INFO", f"⏰ Scheduler trigger — {hhmm} [{interval}]", "scheduler")
        _launch_job()

    except Exception as e:
        logger.error(f"_tick: {e}")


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
      1. Kết nối userbot (nếu cần)
      2. Forward tất cả mappings
      3. Forward ads cuối phiên
      4. Bot thông báo "Bài mới đã lên"
    """
    from core.state import add_log, update_runtime
    from core.pyrogram_runner import is_connected, get_client

    add_log("INFO", "Bắt đầu chu kỳ up bài theo lịch", "scheduler")
    update_runtime(current_action="scheduled_run")

    if not is_connected():
        add_log("WARN", "Userbot chưa kết nối — bỏ qua lượt này", "scheduler")
        update_runtime(current_action=None)
        return

    client = get_client()
    results_summary = []

    try:
        # ─ 1. Forward tất cả mappings ─────────────────────────────────────────
        from core.forwarder import run_all_mappings, run_final_ads
        from core.db import mapping_list, archive_upsert
        import datetime

        stop = asyncio.Event()  # không stop trừ khi lỗi nghiêm trọng

        # Thu thập kết quả để thông báo
        mappings = [m for m in mapping_list() if m.get("enabled") == "active"]
        total_fwd = 0

        for mapping in mappings:
            try:
                result = await _run_mapping_and_collect(client, mapping, stop)
                if result:
                    total_fwd += result.get("total_sent", 0)
                    results_summary.append(result)
            except Exception as e:
                add_log("ERROR", f"Mapping {mapping.get('source_raw','?')}: {e}", "scheduler")

        # ─ 2. Ads cuối phiên ──────────────────────────────────────────────────
        try:
            await run_final_ads(client, stop_event=stop)
        except Exception as e:
            add_log("WARN", f"Ads cuối: {e}", "scheduler")

        # ─ 3. Lưu archive + thông báo bot ────────────────────────────────────
        today = datetime.date.today().isoformat()
        for r in results_summary:
            try:
                archive_upsert(
                    date=today,
                    source=r.get("source", "?"),
                    branch=r.get("branch", "ads"),
                    posts=r.get("total_sent", 0),
                )
            except Exception:
                pass

        if results_summary and total_fwd > 0:
            try:
                from core.bot_handler import notify_new_posts
                sources    = ", ".join(set(r.get("source", "?") for r in results_summary))
                all_chans  = []
                for r in results_summary:
                    all_chans.extend(r.get("channels", []))
                # Gọi notify — bot broadcast tới toàn bộ user
                notify_new_posts(sources, total_fwd, list(set(all_chans)))
            except Exception as e:
                add_log("WARN", f"notify_new_posts: {e}", "scheduler")

        add_log("INFO", f"✅ Chu kỳ hoàn thành. Tổng {total_fwd} bài đã lên.", "scheduler")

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
