# linebot-booking：LINE Bot 預約時段（繁中）｜English below

**一句話：** 讓美髮、家教、工作室、診所這類小店，用 LINE 官方帳號就能讓客人自己選服務、日期、時段並預約，不必再來回私訊喬時間。Python 3 + FastAPI，不依賴 LINE SDK。

> **資料皆為虛構。** `config.yaml` 的店名、服務、價格，以及 demo 裡的客人（Alice、Bob、Mallory）都是範例。
> **誠實聲明：** 測試是我自己寫的（27 個，全用 mock／假 worksheet／假 LINE client）。**沒有實測**真實 LINE、Google Sheets、排程服務。

## Demo
一個指令，不需要任何金鑰與網路（時間固定為 2026-12-07 09:00，輸出每次相同）：
```bash
python -m linebot_booking.demo
```
完整輸出見 [docs/demo-output.txt](docs/demo-output.txt)，節錄：
```text
=== 情境 1：虛構客人 Alice 完成預約 ===
[U_ALICE] > 請問你們在哪？
  Bot: (與預約無關，交回其他客服流程)
[U_ALICE] > 我要預約
  Bot: 【範例髮廊（虛構）｜選擇服務】 ⏎ 請點選下方要預約的項目： ⏎ • 洗剪造型（60 分鐘 NT$800） ⏎ • 質感染髮（120 分鐘 NT$2500） ⏎ • 頭皮舒壓護理（45 分鐘 NT$1200）  選項：洗剪造型 / 質感染髮 / 頭皮舒壓護理 / 取消
[U_ALICE] > book:service:cut
  Bot: 已選服務：洗剪造型（60 分鐘） ⏎ 請選擇預約日期：  選項：12/07 (一) / 12/09 (三) / 12/10 (四) / 12/11 (五) / 12/12 (六) / 12/13 (日) …
[U_ALICE] > book:date:2026-12-07
  Bot: 服務：洗剪造型 ⏎ 日期：2026-12-07 (一) ⏎ 請選擇預約時段： ⏎ （共 19 個時段，按鈕顯示前 11 個，也可直接輸入 HH:MM）  選項：10:00 / 10:30 / 11:00 / 11:30 / 12:00 / 12:30 …
[U_ALICE] > book:slot:14:00
  Bot: 請確認預約：洗剪造型 2026-12-07 (一) 14:00-15:00  選項：確認預約 / 重選時段 / 取消
[U_ALICE] > book:confirm
  [通知老闆] 【新預約】範例髮廊（虛構）｜2026-12-07 14:00
  Bot: 預約成功！編號 BK20261207-XXXXXX（2026-12-07 14:00）
...
```
demo 涵蓋：完成預約、兩人同時搶同一時段（後者被擋並改選）、查詢／他人無權取消／本人取消、提醒只發一次。

## 功能
- 對話流程：選服務 → 選日期 → 選時段 → 確認 → 完成（Quick Reply + Flex 訊息的 JSON）。
- 時段計算：營業時間、固定公休、特定公休日、服務長度、當日已過時段、同時段容量 `capacity`、取消後釋放。
- 客人可查詢、取消自己的預約；新預約會 push 通知老闆；開始前 N 小時推播提醒。
- 儲存層可換：`csv`（預設）、`memory`（測試）、`gsheets`（Google Sheets）。
- 安全：LINE 簽章驗證（HMAC-SHA256，常數時間比較）、`webhookEventId` 去重、輸入正規表達式驗證、取消需本人、試算表公式注入防護、`/tasks/remind` 未設密鑰時一律 403。

## 怎麼跑
```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q                        # 27 個測試
.venv/bin/python -m linebot_booking.demo             # 假資料 demo

cp .env.example .env                                 # 填入自己的值；.env 已在 .gitignore
export LINE_CHANNEL_SECRET="<你的-channel-secret>" TASK_SECRET="<長隨機字串>" LINE_REPLY_DISABLED=1 BOOKING_REPO=memory
.venv/bin/uvicorn linebot_booking.main:app --port 8000
```
- 端點：`GET /healthz`、`POST /webhook/line`（驗 `X-Line-Signature`）、`POST /tasks/remind`（驗 `X-Task-Secret`）。
- 程式只讀環境變數，**不會自動載入 `.env`**；請用 `set -a; source .env; set +a` 或平台的環境變數。
- `LINE_REPLY_DISABLED=1` 時不會呼叫 LINE API。

### config.yaml（店家設定）
時區固定 `Asia/Taipei`。欄位：`business_hours`（`mon`~`sun`，`null` 為固定公休）、`closed_dates`、`slot_interval_minutes`、`booking_days_ahead`、`reminder_hours_before`、`capacity`（預設 1）、`services`（id／name／duration_minutes／price）。
時段規則：依間隔遞增，且「開始 + 服務長度 ≤ 營業結束」；當日已過排除；與已確認預約重疊達 capacity 即不可預約；已取消不佔位。

