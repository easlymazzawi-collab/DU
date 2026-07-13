"""Runtime control — START / STOP / RUN action (real forwarding)."""

import os
import asyncio
import threading
import time
from fastapi import APIRouter
from pydantic import BaseModel
from typing import Optional
from core.state import (
    get_runtime_state, runtime_start, runtime_stop, add_log, update_runtime
)

router = APIRouter()

# ─── Stop event (để dừng giữa chừng) ─────────────────────────────────────────
_stop_event: threading.Event = threading.Event()
_job_lock: threading.Lock = threading.Lock()
_current_job: Optional[threading.Thread] = None


class RunActionBody(BaseModel):
    action: Optional[str] = None
    mapping_id: Optional[str] = None


# ─── Routes ───────────────────────────────────────────────────────────────────

@router.get("/api/runtime/status")
def runtime_status():
    rs = get_runtime_state()
    return {
        "ok": True,
        "started": rs.get("started", False),
        "started_at": rs.get("started_at"),
        "stopped_at": rs.get("stopped_at"),
        "bot_connected": rs.get("bot_connected", False),
        "userbot_connected": rs.get("userbot_connected", False),
        "current_action": rs.get("current_action"),
    }


@router.post("/api/runtime/start")
def runtime_start_api():
    runtime_start()
    _stop_event.clear()
    add_log("INFO", "Runtime đã START — lịch auto sẵn sàng", "runtime")
    return {"ok": True, "started": True, "started_at": time.time()}


@router.post("/api/runtime/stop")
def runtime_stop_api():
    runtime_stop()
    _stop_event.set()
    add_log("INFO", "Runtime đã STOP — đã gửi tín hiệu dừng", "runtime")
    return {"ok": True, "started": False}


@router.post("/api/runtime/run")
def runtime_run(body: RunActionBody):
    action     = body.action or "run_full_cycle"
    mapping_id = body.mapping_id

    if not _check_userbot():
        return {"ok": False, "error": "Userbot chưa kết nối. Đăng nhập ở tab Admin userbot."}

    add_log("INFO", f"Action: {action}" + (f" (mapping={mapping_id})" if mapping_id else ""), "runtime")

    # Dispatch
    if action == "run_full_cycle":
        _dispatch_bg(_bg_run_full_cycle)
    elif action == "run_all_topics":
        _dispatch_bg(_bg_run_all_topics, mapping_id=mapping_id)
    elif action == "run_all_task":
        _dispatch_bg(_bg_run_final_ads)
    elif action in ("scan_topic", "run_inventory_topic"):
        _dispatch_bg(_bg_scan_topic)
    elif action == "gen_topic_map":
        _do_gen_topic_map()
    elif action == "sync_folders":
        _dispatch_bg(_bg_sync_folders)
    elif action == "check_channels":
        _dispatch_bg(_bg_check_channels)
    elif action == "probe_ads_source":
        pass  # Handled by ads router
    else:
        add_log("WARN", f"Action không rõ: {action}", "runtime")
        return {"ok": False, "error": f"Unknown action: {action}"}

    return {"ok": True, "action": action, "status": "dispatched"}


# ─── Background dispatch ──────────────────────────────────────────────────────

def _check_userbot() -> bool:
    from core.pyrogram_runner import is_connected
    return is_connected()


def _dispatch_bg(fn, **kwargs):
    """Chạy fn trong thread nền, có asyncio event loop riêng."""
    global _current_job

    def run():
        global _current_job
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(fn(**kwargs))
        except Exception as e:
            add_log("ERROR", f"Background job crash: {e}", "runtime")
        finally:
            loop.close()
            update_runtime(current_action=None)
            with _job_lock:
                _current_job = None

    with _job_lock:
        if _current_job and _current_job.is_alive():
            add_log("WARN", "Đang có job chạy — vui lòng đợi hoặc STOP trước", "runtime")
            return
        t = threading.Thread(target=run, daemon=True, name="forwarder-job")
        _current_job = t
        t.start()


