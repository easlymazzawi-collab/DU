"""
core/forwarder.py — Batch forward engine
Port trực tiếp từ v30autoxep_co_all CHECK.py v20

Features:
  - Batch 50 msg/call via raw ForwardMessages (drop_author=True)
  - TokenBucket rate limiter: 10 req/s global
  - FloodWait global gate: tất cả coroutine chờ chung
  - Album detection: gom ids album trước khi batch
  - Dead channel: tự phát hiện + mark is_dead=1 trong DB
  - Build sequence: ads|noads|zdone|xdone|hint
  - Multi-channel concurrent: semaphore 2
  - Retry 6 lần với exponential backoff
"""

import asyncio
import copy
import random
import time
import logging
from typing import Optional

from core.state import add_log

logger = logging.getLogger(__name__)

# ─── Constants (từ v30) ───────────────────────────────────────────────────────
FWD_BASE_DELAY_SEC          = 1.5
FWD_JITTER_SEC              = 0.5
FWD_MAX_RETRY               = 6
FWD_BETWEEN_CHANNELS_SEC    = 2.0
FWD_MAX_CONCURRENT_CHANNELS = 2
FWD_BATCH_SIZE              = 50
FWD_BATCH_MIN_DELAY         = 1.0
FWD_GLOBAL_RATE             = 10.0
FWD_GLOBAL_BURST            = 15

# ─── TokenBucket (từ v30 / asmtoki) ──────────────────────────────────────────

class TokenBucket:
    def __init__(self, rate: float, capacity: float):
        self.rate     = rate
        self.capacity = capacity
        self.tokens   = capacity
        self.last     = time.monotonic()
        self.lock     = asyncio.Lock()

    async def acquire(self, n: float = 1.0):
        async with self.lock:
            now     = time.monotonic()
            elapsed = now - self.last
            self.tokens = min(self.capacity, self.tokens + elapsed * self.rate)
            self.last   = now
            if self.tokens >= n:
                self.tokens -= n
                return
            need = n - self.tokens
            wait = need / self.rate
            self.tokens = 0
            self.last   = now + wait
        await asyncio.sleep(wait)


# ─── Global flood gate ────────────────────────────────────────────────────────

_flood_gate  = asyncio.Lock()
_flood_until = 0.0


async def flood_wait_globally(seconds: float, source: str = ""):
    global _flood_until
    async with _flood_gate:
        now       = time.monotonic()
        remaining = _flood_until - now
        if remaining > 0:
            add_log("WARN", f"[{source}] flood gate đang chờ {remaining:.0f}s", "flood")
            await asyncio.sleep(remaining)
            return
        _flood_until = time.monotonic() + seconds
        add_log("WARN", f"[{source}] FloodWait toàn cục {seconds:.0f}s", "flood")
        await asyncio.sleep(seconds)
        _flood_until = 0.0


# ─── Error categories ─────────────────────────────────────────────────────────

def _is_dead_error(e: Exception) -> bool:
    name = type(e).__name__
    return any(x in name for x in [
        "ChannelInvalid", "ChannelPrivate", "PeerIdInvalid",
        "UserBannedInChannel", "ChatNotFound",
    ])


def _is_skip_error(e: Exception) -> bool:
    name = type(e).__name__
    return any(x in name for x in ["ChatWriteForbidden", "ChatAdminRequired"])


# ─── Raw batch forward ────────────────────────────────────────────────────────

async def _raw_forward(client, from_peer, to_peer, ids: list):
    """ForwardMessages với drop_author=True (ẩn tên)."""
    from pyrogram.raw import functions
    await client.invoke(
        functions.messages.ForwardMessages(
            from_peer   = from_peer,
            to_peer     = to_peer,
            id          = ids,
            drop_author = True,
            random_id   = [random.randint(0, 2**63) for _ in ids],
            silent      = False,
        )
    )


