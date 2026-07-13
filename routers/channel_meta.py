"""Channel metadata — resolve title/username/avatar từ Telegram."""

from fastapi import APIRouter
from pydantic import BaseModel
from typing import List
from core.pyrogram_runner import resolve_channel_info
from core.db import channel_upsert, channel_list

router = APIRouter()


class MetaBatchBody(BaseModel):
    chat_ids: List[str] = []


@router.get("/api/channel-meta/meta/{chat_id}")
def get_channel_meta(chat_id: str):
    result = resolve_channel_info(chat_id)
    if result.get("ok"):
        # Update in DB if exists
        channels = channel_list()
        for ch in channels:
            if str(ch.get("chat_id")) == str(chat_id):
                updated = {**ch, "title": result.get("title", ch.get("title", ""))}
                channel_upsert(ch["id"], updated)
                break
    return {"ok": result.get("ok", False), "data": result}


@router.post("/api/channel-meta/meta/batch")
def get_channel_meta_batch(body: MetaBatchBody):
    results = []
    for cid in body.chat_ids:
        r = resolve_channel_info(cid)
        results.append({"chat_id": cid, **r})
    return {"ok": True, "data": results}
