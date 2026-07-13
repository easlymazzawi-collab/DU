# UpBain Control

Hệ thống **automation forward bài Telegram** — Pyrogram userbot + Web Dashboard.

---

## Kiến trúc

```
index.html              ← Web Dashboard (UI đã build sẵn)
server.py               ← FastAPI backend (port 8000)
v30autoxep_co_all CHECK.py  ← Logic Pyrogram gốc (v20)
core/
  db.py                 ← SQLite models (15 bảng)
  state.py              ← Runtime state + SSE log bus
  pyrogram_runner.py    ← Pyrogram client wrapper + login flow
routers/
  health.py             ← GET /api/health
  runtime.py            ← START/STOP/RUN actions
  channels.py           ← Kênh đích CRUD + check-dead
  mappings.py           ← Mapping nguồn→đích CRUD + preview sequence
  registry.py           ← Registry rich upsert/delete
  bot_config.py         ← Bot config theo scope
  view_codes.py         ← Mã xem (file-to-link / broadcast / archive)
  broadcast.py          ← Gửi broadcast tới users
  bot_admin.py          ← Forum admin, topic progress, audit log
  userbot.py            ← Login userbot (phone → OTP → 2FA)
  settings.py           ← .env management + runtime restart
  ads.py                ← Nguồn ads probe + CRUD
  backup.py             ← Backup/import/rotate
  logs_router.py        ← Forward logs + SSE realtime
  telegram_api.py       ← Telegram operations (send/edit/delete/forward/album)
  channel_meta.py       ← Resolve channel title/username
  app_data.py           ← Generic key/value persistence
  botops.py             ← Archives, file links, bot users
data/
  upbain.db             ← SQLite database (tự tạo)
  sessions/             ← Pyrogram session files
  backups/              ← Backup ZIP files
```

---

## Cài đặt

```bash
# 1. Clone + cài dependencies
pip install -r requirements.txt

# 2. Cấu hình
cp .env.example .env
# Điền API_ID, API_HASH, INTERMEDIATE_CHAT, ADS_CHAT

# 3. Chạy server
python server.py
# Hoặc với hot-reload:
DEV=1 uvicorn server:app --reload

# Web Dashboard: http://localhost:8000
```

---

## Chức năng theo UI

| Section | Chức năng | API |
|---------|-----------|-----|
| **Điều khiển** | Status, START/STOP, kho media, machine stats | `/api/health`, `/api/runtime/*` |
| **Up bài ads** | Mapping nguồn→đích, branch ads/noads/ads+final | `/api/mappings/`, `/api/registry/mappings` |
| **Ads cuối** | Cấu hình ads cuối phiên | `/api/app-data/fe_all_task` |
| **Vận hành bot** — Users | User list, stats, export | `/api/botops/users` |
| **Vận hành bot** — Cấu hình | Archive, file-to-link, broadcast, self-delete modules | `/api/bot-config/*` |
| **Vận hành bot** — Kho bài | Metadata bài đã up theo ngày | `/api/botops/archives` |
| **Vận hành bot** — File to link | Tạo link tạm từ media | `/api/botops/file-links` |
| **Vận hành bot** — Mã xem | Generate/resolve mã xem | `/api/view-codes/*` |
| **Vận hành bot** — Anti-flood | Mô phỏng chiến lược gửi | Client-side only |
| **Admin bot** — Forum | Cấu hình forum chung | `/api/bot-admin/forum-config` |
| **Admin bot** — Topics | Topic management per bot | `/api/bot-admin/topics` |
| **Admin bot** — Tiến độ | Progress per topic/bot | `/api/topic-progress/progress` |
| **Admin bot** — Logs | Spam, hệ thống | `/api/bot-admin/logs` |
| **Kênh & folder** | Registry kênh đích, sync folder | `/api/channels/`, `/api/registry/channels` |
| **Lịch auto** | Cấu hình giờ chạy, chu kỳ | `/api/app-data/schedule_config` |
| **Admin userbot** | Login Pyrogram (phone→OTP→2FA), API config | `/api/userbot/*` |
| **Backup & dữ liệu** | Import/export, lịch backup, audit log | `/api/backup/*`, `/api/audit/*` |
| **Log realtime** | SSE stream + history | `/api/logs/stream`, `/api/runtime/logs` |

---

## Pyrogram Userbot

Tool dựa trên `v30autoxep_co_all CHECK.py` — batch forwarding v20:
- **Batch**: gom 50 msg/call qua `ForwardMessages` → nhanh ~50× vs từng msg
- **TokenBucket**: rate limiting global 10 req/s
- **FloodWait**: retry global gate, chờ đúng giây
- **Dead channel**: tự phát hiện + đánh dấu

### Đăng nhập userbot qua web
1. Tab **Admin userbot** → điền API ID/Hash
2. Nhập SĐT → "Gửi mã OTP"
3. Nhập OTP → "Xác nhận login"
4. (Nếu có 2FA) Nhập mật khẩu → "Xác nhận login"

---

## API Conventions

```
GET    /api/{resource}/     → list
POST   /api/{resource}/     → create
PUT    /api/{resource}/{id} → upsert/update
DELETE /api/{resource}/{id} → delete

Response envelope:
{
  "ok": true | false,
  "data": ...,
  "error": "...",   // nếu ok=false
  "count": N        // nếu là list
}
```

---

## License

MIT