async def _try_batch_raw(client, from_peer, to_peer, ids: list,
                          bucket: TokenBucket, last_ts: list):
    """
    Gửi 1 batch. Lỗi > 1 msg → split đôi retry.
    Returns: (ok_ids, fail_ids, dead_err | None)
    """
    if not ids:
        return [], [], None

    while True:
        elapsed = time.monotonic() - last_ts[0]
        gap     = FWD_BATCH_MIN_DELAY + random.uniform(0, 0.3)
        if elapsed < gap:
            await asyncio.sleep(gap - elapsed)

        await bucket.acquire(1)
        last_ts[0] = time.monotonic()

        # flood gate check
        while True:
            remain = _flood_until - time.monotonic()
            if remain <= 0:
                break
            await asyncio.sleep(remain)

        try:
            await _raw_forward(client, from_peer, to_peer, ids)
            return list(ids), [], None

        except Exception as e:
            if "FloodWait" in type(e).__name__:
                wait = getattr(e, "value", 30) + 3
                add_log("WARN", f"FloodWait {wait}s (batch={len(ids)})", "flood")
                await flood_wait_globally(wait, source="batch_raw")
                continue

            if _is_dead_error(e):
                return [], list(ids), f"{type(e).__name__}: {str(e)[:80]}"

            if _is_skip_error(e):
                return [], list(ids), f"SKIP:{type(e).__name__}"

            if len(ids) > 1:
                mid = len(ids) // 2
                lok, lf, ld = await _try_batch_raw(client, from_peer, to_peer, ids[:mid], bucket, last_ts)
                if ld:
                    return lok, lf + ids[mid:], ld
                rok, rf, rd = await _try_batch_raw(client, from_peer, to_peer, ids[mid:], bucket, last_ts)
                return lok + rok, lf + rf, rd

            add_log("ERROR", f"id={ids[0]} fail: {type(e).__name__}: {str(e)[:80]}", "forwarder")
            return [], list(ids), None


# ─── Forward sequence → 1 kênh (BATCH MODE) ──────────────────────────────────

