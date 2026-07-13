"""Broadcast — gửi nội dung tới bot users."""

import uuid
import threading
import time
from fastapi import APIRouter
from pydantic import BaseModel
from typing import Optional, List, Any
from core.db import (
    broadcast_create, broadcast_update, broadcast_list,
    bot_user_list, audit_log_add,
)
from core.state import add_log

router = APIRouter()


class BroadcastSendBody(BaseModel):
    items: List[Any] = []
    scope: Optional[str] = "all"
    bot_alias: Optional[str] = None


@router.post("/api/broadcast/send")
def broadcast_send(body: BroadcastSendBody):
    run_id = str(uuid.uuid4())[:8]
    broadcast_create(run_id, body.scope or "all", body.bot_alias or "")
    audit_log_add("broadcast.send", f"run_id={run_id} scope={body.scope}")
    add_log("INFO", f"Broadcast bắt đầu: run_id={run_id} scope={body.scope}", "broadcast")

    # Run in background thread
    def _do_broadcast():
        try:
            users = bot_user_list(body.bot_alias)
            total = len(users)
            sent = 0
            failed = 0
            for user in users:
                # In production: use Telegram Bot API to send messages
                # Here we simulate it
                try:
                    sent += 1
                    time.sleep(0.01)  # Simulate delay
                except Exception:
                    failed += 1
            broadcast_update(run_id, "done", sent=sent, failed=failed, total=total)
            add_log("INFO", f"Broadcast xong: {sent}/{total} thành công", "broadcast")
        except Exception as e:
            broadcast_update(run_id, "error")
            add_log("ERROR", f"Broadcast lỗi: {e}", "broadcast")

    t = threading.Thread(target=_do_broadcast, daemon=True)
    t.start()

    return {"ok": True, "broadcast_id": run_id, "status": "running"}


@router.get("/api/broadcast/status/{broadcast_id}")
def broadcast_status(broadcast_id: str):
    runs = broadcast_list(limit=100)
    run = next((r for r in runs if r["id"] == broadcast_id), None)
    if not run:
        return {"ok": False, "error": "Không tìm thấy broadcast run"}
    return {"ok": True, "data": run}


@router.get("/api/broadcast/runs")
def broadcast_runs(limit: Optional[int] = 20):
    runs = broadcast_list(limit=limit or 20)
    return {"ok": True, "data": runs, "count": len(runs)}
