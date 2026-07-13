"""Registry — raw array/object responses for UI direct fetch() calls.

The UI calls these endpoints via fetch() and expects:
  GET /api/registry/channels  → raw array of channel objects
  GET /api/registry/mappings  → raw array of mapping objects
  PUT /api/registry/channels/{id} → raw channel object (with 'id' field)
  PUT /api/registry/mappings/{id} → raw mapping object (with 'id' field)
  DELETE → {"ok": true, "id": ...}
"""

from fastapi import APIRouter
from typing import Any, Dict
from core.db import (
    mapping_list, mapping_upsert, mapping_delete,
    channel_list, channel_upsert, channel_delete,
)

router = APIRouter()


def _channel_to_ui(ch: dict) -> dict:
    """Convert DB channel to UI shape (needs 'id' and '_id' fields)."""
    result = dict(ch)
    result["id"] = ch.get("id") or ch.get("chat_id") or ""
    result["registry_id"] = ch.get("id") or ""
    return result


def _mapping_to_ui(m: dict) -> dict:
    """Convert DB mapping to UI shape."""
    result = dict(m)
    result["id"] = m.get("id") or ""
    result["registry_id"] = m.get("id") or ""
    return result


@router.get("/api/registry/channels")
def registry_channels_list():
    """Return raw array — UI: Array.isArray(rows) ? rows.map(normalizeRegistryChannel) : []"""
    channels = channel_list()
    return [_channel_to_ui(ch) for ch in channels]


@router.put("/api/registry/channels/{cid}")
def registry_channels_upsert(cid: str, payload: Dict[str, Any]):
    """Return raw channel object — UI: normalizeRegistryChannel(await r.json())"""
    result = channel_upsert(cid, payload)
    return _channel_to_ui(result)


@router.delete("/api/registry/channels/{cid}")
def registry_channels_delete(cid: str):
    channel_delete(cid)
    return {"ok": True, "id": cid}


@router.get("/api/registry/mappings")
def registry_mappings_list():
    """Return raw array — UI: Array.isArray(rows) ? rows.map(normalizeRegistryMapping) : []"""
    mappings = mapping_list()
    return [_mapping_to_ui(m) for m in mappings]


@router.put("/api/registry/mappings/{mid}")
def registry_mappings_upsert(mid: str, payload: Dict[str, Any]):
    """Return raw mapping object — UI: normalizeRegistryMapping(await r.json())"""
    result = mapping_upsert(mid, payload)
    return _mapping_to_ui(result)


@router.delete("/api/registry/mappings/{mid}")
def registry_mappings_delete(mid: str):
    mapping_delete(mid)
    return {"ok": True, "id": mid}
