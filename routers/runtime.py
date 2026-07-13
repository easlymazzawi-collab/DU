"""Runtime control — START / STOP / RUN action."""

import os
import time
from fastapi import APIRouter
from pydantic import BaseModel
from typing import Optional
from core.state import get_runtime_state, runtime_start, runtime_stop, add_log, update_runtime

router = APIRouter()


class RunActionBody(BaseModel):
    action: Optional[str] = None
    mapping_id: Optional[str] = None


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
    add_log("INFO", "Runtime đã START", "runtime")
    return {"ok": True, "started": True, "started_at": time.time()}


@router.post("/api/runtime/stop")
def runtime_stop_api():
    runtime_stop()
    add_log("INFO", "Runtime đã STOP", "runtime")
    return {"ok": True, "started": False}


@router.post("/api/runtime/run")
def runtime_run(body: RunActionBody):
    action = body.action or "run_full_cycle"
    mapping_id = body.mapping_id

    add_log("INFO", f"Thực hiện action: {action}" + (f" (mapping={mapping_id})" if mapping_id else ""), "runtime")
    update_runtime(current_action=action)

    # Dispatch actions
    if action == "run_full_cycle":
        _do_run_full_cycle()
    elif action == "run_all_topics":
        _do_run_all_topics(mapping_id)
    elif action == "run_all_task":
        _do_run_all_task()
    elif action == "scan_topic":
        _do_scan_topic()
    elif action == "gen_topic_map":
        _do_gen_topic_map()
    elif action == "probe_ads_source":
        pass  # Handled by ads router
    elif action == "sync_folders":
        _do_sync_folders()
    elif action == "check_channels":
        _do_check_channels()
    else:
        add_log("WARN", f"Action không rõ: {action}", "runtime")

    update_runtime(current_action=None)
    return {"ok": True, "action": action}


def _do_run_full_cycle():
    add_log("INFO", "Bắt đầu full cycle: Bot queue → Mapping bài → Ads cuối", "runtime")
    _do_run_all_topics(None)
    _do_run_all_task()
    add_log("INFO", "Hoàn thành full cycle", "runtime")


def _do_run_all_topics(mapping_id: Optional[str]):
    from core.db import mapping_list
    mappings = mapping_list()
    if mapping_id:
        mappings = [m for m in mappings if m["id"] == mapping_id]
    add_log("INFO", f"Chạy {len(mappings)} mapping(s)", "runtime")
    for m in mappings:
        if m.get("enabled") != "active":
            continue
        add_log("INFO", f"Forward: {m['source_raw']} → {m['dest_main']} [{m['branch']}]", "forwarder")


def _do_run_all_task():
    from core.db import app_data_get
    all_task = app_data_get("fe_all_task") or {}
    if not all_task.get("enabled"):
        add_log("INFO", "Ads cuối: tắt", "runtime")
        return
    add_log("INFO", f"Chạy ads cuối: {all_task.get('source', '?')}", "forwarder")


def _do_scan_topic():
    from core.db import mapping_list
    mappings = mapping_list()
    add_log("INFO", f"Scan kho media: {len(mappings)} topic(s)", "scanner")


def _do_gen_topic_map():
    """Tạo topic_map.txt từ mapping registry."""
    from core.db import mapping_list
    mappings = mapping_list()
    lines = [
        "# ===== MAP TOPIC -> KÊNH =====",
        "# tên_topic = tên_kênh",
        "",
    ]
    for m in mappings:
        src = m.get("source_title") or m.get("source_raw") or "?"
        dst = m.get("dest_main") or "?"
        lines.append(f"{src} = {dst}")
    try:
        os.makedirs("data", exist_ok=True)
        with open("data/topic_map.txt", "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        add_log("INFO", f"Sinh topic_map.txt: {len(mappings)} mapping", "runtime")
    except Exception as e:
        add_log("ERROR", f"gen_topic_map: {e}", "runtime")


def _do_sync_folders():
    from core.db import app_data_get
    folders = app_data_get("folder_links") or []
    if not folders:
        add_log("INFO", "Sync folder: không có link folder", "runtime")
        return
    add_log("INFO", f"Sync {len(folders)} folder link(s)…", "runtime")
    from core.pyrogram_runner import sync_folders_from_telegram
    result = sync_folders_from_telegram(folders)
    add_log("INFO", f"Sync folder xong: {len(result.get('added', []))} kênh mới", "runtime")


def _do_check_channels():
    from core.db import channel_list
    channels = channel_list()
    chat_ids = [c["chat_id"] for c in channels if c.get("chat_id")]
    if not chat_ids:
        add_log("INFO", "Check dead: không có kênh", "runtime")
        return
    add_log("INFO", f"Kiểm tra {len(chat_ids)} kênh…", "runtime")
    from core.pyrogram_runner import check_channels_dead
    result = check_channels_dead(chat_ids)
    dead = result.get("dead", [])
    if dead:
        add_log("WARN", f"Kênh chết: {', '.join(dead)}", "runtime")
    else:
        add_log("INFO", "Tất cả kênh còn sống", "runtime")