### 儲存層（`BOOKING_REPO`）
- `csv`（`BOOKING_CSV_PATH`）只適合本機或有持久磁碟的環境；無狀態容器的檔案系統通常是暫存的，正式環境請用 `gsheets`。
- `gsheets` 欄位（第 1 列表頭，自動建立，請勿手改順序）：`booking_id, user_id, user_name, service_id, service_name, date, start_time, end_time, duration_minutes, status, created_at, cancelled_at, reminded_at`。
- 設定：建立服務帳號，把試算表共用給該帳號 email（編輯者），設 `GOOGLE_SHEETS_ID`、`GOOGLE_SERVICE_ACCOUNT_JSON`（檔案路徑或 JSON 字串，建議放平台的密鑰管理）。寫入用 `RAW` 模式，並對 `= + - @` 開頭的值加前綴。
- 搶位：寫入前檢查、寫入後再讀一次，重疊超過 capacity 時列號較後者標為 cancelled 並回報已被搶先；單實例另有 Lock。Sheets 沒有交易，這是「收斂」而非嚴格保證，預約量大請改用資料庫。

### 提醒排程
`POST /tasks/remind[?hours_before=24]`，Header `X-Task-Secret: <TASK_SECRET>`。挑出「已確認、未提醒、開始時間落在 (現在, 現在+N 小時]」的預約，推播後寫入 `reminded_at`；推播失敗不標記，下次重試。建議由外部排程器每 10~30 分鐘呼叫一次，避免兩個排程同時執行（可能重複提醒）。

### 掛進既有的 FastAPI／聊天機器人
宿主的 webhook 先問預約流程，回傳 `None` 才交回原本的處理：
```python
from linebot_booking.config import load_config
from linebot_booking.main import build_repo
from linebot_booking.flow import BookingFlow
from linebot_booking.line_client import LineMessagingClient, parse_line_events

line = LineMessagingClient()
flow = BookingFlow(load_config(), build_repo(), line)
for uid, _type, text, token in parse_line_events(payload):
    msgs = flow.try_handle(uid, text)       # None = 與預約無關
    if msgs is None:
        ...                                  # 交回原本的客服邏輯
    else:
        line.reply(token, msgs)
```
`tests/test_hardening.py::test_mount_into_host_app_with_try_handle` 用假宿主 app 驗證此模式。注意：預約流程進行中，客人輸入的其他文字會被當成預約步驟（30 分鐘無動作自動過期，或輸入「取消」離開）。

## 怎麼部署
本專案是一個標準 ASGI app（`linebot_booking.main:app`），可放在任何能跑 Python 的主機或容器平台。**我沒有實際部署過**，以下是需要自己完成的步驟：
1. 在 LINE Developers Console 建立 Messaging API channel，取得 channel secret／access token，Webhook URL 設為 `https://<你的網域>/webhook/line`（必須 HTTPS）。
2. 以環境變數設定 `LINE_CHANNEL_SECRET`、`LINE_CHANNEL_ACCESS_TOKEN`、`OWNER_USER_ID`、`TASK_SECRET`、`BOOKING_REPO=gsheets` 等（範例見 `.env.example`；`OWNER_LINE_USER_ID` 亦可）。
3. 用 `uvicorn linebot_booking.main:app --host 0.0.0.0 --port $PORT` 啟動。對話狀態與去重存在記憶體，**請只跑單一實例**。
4. 設定外部排程器定時 `POST /tasks/remind` 並帶 `X-Task-Secret`。

## 限制與沒驗證的地方
- **未實測**：真實 LINE webhook 與 reply/push、Quick Reply 在手機的顯示、Flex 版面、Google Sheets 讀寫與權限、排程觸發、多實例併發。
- 對話 session 與事件去重存在記憶體：重啟會遺失，多實例不共享。
- 客人顯示名稱不會向 LINE 取得（`user_name` 為空，通知以 user ID 顯示），需另呼叫 LINE profile API（未實作）。
- Quick Reply 項目上限（程式用 13）、按鈕 label 上限（程式截 20 字）：**未查證，上線前請核對**。台灣 LINE 訊息方案與價格：**未查證**。
- Google Sheets 非交易式儲存，高併發請換資料庫。
- 單一店面、單一時區（Asia/Taipei）、單一資源（以 capacity 表示容量，不分設計師）。

## 官方資料來源（查詢日期 2026-12-06）
- 簽章驗證：https://developers.line.biz/en/docs/messaging-api/verify-webhook-signature/
- webhook 重送／`webhookEventId`／`isRedelivery`：https://developers.line.biz/en/docs/messaging-api/receiving-messages/
- reply / push 一次最多 5 則：https://developers.line.biz/en/docs/messaging-api/sending-messages/
- reply token 僅能用一次、需在一分鐘內使用：https://developers.line.biz/en/reference/messaging-api/（摘要轉述，非逐字）
- push 計入每月訊息額度、reply 不計：https://developers.line.biz/en/docs/messaging-api/pricing/