async def _bg_run_full_cycle(**kwargs):
    update_runtime(current_action="run_full_cycle")
    add_log("INFO", "Full cycle: Mapping bài → Ads cuối", "runtime")
    await _bg_run_all_topics()
    await _bg_run_final_ads()
    add_log("INFO", "✅ Full cycle hoàn thành", "runtime")


async def _bg_run_all_topics(mapping_id: Optional[str] = None, **kwargs):
    from core.pyrogram_runner import get_client
    from core.forwarder import run_all_mappings

    client = get_client()
    if not client:
        add_log("ERROR", "Userbot không khả dụng", "forwarder")
        return

    update_runtime(current_action="run_all_topics")
    stop = asyncio.Event()

    def _watch_stop():
        while not _stop_event.is_set():
            time.sleep(0.5)
        stop.set()

    t = threading.Thread(target=_watch_stop, daemon=True)
    t.start()

    await run_all_mappings(client, mapping_id=mapping_id, stop_event=stop)


async def _bg_run_final_ads(**kwargs):
    from core.pyrogram_runner import get_client
    from core.forwarder import run_final_ads

    client = get_client()
    if not client:
        add_log("ERROR", "Userbot không khả dụng", "forwarder")
        return

    update_runtime(current_action="run_all_task")
    stop = asyncio.Event()
    await run_final_ads(client, stop_event=stop)


async def _bg_scan_topic(**kwargs):
    from core.db import mapping_list
    mappings = mapping_list()
    update_runtime(current_action="scan_topic")
    add_log("INFO", f"Scan kho media: {len(mappings)} topic(s)", "scanner")
    for m in mappings:
        add_log("INFO", f"  {m.get('source_raw','?')} [{m.get('branch','?')}] → target={m.get('target_media',0)} media", "scanner")


async def _bg_sync_folders(**kwargs):
    from core.db import app_data_get, channel_upsert
    from core.pyrogram_runner import sync_folders_from_telegram

    update_runtime(current_action="sync_folders")
    folders = app_data_get("folder_links") or []
    if not folders:
        add_log("INFO", "Sync folder: không có link folder", "runtime")
        return

    add_log("INFO", f"Sync {len(folders)} folder link(s)…", "runtime")
    import uuid
    result = sync_folders_from_telegram(folders)
    added = result.get("added", [])
    for ch in added:
        cid = str(uuid.uuid4())[:8]
        channel_upsert(cid, ch)
    add_log("INFO", f"Sync folder xong: {len(added)} kênh mới", "runtime")


async def _bg_check_channels(**kwargs):
    from core.db import channel_list, channel_upsert
    from core.pyrogram_runner import check_channels_dead

    update_runtime(current_action="check_channels")
    channels = channel_list()
    chat_ids = [c["chat_id"] for c in channels if c.get("chat_id")]
    if not chat_ids:
        add_log("INFO", "Check dead: không có kênh", "runtime")
        return

    add_log("INFO", f"Kiểm tra {len(chat_ids)} kênh…", "runtime")
    result = check_channels_dead(chat_ids)
    dead = result.get("dead", [])
    for ch in channels:
        if ch.get("chat_id") in dead:
            channel_upsert(ch["id"], {**ch, "is_dead": 1})
    if dead:
        add_log("WARN", f"Kênh chết ({len(dead)}): {', '.join(dead[:5])}", "runtime")
    else:
        add_log("INFO", f"Tất cả {len(chat_ids)} kênh còn sống", "runtime")


def _do_gen_topic_map():
    from core.db import mapping_list
    mappings = mapping_list()
    lines = ["# ===== MAP TOPIC -> KÊNH =====", "# tên_topic = tên_kênh", ""]
    for m in mappings:
        src  = m.get("source_title") or m.get("source_raw") or "?"
        dst  = m.get("dest_main") or "?"
        lines.append(f"{src} = {dst}")
    try:
        os.makedirs("data", exist_ok=True)
        with open("data/topic_map.txt", "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        add_log("INFO", f"Sinh topic_map.txt: {len(mappings)} mapping", "runtime")
    except Exception as e:
        add_log("ERROR", f"gen_topic_map: {e}", "runtime")
