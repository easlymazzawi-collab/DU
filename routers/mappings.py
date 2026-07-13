"""Mappings CRUD + sequence preview."""

import uuid
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Optional, List, Any
from core.db import mapping_list, mapping_get, mapping_upsert, mapping_delete, audit_log_add
from core.state import add_log

router = APIRouter()


class MappingBody(BaseModel):
    source_raw: Optional[str] = None
    source_title: Optional[str] = None
    dest_main: Optional[str] = None
    dest_extra: Optional[List[str]] = None
    branch: Optional[str] = "ads"
    media_sort: Optional[str] = "hint"
    pin_mode: Optional[str] = "latest"
    target_media: Optional[int] = 0
    target_posts: Optional[int] = 0
    start_link: Optional[str] = None
    final_post_src: Optional[str] = None
    enabled: Optional[str] = "active"
    bot_tokens: Optional[List[str]] = None
    bot_join_channel: Optional[str] = None
    # Form field aliases
    topicSource: Optional[str] = None
    topicTitle: Optional[str] = None
    channelCmd: Optional[str] = None
    topicDestinations: Optional[List[str]] = None
    topicBranch: Optional[str] = None
    topicMediaSort: Optional[str] = None
    pinMode: Optional[str] = None
    targetMedia: Optional[int] = None
    targetPosts: Optional[int] = None
    startLink: Optional[str] = None
    finalPostSource: Optional[str] = None
    topicEnabled: Optional[str] = None
    topicBotTokens: Optional[List[str]] = None
    topicBotJoinChannel: Optional[str] = None


class PreviewSequenceBody(BaseModel):
    contents: List[Any] = []
    ads: List[Any] = []
    mode: Optional[str] = "hint"


@router.get("/api/mappings/")
def list_mappings():
    mappings = mapping_list()
    return {"ok": True, "data": mappings, "count": len(mappings)}


@router.post("/api/mappings/")
def create_mapping(body: MappingBody):
    mid = str(uuid.uuid4())
    data = body.dict(exclude_none=True)
    mapping = mapping_upsert(mid, data)
    audit_log_add("mapping.create", f"id={mid}")
    add_log("INFO", f"Thêm mapping: {data.get('source_raw') or data.get('topicSource','?')}", "mappings")
    return {"ok": True, "data": mapping}


@router.put("/api/mappings/{mid}")
def update_mapping(mid: str, body: MappingBody):
    existing = mapping_get(mid)
    if not existing:
        raise HTTPException(status_code=404, detail="Không tìm thấy mapping")
    data = body.dict(exclude_none=True)
    mapping = mapping_upsert(mid, {**existing, **data})
    audit_log_add("mapping.update", f"id={mid}")
    return {"ok": True, "data": mapping}


@router.delete("/api/mappings/{mid}")
def delete_mapping(mid: str):
    mapping_delete(mid)
    audit_log_add("mapping.delete", f"id={mid}")
    return {"ok": True, "id": mid}


@router.post("/api/mappings/preview-sequence")
def preview_sequence(body: PreviewSequenceBody):
    """Mô phỏng cách xếp sequence content+ads theo mode."""
    contents = list(body.contents)
    ads      = list(body.ads)
    mode     = body.mode or "hint"
    n        = len(contents)
    n_ads    = len(ads)
    sequence = []

    if mode == "hint" or mode == "normal":
        if n_ads == 0 or n <= 1:
            sequence = [{"type": "content", "item": c} for c in contents]
        else:
            groups = n_ads + 1
            base, extra = divmod(n, groups)
            sizes = [base + (1 if g < extra else 0) for g in range(groups)]
            ci = 0
            ai = 0
            for g, size in enumerate(sizes):
                for _ in range(size):
                    if ci < n:
                        sequence.append({"type": "content", "item": contents[ci]})
                        ci += 1
                if g < groups - 1 and ai < n_ads:
                    sequence.append({"type": "ads", "item": ads[ai]})
                    ai += 1

    elif mode == "xdone":
        # ads xen đều giữa content
        for i, c in enumerate(contents):
            sequence.append({"type": "content", "item": c})
            if i < n - 1 and ads:
                sequence.append({"type": "ads", "item": ads[i % n_ads]})

    elif mode == "zdone":
        # ads trước, content sau
        for i, c in enumerate(contents):
            if ads:
                sequence.append({"type": "ads", "item": ads[i % n_ads]})
            sequence.append({"type": "content", "item": c})

    return {
        "ok": True,
        "mode": mode,
        "sequence": sequence,
        "total": len(sequence),
        "content_count": n,
        "ads_count": n_ads,
    }
