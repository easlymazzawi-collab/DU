"""View codes — tạo / resolve / xóa mã xem."""

import random
import string
import time
from fastapi import APIRouter
from pydantic import BaseModel
from typing import Optional
from core.db import (
    view_code_list, view_code_get, view_code_create, view_code_delete,
    view_code_resolve, view_codes_cfg_get, view_codes_cfg_list, view_codes_cfg_put,
)

router = APIRouter()


def _gen_code(prefix: str, suffix_min: int, suffix_max: int) -> str:
    length = random.randint(suffix_min, suffix_max)
    chars  = string.ascii_lowercase + string.digits
    suffix = "".join(random.choices(chars, k=length))
    return f"{prefix}{suffix}" if prefix else suffix


class CreateViewCodeBody(BaseModel):
    type: Optional[str] = "default"
    content_ref: Optional[str] = ""
    bot_id: Optional[str] = ""
    code: Optional[str] = None


class ResolveViewCodeBody(BaseModel):
    code: str
    bot_id: Optional[str] = None


class ViewCodeConfigBody(BaseModel):
    type: str
    prefix: Optional[str] = ""
    suffix_min: Optional[int] = 4
    suffix_max: Optional[int] = 8
    expiry_minutes: Optional[int] = 0
    delete_after_min: Optional[int] = 0
    auto_delete: Optional[bool] = False
    caption: Optional[str] = ""


@router.get("/api/view-codes")
def list_view_codes(status: Optional[str] = None):
    codes = view_code_list(status)
    return {"ok": True, "data": codes, "count": len(codes)}


@router.post("/api/view-codes")
def create_view_code(body: CreateViewCodeBody):
    vtype  = body.type or "default"
    cfg    = view_codes_cfg_get(vtype) or view_codes_cfg_get("default") or {}
    prefix = cfg.get("prefix") or ""
    s_min  = int(cfg.get("suffix_min") or 4)
    s_max  = int(cfg.get("suffix_max") or 8)
    exp_m  = int(cfg.get("expiry_minutes") or 0)

    code = body.code or _gen_code(prefix, s_min, s_max)
    expires_at = time.time() + exp_m * 60 if exp_m > 0 else None
    result = view_code_create(code, vtype, body.content_ref or "", body.bot_id or "", expires_at)
    return {"ok": True, "data": result, "code": code}


@router.get("/api/view-codes/config")
def get_view_codes_config():
    return {"ok": True, "data": view_codes_cfg_list()}


@router.put("/api/view-codes/config")
def put_view_codes_config(payload: ViewCodeConfigBody):
    result = view_codes_cfg_put(payload.type, payload.dict())
    return {"ok": True, "data": result}


@router.post("/api/view-codes/resolve")
def resolve_view_code(body: ResolveViewCodeBody):
    result = view_code_resolve(body.code, body.bot_id)
    if not result:
        return {"ok": False, "error": "Mã không tồn tại hoặc đã hết hạn", "data": None}
    return {"ok": True, "data": result}


@router.get("/api/view-codes/{code}")
def get_view_code(code: str):
    result = view_code_get(code)
    if not result:
        return {"ok": False, "error": "Không tìm thấy mã", "data": None}
    return {"ok": True, "data": result}


@router.delete("/api/view-codes/{code}")
def delete_view_code(code: str):
    view_code_delete(code)
    return {"ok": True, "code": code}
