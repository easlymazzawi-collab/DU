"""
core/scheduler.py — Lịch auto chạy mapping theo giờ cài đặt

Flow:
  1. Đọc schedule_config từ app_data
  2. Nếu enabled + started → kiểm tra giờ hiện tại khớp hourly_times
  3. Chạy run_full_cycle
  4. Kiểm tra mỗi 60s

Schedule config (lưu trong app_data["schedule_config"]):
  {
    "enabled": true,
    "start_time": "08:00",
    "timezone": "Asia/Ho_Chi_Minh",
    "interval": "once",  // once|every_6h|every_3h|every_hour
    "stop_if_no_media": true
  }
"""

import asyncio
import threading
import time
import logging

logger = logging.getLogger(__name__)

_scheduler_thread: threading.Thread | None = None
_last_run_date: str = ""


def start_scheduler():
    """Khởi động scheduler trong thread nền."""
    global _scheduler_thread
    if _scheduler_thread and _scheduler_thread.is_alive():
        return
    _scheduler_thread = threading.Thread(
        target=_scheduler_loop, daemon=True, name="scheduler"
    )
    _scheduler_thread.start()
    from core.state import add_log
    add_log("INFO", "Scheduler khởi động", "scheduler")


def _scheduler_loop():
    """Vòng lặp kiểm tra lịch mỗi 60s."""
    import datetime
    global _last_run_date

    while True:
        try:
            _check_schedule()
        except Exception as e:
            logger.error(f"scheduler error: {e}")
        time.sleep(60)


def _check_schedule():
    """Kiểm tra xem có nên chạy không."""
    from core.db import app_data_get
    from core.state import get_runtime_state, add_log

    rs = get_runtime_state()
    if not rs.get("started"):
        return  # chỉ chạy khi đã START

    cfg = app_data_get("schedule_config") or {}
    if not cfg.get("enabled", True):
        return

    start_time = cfg.get("start_time") or "08:00"
    interval   = cfg.get("interval") or "once"
    tz_name    = cfg.get("timezone") or "Asia/Ho_Chi_Minh"

    try:
        import datetime
        try:
            import zoneinfo
            tz = zoneinfo.ZoneInfo(tz_name)
            now = datetime.datetime.now(tz)
        except Exception:
            now = datetime.datetime.now()

        now_str  = now.strftime("%H:%M")
        date_str = now.strftime("%Y-%m-%d")
        hour     = now.hour

        should_run = False
        global _last_run_date

        if interval == "once":
            if now_str == start_time and _last_run_date != date_str:
                should_run = True

        elif interval == "every_6h":
            key = f"{date_str}_{hour // 6}"
            if now_str.endswith(start_time[3:]) and _last_run_date != key:
                should_run = True
                _last_run_date = key

        elif interval == "every_3h":
            key = f"{date_str}_{hour // 3}"
            if now_str.endswith(start_time[3:]) and _last_run_date != key:
                should_run = True
                _last_run_date = key

        elif interval == "every_hour":
            key = f"{date_str}_{hour}"
            if now_str.endswith(start_time[3:]) and _last_run_date != key:
                should_run = True
                _last_run_date = key

        if should_run:
            _last_run_date = date_str
            add_log("INFO", f"⏰ Scheduler trigger: {now_str} [{interval}]", "scheduler")
            _dispatch_run()

    except Exception as e:
        logger.error(f"_check_schedule: {e}")


def _dispatch_run():
    """Gọi run_full_cycle qua runtime router."""
    from core.pyrogram_runner import is_connected
    if not is_connected():
        from core.state import add_log
        add_log("WARN", "Scheduler: userbot chưa kết nối, bỏ qua", "scheduler")
        return

    from routers.runtime import _dispatch_bg, _bg_run_full_cycle
    _dispatch_bg(_bg_run_full_cycle)