async def forward_sequence_to_channel(client, target_id: int, sequence: list):
    """
    Batch-forward sequence tới target_id.
    sequence: list[(src_chat_id, msg_id)]
    Returns: (sent_count, failed_items, dead_reason | None)
    """
    try:
        to_peer = await client.resolve_peer(target_id)
    except Exception as e:
        if _is_dead_error(e):
            return 0, list(sequence), str(e)
        return 0, list(sequence), None

    peer_cache = {}

    async def get_peer(chat_id):
        if chat_id not in peer_cache:
            peer_cache[chat_id] = await client.resolve_peer(chat_id)
        return peer_cache[chat_id]

    bucket  = TokenBucket(FWD_GLOBAL_RATE, FWD_GLOBAL_BURST)
    last_ts = [0.0]

    # ── Bước 1: Expand sequence (album detection) ─────────────────────────────
    expanded     = []
    seen_groups  = set()
    failed_items = []
    dead_reason  = None

    for seq_item in sequence:
        src_chat, msg_id = seq_item
        last_err  = None
        item_done = False

        for attempt in range(FWD_MAX_RETRY):
            # flood gate
            while True:
                remain = _flood_until - time.monotonic()
                if remain <= 0:
                    break
                await asyncio.sleep(remain)

            try:
                msg = await client.get_messages(src_chat, msg_id)

                if msg.empty:
                    if attempt < FWD_MAX_RETRY - 1:
                        await asyncio.sleep(3)
                        last_err = Exception("msg.empty")
                        continue
                    item_done = True
                    break

                if msg.media_group_id:
                    key = (src_chat, msg.media_group_id)
                    if key in seen_groups:
                        item_done = True
                        break
                    seen_groups.add(key)
                    album = await client.get_media_group(src_chat, msg_id)
                    ids   = [m.id for m in album]
                    if ids:
                        expanded.append((src_chat, ids, seq_item))
                    item_done = True
                    break
                else:
                    expanded.append((src_chat, [msg_id], seq_item))
                    item_done = True
                    break

            except Exception as e:
                if "FloodWait" in type(e).__name__:
                    wait = getattr(e, "value", 30) + 3
                    await flood_wait_globally(wait, source=f"expand ch={target_id}")
                    last_err = e
                    continue
                if _is_dead_error(e):
                    dead_reason = f"{type(e).__name__}: {str(e)[:80]}"
                    already = {ex[2] for ex in expanded}
                    remaining = [s for s in sequence if s not in already and s != seq_item]
                    return 0, failed_items + [seq_item] + remaining, dead_reason
                if _is_skip_error(e):
                    return 0, [], None
                last_err = e
                backoff  = 2 * (attempt + 1) + random.uniform(0, 1.5)
                await asyncio.sleep(backoff)

        if not item_done:
            failed_items.append(seq_item)

    # ── Bước 2: Gom msgs liên tiếp cùng src_chat ─────────────────────────────
    groups: list = []
    for src_chat, ids, orig in expanded:
        if groups and groups[-1][0] == src_chat:
            groups[-1][1].append((ids, orig))
        else:
            groups.append((src_chat, [(ids, orig)]))

    # ── Bước 3: Batch-forward từng group ─────────────────────────────────────
    sent_count = 0

    for g_idx, (src_chat, items) in enumerate(groups):
        try:
            from_peer = await get_peer(src_chat)
        except Exception as e:
            if _is_dead_error(e):
                dead_reason = str(e)
                leftover = [orig for _, orig in items]
                for _, rem in groups[g_idx + 1:]:
                    leftover += [orig for _, orig in rem]
                return sent_count, failed_items + leftover, dead_reason
            continue

        all_ids    = [mid for ids, _orig in items for mid in ids]
        id_to_orig = {mid: orig for ids, orig in items for mid in ids}

        for batch_start in range(0, len(all_ids), FWD_BATCH_SIZE):
            batch = all_ids[batch_start : batch_start + FWD_BATCH_SIZE]

            ok_ids, fail_ids, dead_err = await _try_batch_raw(
                client, from_peer, to_peer, batch, bucket, last_ts
            )
            sent_count += len(ok_ids)
            add_log(
                "INFO" if not fail_ids else "WARN",
                f"batch×{len(batch)} ok={len(ok_ids)} fail={len(fail_ids)} → ch={target_id}",
                "forwarder",
            )

            if dead_err:
                is_dead = not dead_err.startswith("SKIP:")
                dead_reason = dead_err if is_dead else None
                remaining_ids  = set(fail_ids) | set(all_ids[batch_start + FWD_BATCH_SIZE:])
                leftover_origs = []
                seen_origs: set = set()
                for mid in remaining_ids:
                    orig = id_to_orig.get(mid)
                    if orig and id(orig) not in seen_origs:
                        leftover_origs.append(orig)
                        seen_origs.add(id(orig))
                for _, rem_items in groups[g_idx + 1:]:
                    for _, orig in rem_items:
                        if id(orig) not in seen_origs:
                            leftover_origs.append(orig)
                            seen_origs.add(id(orig))
                return sent_count, failed_items + leftover_origs, dead_reason

            for fid in fail_ids:
                orig = id_to_orig.get(fid)
                if orig and orig not in failed_items:
                    failed_items.append(orig)

    return sent_count, failed_items, dead_reason


# ─── Build sequence (ads/noads/zdone/xdone/hint) ─────────────────────────────

