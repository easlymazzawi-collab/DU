"""Bot ops — archives, file links, bot users."""

import uuid
import time
from fastapi import APIRouter
from pydantic import BaseModel
from typing import Optional, List
from core.db import (
    archive_list, archive_upsert,
    file_link_list, file_link_create, file_link_delete,
    bot_user_list, bot_user_upsert,
)
from core.state import add_log

router = APIRouter()


# ─── Archives ─────────────────────────────────────────────────────────────────

@router.get("/api/botops/archives")
def get_archives(
    bot_alias: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    branch: Optional[str] = None,
):
    data = archive_list(bot_alias, date_from, date_to, branch)
    return {"ok": True, "data": data, "count": len(data)}


class ArchiveCreateBody(BaseModel):
    date: str
    source: str
    branch: Optional[str] = "ads"
    posts: Optional[int] = 0
    named: Optional[int] = 0
    share_token: Optional[str] = ""
    bot_alias: Optional[str] = ""


@router.post("/api/botops/archives")
def create_archive(body: ArchiveCreateBody):
    result = archive_upsert(
        body.date, body.source, body.branch or "ads",
        body.posts or 0, body.named or 0,
        body.share_token or "", body.bot_alias or "",
    )
    return {"ok": True, "data": result}


# ─── File Links ───────────────────────────────────────────────────────────────

@router.get("/api/botops/file-links")
def get_file_links(
    status: Optional[str] = None,
    search: Optional[str] = None,
    sort: Optional[str] = "newest",
    limit: Optional[int] = 50,
):
    data = file_link_list(status, search, sort)
    return {"ok": True, "data": data[:limit or 50], "count": len(data)}


class FileLinkCreateBody(BaseModel):
    owner_id: Optional[int] = 0
    owner_name: Optional[str] = ""
    expires_minutes: Optional[int] = 60
    bot_alias: Optional[str] = ""
    caption_txt: Optional[str] = ""
    file_refs: Optional[str] = ""


@router.post("/api/botops/file-links")
def create_file_link(body: FileLinkCreateBody):
    token = f"fl_{uuid.uuid4().hex[:8]}"
    expires_at = time.time() + (body.expires_minutes or 60) * 60
    result = file_link_create(
        token, body.owner_id or 0, body.owner_name or "",
        expires_at, body.bot_alias or "",
        body.caption_txt or "", body.file_refs or "",
    )
    add_log("INFO", f"File link tạo: {token}", "botops")
    return {"ok": True, "data": result, "token": token}


@router.delete("/api/botops/file-links/{token}")
def delete_file_link(token: str):
    file_link_delete(token)
    return {"ok": True, "token": token}


# ─── Bot Users ────────────────────────────────────────────────────────────────

@router.get("/api/botops/users")
def get_bot_users(bot_alias: Optional[str] = None):
    users = bot_user_list(bot_alias)
    return {"ok": True, "data": users, "count": len(users)}


class BotUserBody(BaseModel):
    user_id: int
    username: Optional[str] = ""
    first_name: Optional[str] = ""
    last_name: Optional[str] = ""
    language: Optional[str] = ""
    is_premium: Optional[bool] = False
    bot_alias: Optional[str] = ""


@router.post("/api/botops/users")
def upsert_bot_user(body: BotUserBody):
    result = bot_user_upsert(body.user_id, body.dict())
    return {"ok": True, "data": result}
