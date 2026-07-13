"""Bot Admin — forum config, topic management, progress, invite, logs."""

from fastapi import APIRouter
from pydantic import BaseModel
from typing import Optional, List
from core.db import (
    forum_config_get, forum_config_put,
    topic_progress_list, topic_progress_get, topic_progress_put, topic_progress_delete,
    bot_user_list, forward_logs_list, audit_log_list, audit_log_clear,
    bot_config_list, mapping_list,
)
from core.state import add_log

router = APIRouter()


class ForumConfigBody(BaseModel):
    forum_id: Optional[str] = None
    root_topic: Optional[str] = "Bot Control Center"
    auto_create: Optional[bool] = True
    auto_invite: Optional[bool] = True
    adminForumId: Optional[str] = None
    adminRootTopic: Optional[str] = None
    adminAutoCreateTopics: Optional[bool] = None
    adminInviteBots: Optional[bool] = None


@router.get("/api/bot-admin/forum-config")
def get_forum_config():
    return {"ok": True, "data": forum_config_get()}


@router.put("/api/bot-admin/forum-config")
def put_forum_config(body: ForumConfigBody):
    result = forum_config_put(body.dict(exclude_none=True))
    add_log("INFO", f"Forum config đã lưu: forum_id={result.get('forum_id','?')}", "bot_admin")
    return {"ok": True, "data": result}


@router.get("/api/bot-admin/topics")
def get_admin_topics():
    """Danh sách topics quản lí từng bot."""
    configs = bot_config_list()
    topics = []
    for cfg in configs:
        if cfg.get("scope") and cfg["scope"] != "_all_":
            topics.append({
                "bot_alias": cfg["scope"],
                "cfg": cfg.get("cfg", {}),
            })
    return {"ok": True, "data": topics}


@router.post("/api/bot-admin/scan-topic")
def scan_topic():
    from core.db import mapping_list
    mappings = mapping_list()
    add_log("INFO", f"Scan inventory: {len(mappings)} mapping(s)", "bot_admin")
    inventory = [
        {
            "source": m.get("source_raw", "?"),
            "title": m.get("source_title", ""),
            "branch": m.get("branch", "ads"),
            "target_media": m.get("target_media", 0),
            "enabled": m.get("enabled", "active"),
        }
        for m in mappings
    ]
    return {"ok": True, "data": inventory}


@router.get("/api/bot-admin/invite")
def get_invite_list():
    """Kiểm tra quyền bot trong forum."""
    forum = forum_config_get()
    return {
        "ok": True,
        "data": [{
            "forum_id": forum.get("forum_id", "?"),
            "status": "pending",
            "note": "Chưa có bot token để kiểm tra",
        }]
    }


@router.get("/api/bot-admin/logs")
def get_admin_logs():
    logs = forward_logs_list(limit=100)
    return {"ok": True, "data": logs}


@router.get("/api/audit/log")
def get_audit_log():
    logs = audit_log_list(limit=200)
    return {"ok": True, "data": logs, "count": len(logs)}


@router.delete("/api/audit/log")
def clear_audit_log():
    audit_log_clear()
    return {"ok": True}


# ─── Topic Progress ───────────────────────────────────────────────────────────

@router.get("/api/topic-progress/progress")
def list_topic_progress():
    return {"ok": True, "data": topic_progress_list()}


@router.get("/api/topic-progress/progress/{bot_alias}")
def get_topic_progress(bot_alias: str):
    result = topic_progress_get(bot_alias)
    if not result:
        return {"ok": False, "error": "Không tìm thấy", "data": None}
    return {"ok": True, "data": result}


@router.put("/api/topic-progress/progress/{bot_alias}")
def put_topic_progress(bot_alias: str, payload: dict):
    result = topic_progress_put(bot_alias, payload)
    return {"ok": True, "data": result}


@router.delete("/api/topic-progress/progress/{bot_alias}")
def delete_topic_progress(bot_alias: str):
    topic_progress_delete(bot_alias)
    return {"ok": True, "bot_alias": bot_alias}


# ─── Bot Users ────────────────────────────────────────────────────────────────

@router.get("/api/bot-users")
def get_bot_users(bot_alias: Optional[str] = None):
    users = bot_user_list(bot_alias)
    return {"ok": True, "data": users, "count": len(users)}