## 授權
MIT，見 [LICENSE](LICENSE)。Copyright (c) 2026 soymilk0211。

---

# linebot-booking (English)

**In one line:** an appointment-booking bot for small shops (salons, tutors, studios, clinics) on a LINE Official Account — customers pick a service, date and time slot themselves instead of negotiating in private messages. Python 3 + FastAPI, no LINE SDK required.

> **All data is fictional** (shop name, services, prices and the demo customers Alice/Bob/Mallory).
> **Honest note:** the 27 tests are written by me and use mocks, a fake worksheet and a fake LINE client. **Real LINE, Google Sheets and schedulers were NOT tested.**

## Demo
One command, no secrets, no network (time is pinned to 2026-12-07 09:00 so output is reproducible):
```bash
python -m linebot_booking.demo
```
Full output: [docs/demo-output.txt](docs/demo-output.txt). It covers a complete booking, two users racing for the same slot (the loser is told and re-prompted), listing / unauthorized cancel / owner cancel, and reminders being sent exactly once.

## Features
- Conversation flow: service → date → time slot → confirm → done (Quick Reply and Flex message JSON).
- Slot engine: business hours, weekly and one-off closures, service duration, past slots today, per-slot `capacity`, cancelled bookings free the slot.
- Customers can list/cancel their own bookings; the owner gets a push on new bookings; reminders N hours before start.
- Pluggable storage: `csv` (default), `memory` (tests), `gsheets` (Google Sheets).
- Security: LINE signature check (HMAC-SHA256, constant-time compare), `webhookEventId` de-duplication, strict input validation, ownership check on cancel, spreadsheet formula-injection guard, `/tasks/remind` returns 403 when `TASK_SECRET` is unset.

## Run it
```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q                        # 27 tests
.venv/bin/python -m linebot_booking.demo             # fictional-data demo

cp .env.example .env                                 # fill in your own values; .env is git-ignored
export LINE_CHANNEL_SECRET="<your-channel-secret>" TASK_SECRET="<long-random-string>" LINE_REPLY_DISABLED=1 BOOKING_REPO=memory
.venv/bin/uvicorn linebot_booking.main:app --port 8000
```
Endpoints: `GET /healthz`, `POST /webhook/line` (checks `X-Line-Signature`), `POST /tasks/remind` (checks `X-Task-Secret`). The app reads environment variables only and does **not** auto-load `.env`. With `LINE_REPLY_DISABLED=1` no LINE API call is made.

Shop settings live in `config.yaml` (timezone fixed to `Asia/Taipei`; `business_hours`, `closed_dates`, `slot_interval_minutes`, `booking_days_ahead`, `reminder_hours_before`, `capacity`, `services`). Sheets columns: `booking_id, user_id, user_name, service_id, service_name, date, start_time, end_time, duration_minutes, status, created_at, cancelled_at, reminded_at` (created automatically; do not reorder). Race handling on Sheets is write-then-recheck: convergent, not a strict guarantee.

To embed in an existing bot, call `BookingFlow.try_handle(user_id, text)` first; `None` means "not a booking message", so hand it back to your own handler (see the Chinese section for a snippet).

## Deploy
It is a plain ASGI app (`linebot_booking.main:app`) that runs anywhere Python runs. **I have not deployed it.** You need to: create a Messaging API channel and set the webhook to `https://<your-domain>/webhook/line` (HTTPS required); provide the environment variables from `.env.example` (use `BOOKING_REPO=gsheets` in production); start with `uvicorn linebot_booking.main:app --host 0.0.0.0 --port $PORT` as a **single instance** (sessions and de-dup live in memory); have an external scheduler `POST /tasks/remind` with `X-Task-Secret` every 10–30 minutes.

## Limitations / not verified
- **Not tested against real services:** LINE webhook and reply/push, Quick Reply/Flex rendering on phones, Google Sheets I/O and permissions, scheduler triggering, multi-instance concurrency.
- Sessions and event de-dup are in memory (lost on restart, not shared across instances).
- Customer display names are not fetched from LINE (not implemented).
- Quick Reply item limit (code uses 13) and label length limit (code truncates at 20): **unverified, check before going live**. LINE message pricing for Taiwan: **unverified**.
- Google Sheets is not transactional; use a database for heavy traffic. Single shop, single timezone, one resource (capacity only; no per-staff scheduling).

## Sources (checked 2026-12-06)
LINE Developers documentation: [signature verification](https://developers.line.biz/en/docs/messaging-api/verify-webhook-signature/), [receiving messages / webhookEventId](https://developers.line.biz/en/docs/messaging-api/receiving-messages/), [sending messages (max 5 per request)](https://developers.line.biz/en/docs/messaging-api/sending-messages/), [Messaging API reference](https://developers.line.biz/en/reference/messaging-api/), [pricing](https://developers.line.biz/en/docs/messaging-api/pricing/).

## License
MIT — see [LICENSE](LICENSE). Copyright (c) 2026 soymilk0211.
