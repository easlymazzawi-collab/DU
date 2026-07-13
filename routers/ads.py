"""Ads sources — probe + CRUD."""

import uuid
from fastapi import APIRouter
from pydantic import BaseModel
from typing import Optional
from core.db import ads_source_list, ads_source_upsert, ads_source_delete
from core.pyrogram_runner import probe_ads_source as _probe
from core.state import add_log

router = APIRouter()


class AdsProbeBody(BaseModel):
    source: str


class AdsSourceBody(BaseModel):
    source_raw: Optional[str] = None
    title: Optional[str] = None
    source_mode: Optional[str] = "all"
    is_global: Optional[bool] = True
    adSourceInput: Optional[str] = None


@router.post("/api/ads/probe")
def probe_ads(body: AdsProbeBody):
    add_log("INFO", f"Probe ads source: {body.source}", "ads")
    result = _probe(body.source)
    return {"ok": result.get("ok", False), **result}


@router.get("/api/ads/sources")
def list_ads_sources():
    sources = ads_source_list()
    return {"ok": True, "data": sources, "count": len(sources)}


@router.put("/api/ads/sources/{sid}")
def upsert_ads_source(sid: str, body: AdsSourceBody):
    data = body.dict(exclude_none=True)
    # Support form field alias
    if not data.get("source_raw") and data.get("adSourceInput"):
        data["source_raw"] = data["adSourceInput"]
    result = ads_source_upsert(sid, data)
    add_log("INFO", f"Lưu ads source: {data.get('source_raw','?')}", "ads")
    return {"ok": True, "data": result}


@router.delete("/api/ads/sources/{sid}")
def delete_ads_source(sid: str):
    ads_source_delete(sid)
    return {"ok": True, "id": sid}
