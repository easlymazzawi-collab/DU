"""Bot config (scope = alias | _all_)."""

from fastapi import APIRouter
from typing import Any, Dict
from core.db import bot_config_list, bot_config_get, bot_config_put, bot_config_delete

router = APIRouter()


@router.get("/api/bot-config")
def list_bot_config():
    return {"ok": True, "data": bot_config_list()}


@router.get("/api/bot-config/{scope}")
def get_bot_config(scope: str):
    cfg = bot_config_get(scope) or {"scope": scope, "cfg": {}}
    return {"ok": True, "data": cfg}


@router.put("/api/bot-config/{scope}")
def put_bot_config(scope: str, payload: Dict[str, Any]):
    result = bot_config_put(scope, payload)
    return {"ok": True, "data": result}


@router.delete("/api/bot-config/{scope}")
def delete_bot_config(scope: str):
    bot_config_delete(scope)
    return {"ok": True, "scope": scope}
