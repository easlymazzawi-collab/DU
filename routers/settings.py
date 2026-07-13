"""Settings — env variables + restart runtime."""

import os
from fastapi import APIRouter
from pydantic import BaseModel
from typing import Dict, Any, Optional, List
from core.state import add_log, runtime_stop, runtime_start
from core.db import audit_log_add

router = APIRouter()


class EnvPutBody(BaseModel):
    updates: Dict[str, str] = {}


ENV_KEYS_DISPLAY = [
    "API_ID", "API_HASH", "INTERMEDIATE_CHAT", "ADS_CHAT",
    "BOT_TOKEN", "DB_PATH",
]
ENV_SENSITIVE = {"API_HASH", "BOT_TOKEN"}


@router.get("/api/settings/env")
def get_env():
    """Trả về các biến môi trường hiện tại (che giá trị nhạy cảm)."""
    result = []
    for key in ENV_KEYS_DISPLAY:
        val = os.getenv(key, "")
        masked = val[:4] + "****" if key in ENV_SENSITIVE and val else val
        result.append({
            "key": key,
            "value": val,
            "masked": masked,
            "sensitive": key in ENV_SENSITIVE,
        })
    # Also return from .env file if exists
    env_path = os.getenv("ENV_FILE", ".env")
    if os.path.exists(env_path):
        with open(env_path, "r", encoding="utf-8") as f:
            for line in f.read().splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" in line:
                    k, _, v = line.partition("=")
                    k = k.strip()
                    if k not in [r["key"] for r in result]:
                        masked = v[:4] + "****" if k in ENV_SENSITIVE and v else v
                        result.append({
                            "key": k, "value": v,
                            "masked": masked, "sensitive": k in ENV_SENSITIVE
                        })
    return {"ok": True, "data": result}


@router.put("/api/settings/env")
def put_env(body: EnvPutBody):
    """Update .env file với các giá trị mới."""
    env_path = os.getenv("ENV_FILE", ".env")
    updates = body.updates

    try:
        lines = []
        if os.path.exists(env_path):
            with open(env_path, "r", encoding="utf-8") as f:
                lines = f.read().splitlines()

        updated_keys = set()
        new_lines = []
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("#") or not stripped:
                new_lines.append(line)
                continue
            if "=" in stripped:
                k = stripped.split("=")[0].strip()
                if k in updates:
                    new_lines.append(f"{k}={updates[k]}")
                    updated_keys.add(k)
                    os.environ[k] = updates[k]
                else:
                    new_lines.append(line)

        for k, v in updates.items():
            if k not in updated_keys:
                new_lines.append(f"{k}={v}")
                os.environ[k] = v

        os.makedirs(os.path.dirname(env_path) if os.path.dirname(env_path) else ".", exist_ok=True)
        with open(env_path, "w", encoding="utf-8") as f:
            f.write("\n".join(new_lines) + "\n")

        audit_log_add("settings.env.update", f"Keys: {', '.join(updates.keys())}")
        add_log("INFO", f"Đã cập nhật .env: {', '.join(updates.keys())}", "settings")
        return {"ok": True, "updated": list(updates.keys())}
    except Exception as e:
        return {"ok": False, "error": str(e)}


@router.post("/api/settings/restart-runtime")
def restart_runtime():
    runtime_stop()
    runtime_start()
    add_log("INFO", "Runtime đã restart", "settings")
    return {"ok": True}