def build_sequence(content_msgs: list, ads_msgs: list,
                   content_chat: int, ads_chat: int,
                   mode: str = "hint") -> list:
    """
    Trả về sequence: list[(chat_id, msg_id)]
    mode: hint (mặc định theo gợi ý) | noads | zdone | xdone
    """
    n     = len(content_msgs)
    n_ads = len(ads_msgs)

    if mode == "noads" or n_ads == 0:
        return [(content_chat, mid) for mid in content_msgs]

    ads_queue = list(ads_msgs)
    sequence  = []
    ai        = 0

    def take_ads(count: int):
        nonlocal ai
        taken = []
        for _ in range(count):
            if ai >= len(ads_queue):
                break
            taken.append((ads_chat, ads_queue[ai]))
            ai += 1
        return taken

    if mode in ("hint", "normal", "ads"):
        if n <= 1:
            sequence = [(content_chat, mid) for mid in content_msgs]
        else:
            groups      = n_ads + 1
            base, extra = divmod(n, groups)
            sizes       = [base + (1 if g < extra else 0) for g in range(groups)]
            ci = 0
            for g, size in enumerate(sizes):
                for _ in range(size):
                    if ci < n:
                        sequence.append((content_chat, content_msgs[ci]))
                        ci += 1
                if g < groups - 1:
                    sequence.extend(take_ads(1))

    elif mode == "xdone":
        total       = len(ads_queue)
        base, extra = divmod(total, max(1, n - 1)) if n > 1 else (0, 0)
        for i, mid in enumerate(content_msgs):
            sequence.append((content_chat, mid))
            if i < n - 1:
                sequence.extend(take_ads(base + (1 if i < extra else 0)))

    elif mode == "zdone":
        base, extra = divmod(len(ads_queue), max(1, n))
        for i, mid in enumerate(content_msgs):
            sequence.extend(take_ads(base + (1 if i < extra else 0)))
            sequence.append((content_chat, mid))

    return sequence


# ─── Forward Job: 1 mapping → N kênh đích ────────────────────────────────────

