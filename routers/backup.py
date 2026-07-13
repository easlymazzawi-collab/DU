"""Backup — status, run-now, rotate, settings, import/preview."""

import os
import time
import zipfile
import sqlite3
import datetime
from fastapi import APIRouter, UploadFile, File, Header
from pydantic import BaseModel
from typing import Optional
from core.db import backup_settings_get, backup_settings_put, audit_log_add, DB_PATH
from core.state import add_log

router = APIRouter()

BACKUP_DIR = os.getenv("BACKUP_DIR", "data/backups")


class BackupSettingsBody(BaseModel):
    hourly_enabled: Optional[bool] = True
    hourly_times: Optional[str] = "02:30,14:30"
    after_run: Optional[bool] = True
    mode: Optional[str] = "data"


class RotateBody(BaseModel):
    keep_days: Optional[int] = 7


def _list_backup_files():
    if not os.path.isdir(BACKUP_DIR):
        return []
    files = []
    for fname in sorted(os.listdir(BACKUP_DIR), reverse=True):
        if fname.startswith("backup_") and fname.endswith(".zip"):
            fpath = os.path.join(BACKUP_DIR, fname)
            stat = os.stat(fpath)
            files.append({
                "name": fname,
                "size_kb": stat.st_size // 1024,
                "created_at": datetime.datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
            })
    return files


@router.get("/api/backup/status")
def backup_status():
    files = _list_backup_files()
    settings = backup_settings_get()
    return {
        "ok": True,
        "data": {
            "file_count": len(files),
            "last_file": files[0] if files else None,
            "backup_dir": BACKUP_DIR,
            "db_exists": os.path.exists(DB_PATH),
            "settings": settings,
        }
    }


@router.post("/api/backup/run-now")
def backup_run_now():
    os.makedirs(BACKUP_DIR, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y-%m-%d_%H%M")
    zpath = os.path.join(BACKUP_DIR, f"backup_{ts}.zip")

    # Safe DB copy
    tmp_db = os.path.join(BACKUP_DIR, "_tmp.db")
    try:
        if os.path.exists(DB_PATH):
            src = sqlite3.connect(DB_PATH)
            dst = sqlite3.connect(tmp_db)
            with dst:
                src.backup(dst)
            src.close()
            dst.close()

        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
            if os.path.exists(tmp_db):
                z.write(tmp_db, arcname="upbain.db")
            # Add data files
            data_dir = "data"
            for fname in ["channels.json", "folders.json", "topic_map.txt",
                          "topic_rr.json", "failed_msgs.json"]:
                fpath = os.path.join(data_dir, fname)
                if os.path.exists(fpath):
                    z.write(fpath, arcname=fname)

        add_log("INFO", f"Backup tạo: {os.path.basename(zpath)}", "backup")
        audit_log_add("backup.run", f"file={os.path.basename(zpath)}")
        return {"ok": True, "path": zpath, "file": os.path.basename(zpath)}
    except Exception as e:
        add_log("ERROR", f"Backup lỗi: {e}", "backup")
        return {"ok": False, "error": str(e)}
    finally:
        if os.path.exists(tmp_db):
            try:
                os.remove(tmp_db)
            except Exception:
                pass


@router.post("/api/backup/rotate")
def backup_rotate(body: RotateBody):
    keep_days = body.keep_days or 7
    cutoff = time.time() - keep_days * 86400
    removed = []
    for fname in _list_backup_files():
        fpath = os.path.join(BACKUP_DIR, fname["name"])
        try:
            if os.path.getmtime(fpath) < cutoff:
                os.remove(fpath)
                removed.append(fname["name"])
        except Exception:
            pass
    return {"ok": True, "removed": removed, "count": len(removed)}


@router.get("/api/backup/settings")
def get_backup_settings():
    return {"ok": True, "data": backup_settings_get()}


@router.put("/api/backup/settings")
def put_backup_settings(body: BackupSettingsBody):
    result = backup_settings_put(body.dict(exclude_none=True))
    return {"ok": True, "data": result}


@router.post("/api/backup/preview")
async def backup_preview(file: UploadFile = File(...)):
    """Preview nội dung file backup ZIP."""
    try:
        content = await file.read()
        import io
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            names = z.namelist()
        return {"ok": True, "files": names, "count": len(names)}
    except Exception as e:
        return {"ok": False, "error": str(e)}


@router.post("/api/backup/import")
async def backup_import(
    file: UploadFile = File(...),
    x_confirm_import: Optional[str] = Header(None, alias="X-Confirm-Import"),
):
    """Import data từ file backup ZIP."""
    if x_confirm_import != "true":
        return {"ok": False, "error": "Cần header X-Confirm-Import: true để xác nhận"}
    try:
        content = await file.read()
        import io
        imported = []
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            for name in z.namelist():
                if name.endswith(".json"):
                    data = z.read(name).decode("utf-8")
                    out_path = os.path.join("data", os.path.basename(name))
                    os.makedirs("data", exist_ok=True)
                    with open(out_path, "w", encoding="utf-8") as f:
                        f.write(data)
                    imported.append(name)
        add_log("INFO", f"Import xong: {', '.join(imported)}", "backup")
        return {"ok": True, "imported": imported}
    except Exception as e:
        return {"ok": False, "error": str(e)}
