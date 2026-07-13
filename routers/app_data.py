"""App data — generic key/value store cho FE persistence."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Any
from core.db import app_data_list, app_data_get, app_data_put, app_data_delete

router = APIRouter()


class AppDataBody(BaseModel):
    value: Any = None


@router.get("/api/app-data")
def list_app_data():
    data = app_data_list()
    return {"ok": True, "data": data}


@router.get("/api/app-data/{key}")
def get_app_data(key: str):
    value = app_data_get(key)
    found = value is not None
    return {"ok": True, "key": key, "value": value, "found": found}


@router.put("/api/app-data/{key}")
def put_app_data(key: str, body: AppDataBody):
    result = app_data_put(key, body.value)
    return {"ok": True, **result}


@router.delete("/api/app-data/{key}")
def delete_app_data(key: str):
    app_data_delete(key)
    return {"ok": True, "key": key}