async def run_mapping_job(client, mapping: dict, stop_event: asyncio.Event | None = None):
    """
    Chạy 1 mapping hoàn chỉnh:
      1. Đọc content msgs từ source
      2. Đọc ads msgs từ ads_chat
      3. Build sequence theo branch
      4. Forward sequence tới tất cả kênh đích (concurrent 2)
    """
    from core.db import channel_list, channel_upsert, ads_source_list, log_forward_action

    src_raw    = mapping.get("source_raw") or ""
    dest_main  = mapping.get("dest_main") or ""
    branch     = mapping.get("branch") or "ads"
    target_med = int(mapping.get("target_media") or 0)
    target_pos = int(mapping.get("target_posts") or 0)

    if not src_raw or not dest_main:
        add_log("WARN", f"Mapping thiếu source/dest, bỏ qua", "forwarder")
        return

    add_log("INFO", f"Bắt đầu mapping: {src_raw} → {dest_main} [{branch}]", "forwarder")

    # ── Lấy content messages từ source ────────────────────────────────────────
    content_msgs = []
    try:
        async for msg in client.get_chat_history(src_raw, limit=target_med or target_pos or 50):
            if stop_event and stop_event.is_set():
                break
            if not msg.empty and not msg.service:
                content_msgs.append(msg.id)
        content_msgs.reverse()  # oldest first
        add_log("INFO", f"Đọc {len(content_msgs)} bài từ {src_raw}", "forwarder")
    except Exception as e:
        add_log("ERROR", f"Không đọc được source {src_raw}: {e}", "forwarder")
        return

    if not content_msgs:
        add_log("WARN", f"Source {src_raw} không có bài, bỏ qua", "forwarder")
        return

    # ── Lấy ads messages ──────────────────────────────────────────────────────
    ads_msgs  = []
    ads_chat  = None
    if branch != "noads":
        sources = ads_source_list()
        if sources:
            ads_src = sources[0]  # chỉ dùng nguồn ads đầu tiên
            ads_chat_raw = ads_src.get("source_raw") or ""
            try:
                async for msg in client.get_chat_history(ads_chat_raw, limit=200):
                    if not msg.empty and not msg.service:
                        ads_msgs.append(msg.id)
                ads_msgs.reverse()
                try:
                    chat_obj = await client.get_chat(ads_chat_raw)
                    ads_chat = chat_obj.id
                except Exception:
                    ads_chat = ads_chat_raw
                add_log("INFO", f"Đọc {len(ads_msgs)} ads từ {ads_chat_raw}", "forwarder")
            except Exception as e:
                add_log("WARN", f"Không đọc được ads {ads_chat_raw}: {e}", "forwarder")

    # ── Resolve source chat id ────────────────────────────────────────────────
    try:
        src_chat_obj = await client.get_chat(src_raw)
        src_chat_id  = src_chat_obj.id
    except Exception as e:
        add_log("ERROR", f"Không resolve source chat {src_raw}: {e}", "forwarder")
        return

    # ── Build sequence ────────────────────────────────────────────────────────
    seq_mode = {
        "ads": "hint",
        "noads": "noads",
        "ads + final": "hint",
        "zdone": "zdone",
        "xdone": "xdone",
    }.get(branch, "hint")

    sequence = build_sequence(
        content_msgs, ads_msgs,
        content_chat=src_chat_id,
        ads_chat=ads_chat or 0,
        mode=seq_mode,
    )
    add_log("INFO", f"Sequence: {len(sequence)} items ({len(content_msgs)} content + {len(ads_msgs)} ads)", "forwarder")

    # ── Resolve destination channels ──────────────────────────────────────────
    # dest_main có thể là ID/username/alias
    # Thêm cả dest_extra
    dest_ids_raw = [dest_main]
    dest_extra = mapping.get("dest_extra") or []
    if isinstance(dest_extra, list):
        dest_ids_raw += [d for d in dest_extra if d]

    dest_channels = []
    for d in dest_ids_raw:
        try:
            chat = await client.get_chat(d)
            dest_channels.append({"id": chat.id, "title": getattr(chat, "title", str(d))})
        except Exception as e:
            add_log("WARN", f"Không resolve kênh đích {d}: {e}", "forwarder")

    if not dest_channels:
        add_log("ERROR", f"Không có kênh đích nào hợp lệ, bỏ qua mapping", "forwarder")
        return

    # ── Forward concurrent tới tất cả kênh đích ──────────────────────────────
    sem = asyncio.Semaphore(FWD_MAX_CONCURRENT_CHANNELS)
    results = {}

    async def _fwd_one(ch):
        ch_id    = ch["id"]
        ch_title = ch["title"]
        async with sem:
            if stop_event and stop_event.is_set():
                return
            try:
                seq_copy = copy.copy(sequence)
                sent, failed, dead = await forward_sequence_to_channel(client, ch_id, seq_copy)
                results[ch_id] = {"sent": sent, "failed": len(failed), "dead": bool(dead)}
                add_log(
                    "INFO" if not dead else "WARN",
                    f"{'✓' if not dead else '💀'} {ch_title}: {sent} gửi, {len(failed)} lỗi"
                    + (f" [CHẾT: {dead}]" if dead else ""),
                    "forwarder",
                )
                # Mark dead channel
                if dead:
                    channels = channel_list()
                    for ch_db in channels:
                        if str(ch_db.get("chat_id")) == str(ch_id):
                            channel_upsert(ch_db["id"], {**ch_db, "is_dead": 1})
                            break
                # Log to DB
                log_forward_action(
                    action="forward",
                    source=src_raw,
                    target=ch_title,
                    status="dead" if dead else ("partial" if failed else "ok"),
                    detail=f"sent={sent} failed={len(failed)} mapping={mapping.get('id','')}",
                )
                await asyncio.sleep(FWD_BETWEEN_CHANNELS_SEC + random.uniform(0, 1.0))
            except Exception as e:
                add_log("ERROR", f"Forward tới {ch_title} crash: {e}", "forwarder")

    await asyncio.gather(*[_fwd_one(ch) for ch in dest_channels])

    total_sent = sum(r["sent"] for r in results.values())
    dead_count = sum(1 for r in results.values() if r["dead"])
    alive_chs  = [ch["title"] for ch in dest_channels if not results.get(ch["id"], {}).get("dead")]
    add_log(
        "INFO",
        f"✅ Mapping {src_raw}→{dest_main} xong: {total_sent} msg, {len(dest_channels)} kênh, {dead_count} chết",
        "forwarder",
    )

    # Lưu kết quả vào dict trả về để scheduler dùng thông báo
    results["_summary"] = {
        "source":      src_raw,
        "branch":      branch,
        "total_sent":  total_sent,
        "channels":    alive_chs,
        "dead_count":  dead_count,
    }
    return results


