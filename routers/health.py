"""GET /api/health — trạng thái backend + telegram + runtime."""

from fastapi import APIRouter
from core.state import get_runtime_state
from core.pyrogram_runner import is_connected, get_system_stats

router = APIRouter()


@router.get("/api/health")
def health():
    rs = get_runtime_state()
    connected = is_connected()
    mode = "live" if connected else ("mock" if rs.get("started") else "offline")
    return {
        "status": "healthy",
        "telegram": {
            "status": "ok" if connected else "disconnected",
            "mode": mode,
            "connected": connected,
            "name": rs.get("userbot_name"),
            "phone": rs.get("userbot_phone"),
        },
        "runtime": {
            "started": rs.get("started", False),
            "started_at": rs.get("started_at"),
            "current_action": rs.get("current_action"),
        },
    }


@router.get("/api/system/stats")
def system_stats():
    return get_system_stats()
