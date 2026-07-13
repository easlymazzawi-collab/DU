"""
Global in-memory state — runtime, SSE log bus, và Pyrogram runner ref.
"""

import asyncio
import time
import threading
from typing import Callable

# ─── Runtime state ────────────────────────────────────────────────────────────

_runtime_lock = threading.Lock()
_runtime_state = {
    "started": False,
    "started_at": None,
    "stopped_at": None,
    "bot_connected": False,
    "userbot_connected": False,
    "userbot_name": None,
    "userbot_phone": None,
    "userbot_login_at": None,
    "current_action": None,
}


def get_runtime_state() -> dict:
    with _runtime_lock:
        return dict(_runtime_state)


def update_runtime(**kwargs):
    with _runtime_lock:
        _runtime_state.update(kwargs)


def runtime_start():
    with _runtime_lock:
        _runtime_state["started"] = True
        _runtime_state["started_at"] = time.time()
        _runtime_state["stopped_at"] = None


def runtime_stop():
    with _runtime_lock:
        _runtime_state["started"] = False
        _runtime_state["stopped_at"] = time.time()


# ─── SSE Log Bus ──────────────────────────────────────────────────────────────
# Multiple SSE subscribers (browser tabs) each get a queue.
# Use add_log() to push log entries; they're broadcast to all subscribers.

_log_subscribers: list[asyncio.Queue] = []
_log_history: list[dict] = []  # Keep last 500 entries
_MAX_HISTORY = 500
_sub_lock = threading.Lock()


def subscribe_logs() -> asyncio.Queue:
    """Register a new SSE subscriber. Returns a queue to read from."""
    q: asyncio.Queue = asyncio.Queue(maxsize=200)
    with _sub_lock:
        _log_subscribers.append(q)
        # Send history to new subscriber
        for entry in _log_history[-100:]:
            try:
                q.put_nowait(entry)
            except asyncio.QueueFull:
                break
    return q


def unsubscribe_logs(q: asyncio.Queue):
    with _sub_lock:
        try:
            _log_subscribers.remove(q)
        except ValueError:
            pass


def add_log(level: str, message: str, source: str = "system"):
    """Broadcast a log entry to all SSE subscribers."""
    entry = {
        "ts": time.time(),
        "level": level.upper(),
        "source": source,
        "msg": message,
        "iso": time.strftime("%H:%M:%S"),
    }
    with _sub_lock:
        _log_history.append(entry)
        if len(_log_history) > _MAX_HISTORY:
            _log_history.pop(0)
        dead = []
        for q in _log_subscribers:
            try:
                q.put_nowait(entry)
            except asyncio.QueueFull:
                dead.append(q)
        for q in dead:
            try:
                _log_subscribers.remove(q)
            except ValueError:
                pass


def get_log_history(last_n: int = 200) -> list[dict]:
    with _sub_lock:
        return list(_log_history[-last_n:])


def clear_logs():
    with _sub_lock:
        _log_history.clear()
