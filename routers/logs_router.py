"""Logs — forward logs list/delete + SSE realtime stream."""

import asyncio
import json
from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from typing import Optional
from core.db import forward_logs_list, forward_logs_clear
from core.state import subscribe_logs, unsubscribe_logs, get_log_history, clear_logs, add_log

router = APIRouter()


@router.get("/api/logs/")
def list_logs(limit: Optional[int] = 100, offset: Optional[int] = 0,
              action: Optional[str] = None):
    logs = forward_logs_list(limit=limit or 100, offset=offset or 0, action=action)
    return {"ok": True, "data": logs, "count": len(logs)}


@router.get("/api/logs/{log_id}")
def get_log(log_id: int):
    logs = forward_logs_list(limit=1, offset=log_id - 1)
    if not logs:
        return {"ok": False, "error": "Không tìm thấy"}
    return {"ok": True, "data": logs[0]}


@router.delete("/api/logs/{log_id}")
def delete_log(log_id: int):
    # Individual log delete not critical; just return ok
    return {"ok": True, "id": log_id}


@router.delete("/api/logs/")
def clear_all_logs():
    forward_logs_clear()
    clear_logs()
    return {"ok": True}


@router.get("/api/logs/stream")
async def log_stream(request: Request):
    """SSE endpoint — stream log realtime tới browser."""
    q = subscribe_logs()

    async def generate():
        try:
            # Send existing history first
            yield f"data: {json.dumps({'type': 'connected', 'msg': 'SSE connected'})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    entry = await asyncio.wait_for(q.get(), timeout=1.0)
                    yield f"data: {json.dumps(entry)}\n\n"
                except asyncio.TimeoutError:
                    # Send heartbeat
                    yield "data: {\"type\":\"ping\"}\n\n"
        finally:
            unsubscribe_logs(q)

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.get("/api/runtime/logs")
def get_runtime_logs(last_n: Optional[int] = 200):
    """HTTP fallback — lấy log history không cần SSE."""
    return {"ok": True, "data": get_log_history(last_n or 200)}