# ─── Run all mappings (entry point) ──────────────────────────────────────────

async def run_all_mappings(client, mapping_id: Optional[str] = None,
                            stop_event: Optional[asyncio.Event] = None):
    """Chạy tất cả mappings (hoặc 1 cụ thể) song song."""
    from core.db import mapping_list

    mappings = mapping_list()
    if mapping_id:
        mappings = [m for m in mappings if m["id"] == mapping_id]

    active = [m for m in mappings if m.get("enabled") == "active"]
    add_log("INFO", f"Bắt đầu chạy {len(active)} mapping(s)", "forwarder")

    for m in active:
        if stop_event and stop_event.is_set():
            add_log("INFO", "Dừng: stop_event được set", "forwarder")
            break
        await run_mapping_job(client, m, stop_event)

    add_log("INFO", f"Hoàn thành chạy {len(active)} mapping(s)", "forwarder")


# ─── Run ads cuối phiên ───────────────────────────────────────────────────────

async def run_final_ads(client, stop_event: Optional[asyncio.Event] = None):
    """Chạy ads cuối phiên (all_task config)."""
    from core.db import app_data_get, channel_list

    all_task = app_data_get("fe_all_task") or {}
    if not all_task.get("enabled"):
        add_log("INFO", "Ads cuối: tắt trong cấu hình", "forwarder")
        return

    source = all_task.get("source") or ""
    if not source:
        add_log("WARN", "Ads cuối: không có nguồn", "forwarder")
        return

    selected_ids = all_task.get("selectedChannelIds") or []
    channels = channel_list()
    if selected_ids:
        dest_channels = [ch for ch in channels if ch.get("id") in selected_ids or ch.get("chat_id") in selected_ids]
    else:
        dest_channels = [ch for ch in channels if ch.get("is_ads") and not ch.get("is_dead")]

    if not dest_channels:
        add_log("WARN", "Ads cuối: không có kênh đích", "forwarder")
        return

    add_log("INFO", f"Ads cuối: {source} → {len(dest_channels)} kênh", "forwarder")

    try:
        ads_msgs = []
        async for msg in client.get_chat_history(source, limit=100):
            if not msg.empty and not msg.service:
                ads_msgs.append(msg.id)
        ads_msgs.reverse()

        src_chat_obj = await client.get_chat(source)
        src_chat_id  = src_chat_obj.id
    except Exception as e:
        add_log("ERROR", f"Ads cuối: không đọc được nguồn {source}: {e}", "forwarder")
        return

    sequence = [(src_chat_id, mid) for mid in ads_msgs]
    sem = asyncio.Semaphore(FWD_MAX_CONCURRENT_CHANNELS)

    async def _fwd_one(ch):
        async with sem:
            if stop_event and stop_event.is_set():
                return
            try:
                chat = await client.get_chat(ch.get("chat_id") or ch.get("id"))
                sent, _, dead = await forward_sequence_to_channel(client, chat.id, copy.copy(sequence))
                add_log("INFO", f"Ads cuối → {ch.get('title','?')}: {sent} gửi", "forwarder")
            except Exception as e:
                add_log("ERROR", f"Ads cuối → {ch.get('title','?')}: {e}", "forwarder")

    await asyncio.gather(*[_fwd_one(ch) for ch in dest_channels])
    add_log("INFO", "✅ Ads cuối phiên xong", "forwarder")
