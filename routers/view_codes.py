"""
View codes — đúng response shape mà UI (app.bundle.js) expect:

  GET  /api/view-codes             → raw array of active codes
  POST /api/view-codes             → {ok, code, view_code, ...}
  GET  /api/view-codes/config?content_type=all  → dict keyed by type
  GET  /api/view-codes/config?content_type=today → single config object
  PUT  /api/view-codes/config      → save config
  POST /api/view-codes/resolve     → {ok, data}
  GET  /api/view-codes/{code}      → single code object
  DELETE /api/view-codes/{code}    → {ok}
"""

import random
import string
import time
from fastapi import APIRouter, Request
from pydantic import BaseModel
from typing import Optional
from core.db import (
    view_code_list, view_code_get, view_code_create, view_code_delete,
    view_code_resolve, view_codes_cfg_get, view_codes_cfg_list, view_codes_cfg_put,
)

router = APIRouter()

_CONTENT_TYPES = ("default", "today", "archive", "file_link", "broadcast")

_FALLBACK_CFG = {
    "prefix": "vnkong", "suffix_min": 4, "suffix_max": 8,
    "expiry_minutes": 0, "auto_delete": False, "delete_after_min": 0,
    "caption": "", "expiry_mode": "fixed",
}


def _gen_code(prefix: str, s_min: int, s_max: int) -> str:
    chars  = string.ascii_lowercase + string.digits
    suffix = "".join(random.choices(chars, k=random.randint(s_min, s_max)))
    return f"{prefix}{suffix}" if prefix else suffix


def _cfg_to_ui(row: dict) -> dict:
    """Chuẩn hóa config object cho UI."""
    return {
        "prefix":          row.get("prefix") or "vnkong",
        "suffix_min":      int(row.get("suffix_min") or 4),
        "suffix_max":      int(row.get("suffix_max") or 8),
        "expiry_minutes":  int(row.get("expiry_minutes") or 0),
        "auto_delete":     bool(row.get("auto_delete")),
        "delete_after_min": int(row.get("delete_after_min") or 0),
        "caption":         row.get("caption") or "",
        "expiry_mode":     row.get("expiry_mode") or "fixed",
    }


# ─── GET /api/view-codes → raw array ─────────────────────────────────────────

@router.get("/api/view-codes")
def list_view_codes(status: Optional[str] = None):
    """UI expects: Array.isArray(codes) — return raw array."""
    codes = view_code_list(status)
    return codes  # raw array


# ─── GET /api/view-codes/config ──────────────────────────────────────────────

@router.get("/api/view-codes/config")
def get_view_codes_config(content_type: Optional[str] = None):
    """
    ?content_type=all  → dict {default:{...}, today:{...}, ...}
    ?content_type=today → single config object
    (no param)         → same as all
    """
    if content_type and content_type != "all":
        # Single config
        row = view_codes_cfg_get(content_type) or _FALLBACK_CFG
        return _cfg_to_ui(row)

    # All configs keyed by type
    all_rows = view_codes_cfg_list()
    result   = {ct: dict(_FALLBACK_CFG) for ct in _CONTENT_TYPES}
    for row in all_rows:
        t = row.get("type") or row.get("function_type") or "default"
        if t in result:
            result[t] = _cfg_to_ui(row)

    # Also include per-function vcode_config
    try:
        from core.content_store import get_vcode_config
        for ct in _CONTENT_TYPES:
            vcfg = get_vcode_config(ct)
            if vcfg:
                result[ct] = {
                    "prefix":           vcfg.get("prefix") or "vnkong",
                    "suffix_min":       int(vcfg.get("suffix_min") or 4),
                    "suffix_max":       int(vcfg.get("suffix_max") or 8),
                    "expiry_minutes":   int(vcfg.get("expiry_minutes") or 0),
                    "auto_delete":      bool(vcfg.get("auto_delete")),
                    "delete_after_min": int(vcfg.get("delete_after_min") or 0),
                    "caption":          vcfg.get("caption_template") or "",
                    "expiry_mode":      vcfg.get("expiry_mode") or "fixed",
                }
    except Exception:
        pass

    return result


@router.put("/api/view-codes/config")
async def put_view_codes_config(request: Request):
    """
    PUT /api/view-codes/config
    Body: {content_type, ...config fields}
    """
    payload = await request.json()
    ct      = payload.get("content_type") or payload.get("type") or "default"
    result  = view_codes_cfg_put(ct, payload)
    # Also save to vcode_config table
    try:
        from core.content_store import save_vcode_config
        save_vcode_config(ct, {
            "prefix":          payload.get("prefix") or "vnkong",
            "suffix_min":      payload.get("suffix_min", 4),
            "suffix_max":      payload.get("suffix_max", 8),
            "expiry_minutes":  payload.get("expiry_minutes", 0),
            "auto_delete":     payload.get("auto_delete", False),
            "delete_after_min": payload.get("delete_after_min", 0),
            "caption_template": payload.get("caption") or "",
            "expiry_mode":     payload.get("expiry_mode") or "fixed",
        })
    except Exception:
        pass
    return {"ok": True, "config": _cfg_to_ui(result), "content_type": ct}


# ─── POST /api/view-codes ─────────────────────────────────────────────────────

@router.post("/api/view-codes")
async def create_view_code(request: Request):
    body   = await request.json()
    vtype  = body.get("type") or body.get("content_type") or "default"
    cfg    = view_codes_cfg_get(vtype) or _FALLBACK_CFG
    prefix = cfg.get("prefix") or "vnkong"
    s_min  = int(cfg.get("suffix_min") or 4)
    s_max  = int(cfg.get("suffix_max") or 8)
    exp_m  = int(cfg.get("expiry_minutes") or 0)

    code       = body.get("code") or _gen_code(prefix, s_min, s_max)
    expires_at = time.time() + exp_m * 60 if exp_m > 0 else None

    result = view_code_create(
        code, vtype,
        body.get("content_ref") or body.get("item_id") or "",
        body.get("bot_id") or "",
        expires_at,
    )
    return {"ok": True, "data": result, "code": code}


# ─── POST /api/view-codes/resolve ────────────────────────────────────────────

class ResolveBody(BaseModel):
    code: str
    bot_id: Optional[str] = None


@router.post("/api/view-codes/resolve")
def resolve_view_code(body: ResolveBody):
    # Try new content_store first
    try:
        from core.content_store import resolve_handle
        record = resolve_handle(body.code)
        if record:
            return {"ok": True, "data": record, "found": True}
    except Exception:
        pass
    # Fallback legacy
    result = view_code_resolve(body.code, body.bot_id)
    if not result:
        return {"ok": False, "error": "Mã không tồn tại hoặc đã hết hạn", "data": None}
    return {"ok": True, "data": result, "found": True}


# ─── GET /api/view-codes/{code} ───────────────────────────────────────────────

@router.get("/api/view-codes/{code}")
def get_view_code(code: str):
    # Skip if path is "config" or "resolve"
    if code in ("config", "resolve"):
        return {"ok": False, "error": "Invalid path"}
    result = view_code_get(code)
    if not result:
        return {"ok": False, "error": "Không tìm thấy mã", "data": None}
    return {"ok": True, "data": result}


# ─── DELETE /api/view-codes/{code} ───────────────────────────────────────────

@router.delete("/api/view-codes/{code}")
def delete_view_code(code: str):
    view_code_delete(code)
    # Also deactivate in access_handles
    try:
        from core.content_store import delete_handle
        delete_handle(code)
    except Exception:
        pass
    return {"ok": True, "code": code}
