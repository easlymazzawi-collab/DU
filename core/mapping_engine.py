"""
core/mapping_engine.py — Mapping V2 engine

Mapping V2 schema:
  source_raw:         nguồn bài (channel id/username/link)
  topic_id:           topic id nếu nguồn là forum
  destinations_json:  [[group1_chan1, group1_chan2], [group2_chan1]] — nhóm round-robin
  dest_main:          legacy dest (single)
  ads_mode:           ads|noads|ads_final
  media_sort:         hint|xdone|zdone
  cursor_msg_id:      ID bài tiếp theo sẽ forward (per-mapping)
  rr_index:           nhóm đích hiện tại (con trỏ round-robin, per-mapping)
  order_index:        thứ tự chạy trong scheduler
  bot_tokens_json:    list bot token riêng của mapping này
  bot_join_channel:   kênh force-join riêng của mapping này

Round-robin 2 tầng:
  Tầng 1 — xoay nhóm: rr_index++, mỗi lượt chỉ chọn 1 nhóm
  Tầng 2 — tỏa ra: nhóm được chọn → forward hết tất cả kênh trong nhóm

Nhiều mapping trùng nguồn: cho phép, con trỏ độc lập per-mapping.
"""

import json
import logging
from typing import Optional

from core.db import get_conn, now_ts

logger = logging.getLogger(__name__)


# ─── Helpers ──────────────────────────────────────────────────────────────────

def _parse_destinations(mapping: dict) -> list[list[str]]:
    """
    Lấy danh sách nhóm đích.
    destinations_json = [[grp1_ch1, grp1_ch2], [grp2_ch1]]
    Nếu trống → fallback về dest_main
    """
    raw = mapping.get("destinations_json") or "[]"
    try:
        groups = json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        groups = []

    if not groups:
        # Legacy: fallback về dest_main + dest_extra
        main = mapping.get("dest_main") or ""
        extra = json.loads(mapping.get("dest_extra_json") or "[]") if mapping.get("dest_extra_json") else []
        if main:
            # Tất cả dests trong 1 nhóm duy nhất (không round-robin)
            all_dests = [main] + [e for e in extra if isinstance(e, str)]
            groups = [all_dests]

    # Chuẩn hóa: mỗi nhóm là list of string
    result = []
    for g in groups:
        if isinstance(g, str):
            result.append([g])
        elif isinstance(g, list):
            result.append([str(ch) for ch in g if ch])
    return [g for g in result if g]


def pick_next_destinations(mapping: dict) -> tuple[list[str], int]:
    """
    Chọn nhóm đích kế tiếp theo round-robin.
    Returns: (list_of_channels_in_group, new_rr_index)
    """
    groups    = _parse_destinations(mapping)
    if not groups:
        return [], 0

    n         = len(groups)
    rr_index  = int(mapping.get("rr_index") or 0)
    chosen    = groups[rr_index % n]
    next_idx  = (rr_index + 1) % n
    return chosen, next_idx


def advance_rr_cursor(mapping_id: str, new_rr_index: int, new_cursor_msg_id: Optional[int] = None):
    """Lưu con trỏ round-robin + cursor bài tiếp theo vào DB."""
    conn = get_conn()
    if new_cursor_msg_id is not None:
        conn.execute("""
            UPDATE mappings SET rr_index=?, cursor_msg_id=?, updated_at=? WHERE id=?
        """, (new_rr_index, new_cursor_msg_id, now_ts(), mapping_id))
    else:
        conn.execute("""
            UPDATE mappings SET rr_index=?, updated_at=? WHERE id=?
        """, (new_rr_index, now_ts(), mapping_id))
    conn.commit()
    conn.close()


def get_cursor(mapping_id: str) -> int:
    """Lấy cursor_msg_id hiện tại."""
    conn = get_conn()
    row  = conn.execute(
        "SELECT cursor_msg_id FROM mappings WHERE id=?", (mapping_id,)
    ).fetchone()
    conn.close()
    return int(row["cursor_msg_id"]) if row and row["cursor_msg_id"] else 0


def update_cursor(mapping_id: str, msg_id: int):
    """Cập nhật cursor sau mỗi lượt up."""
    conn = get_conn()
    conn.execute(
        "UPDATE mappings SET cursor_msg_id=?, updated_at=? WHERE id=?",
        (msg_id, now_ts(), mapping_id)
    )
    conn.commit()
    conn.close()


# ─── List mappings (sorted by order_index) ────────────────────────────────────

def get_active_mappings_ordered() -> list[dict]:
    """Lấy mappings enabled, theo thứ tự order_index (tuần tự scheduler)."""
    conn = get_conn()
    rows = conn.execute("""
        SELECT * FROM mappings
        WHERE enabled='active'
        ORDER BY order_index ASC, created_at ASC
    """).fetchall()
    conn.close()
    result = []
    for r in rows:
        d = dict(r)
        d["dest_extra"]    = json.loads(d.get("dest_extra_json") or "[]")
        d["bot_tokens"]    = json.loads(d.get("bot_tokens_json") or "[]")
        d["groups"]        = _parse_destinations(d)
        result.append(d)
    return result


def upsert_mapping_v2(mapping_id: str, data: dict) -> dict:
    """Upsert mapping V2 với destinations_json, ads_mode, order_index."""
    from core.db import mapping_upsert
    # Chuẩn hóa destinations_json
    destinations = data.get("destinations") or data.get("groups")
    if destinations and isinstance(destinations, list):
        data["destinations_json"] = json.dumps(destinations)
    elif not data.get("destinations_json"):
        data["destinations_json"] = "[]"

    result = mapping_upsert(mapping_id, data)

    # Cập nhật thêm các cột V2
    conn = get_conn()
    conn.execute("""
        UPDATE mappings SET
            ads_mode=?,
            cursor_msg_id=?,
            rr_index=?,
            order_index=?,
            destinations_json=?,
            topic_id=?,
            updated_at=?
        WHERE id=?
    """, (
        data.get("ads_mode") or data.get("branch") or "ads",
        int(data.get("cursor_msg_id") or 0),
        int(data.get("rr_index") or 0),
        int(data.get("order_index") or 0),
        data.get("destinations_json") or "[]",
        data.get("topic_id") or "",
        now_ts(),
        mapping_id,
    ))
    conn.commit()
    conn.close()
    return result


# ─── Bot token selection ───────────────────────────────────────────────────────

def get_bot_token_for_mapping(mapping: dict) -> str:
    """
    Lấy bot token cho mapping này.
    Ưu tiên: bot_tokens_json[0] → global BOT_TOKEN
    """
    import os
    tokens = mapping.get("bot_tokens") or json.loads(mapping.get("bot_tokens_json") or "[]")
    if tokens and tokens[0]:
        return tokens[0]
    # Fallback global
    try:
        from core.db import bot_config_get
        cfg = bot_config_get("_all_")
        if cfg:
            t = (cfg.get("cfg") or {}).get("bot_token") or ""
            if t:
                return t
    except Exception:
        pass
    return os.getenv("BOT_TOKEN", "")


def get_join_channel_for_mapping(mapping: dict) -> str:
    """
    Kênh force-join cho mapping này.
    Ưu tiên: bot_join_channel (per-mapping) → global force_join_channel
    """
    import os
    per = mapping.get("bot_join_channel") or ""
    if per:
        return per
    try:
        from core.db import bot_config_get
        cfg = bot_config_get("_all_")
        if cfg:
            g = (cfg.get("cfg") or {}).get("force_join_channel") or ""
            if g:
                return g
    except Exception:
        pass
    return os.getenv("FORCE_JOIN_CHANNEL", "")
