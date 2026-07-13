"""Channels CRUD + check-dead."""

import uuid
import time
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Optional, List
from core.db import (
    channel_list, channel_get, channel_upsert, channel_delete, audit_log_add
)
from core.state import add_log

router = APIRouter()


class ChannelBody(BaseModel):
    chat_id: Optional[str] = None
    title: Optional[str] = None
    username: Optional[str] = None
    alias: Optional[str] = None
    link: Optional[str] = None
    link_addlist: Optional[str] = None
    is_ads: Optional[int] = 1
    is_dead: Optional[int] = 0
    avatar_url: Optional[str] = None
    folder: Optional[str] = None


class CheckDeadBody(BaseModel):
    chat_ids: List[str] = []


@router.get("/api/channels/")
def list_channels():
    channels = channel_list()
    return {"ok": True, "data": channels, "count": len(channels)}


@router.post("/api/channels/")
def create_channel(body: ChannelBody):
    cid = str(uuid.uuid4())
    data = body.dict(exclude_none=True)
    channel = channel_upsert(cid, data)
    audit_log_add("channel.create", f"id={cid} title={data.get('title','?')}")
    add_log("INFO", f"Thêm kênh: {data.get('title','?')} ({cid})", "channels")
    return {"ok": True, "data": channel}


@router.put("/api/channels/{cid}")
def update_channel(cid: str, body: ChannelBody):
    existing = channel_get(cid)
    if not existing:
        raise HTTPException(status_code=404, detail="Không tìm thấy kênh")
    data = body.dict(exclude_none=True)
    channel = channel_upsert(cid, {**existing, **data})
    audit_log_add("channel.update", f"id={cid}")
    return {"ok": True, "data": channel}


@router.delete("/api/channels/{cid}")
def delete_channel(cid: str):
    channel_delete(cid)
    audit_log_add("channel.delete", f"id={cid}")
    add_log("INFO", f"Xóa kênh: {cid}", "channels")
    return {"ok": True, "id": cid}


@router.post("/api/channels/check-dead")
def check_dead(body: CheckDeadBody):
    from core.pyrogram_runner import check_channels_dead
    result = check_channels_dead(body.chat_ids)
    # Mark dead channels in DB
    if result.get("dead"):
        channels = channel_list()
        for ch in channels:
            if ch.get("chat_id") in result["dead"]:
                channel_upsert(ch["id"], {**ch, "is_dead": 1})
    return {"ok": True, **result}
