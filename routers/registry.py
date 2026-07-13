"""Registry — rich payload upsert/delete cho mappings và channels."""

from fastapi import APIRouter
from typing import Any, Dict
from core.db import (
    mapping_list, mapping_upsert, mapping_delete,
    channel_list, channel_upsert, channel_delete,
)

router = APIRouter()


@router.get("/api/registry/mappings")
def registry_mappings_list():
    return {"ok": True, "data": mapping_list()}


@router.put("/api/registry/mappings/{mid}")
def registry_mappings_upsert(mid: str, payload: Dict[str, Any]):
    result = mapping_upsert(mid, payload)
    return {"ok": True, "data": result}


@router.delete("/api/registry/mappings/{mid}")
def registry_mappings_delete(mid: str):
    mapping_delete(mid)
    return {"ok": True, "id": mid}


@router.get("/api/registry/channels")
def registry_channels_list():
    return {"ok": True, "data": channel_list()}


@router.put("/api/registry/channels/{cid}")
def registry_channels_upsert(cid: str, payload: Dict[str, Any]):
    result = channel_upsert(cid, payload)
    return {"ok": True, "data": result}


@router.delete("/api/registry/channels/{cid}")
def registry_channels_delete(cid: str):
    channel_delete(cid)
    return {"ok": True, "id": cid}
