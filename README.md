# linebot-booking：LINE Bot 預約時段（繁中）｜English below

**一句話：** 讓美髮、家教、工作室、診所這類小店，用 LINE 官方帳號就能讓客人自己選服務、日期、時段並預約，不必再來回私訊喬時間。Python 3 + FastAPI，不依賴 LINE SDK。

> **資料皆為虛構。** `config.yaml` 的店名、服務、價格，以及 demo 裡的客人（Alice、Bob、Mallory）都是範例。
> **誠實聲明：** 測試是我自己寫的（155 個，全用 mock／假 worksheet／假 LINE client）。**沒有實測**真實 LINE、Google Sheets、排程服務。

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
demo 涵蓋：完成預約、兩人同時搶同一時段（後者被擋並改選）、查詢／他人無權取消／本人取消、提醒只發一次，以及英文客人的完整預約與看不懂時的雙語提示。

## 功能
- 對話流程：選服務 → 選日期 → 選時段 → 確認 → 完成（Quick Reply + Flex 訊息的 JSON）。
- 時段計算：營業時間、固定公休、特定公休日、服務長度、當日已過時段、同時段容量 `capacity`、取消後釋放。
- 客人可查詢、取消自己的預約；新預約會 push 通知老闆；開始前 N 小時推播提醒。
- 雙語：客人說中文就回中文、說英文就回英文，可隨時切換（見下）。
- 儲存層可換：`csv`（預設）、`memory`（測試）、`gsheets`（Google Sheets）。
- 安全：LINE 簽章驗證（HMAC-SHA256，常數時間比較）、`webhookEventId` 去重（僅單一程序記憶體內）、輸入正規表達式驗證、取消需本人、試算表公式注入防護、`/tasks/remind` 未設密鑰時一律 403。

## 雙語支援（中文／English）
客人用哪種語言，bot 就用哪種語言回覆，不必設定。

```text
客人  My bookings                     客人  我的預約
Bot   You have no upcoming bookings.  Bot   您目前沒有進行中的預約。
      [ Book now ]                          [ 立即預約 ]
客人  book                            客人  預約
Bot   Sample Hair Studio | Choose…    Bot   【範例髮廊｜選擇服務】…
      [ Haircut & Styling ] [ Cancel ]      [ 洗剪造型 ] [ 取消 ]
```

- **指令**：不分大小寫，容忍空白與結尾標點。例如 `book`、`Book now!`、`my bookings`、`My Booking`、`cancel`、`confirm`、`menu`、`help`、`English`、`中文`。只比對整句，所以「I want to book a table elsewhere」這類一般聊天不會被當成指令。
- **語言判斷**：優先順序是「客人明確切換」＞「第一句或指令的語言」＞店家預設。含中文字視為中文，純英文視為英文；emoji、數字無法判斷時不改變。LINE 的個人檔案語言**沒有使用**（需另呼叫 profile API，未實作）。
- **切換**：客人輸入 `English`／`中文`，或點選單上的語言按鈕。切換後固定，不再被自動偵測覆蓋；進行中的預約不會中斷。
- **店家設定**（`config.yaml`，或環境變數 `DEFAULT_LANGUAGE`、`AUTO_DETECT_LANGUAGE` 覆蓋）：`default_language`（`zh_TW`／`en`）、`auto_detect_language`。設為 `false` 就固定使用預設語言，也不接受切換指令。
- **英文店名與服務名**：`config.yaml` 的 `shop_name_en`、各服務的 `name_en`；沒填就沿用中文名稱。
- **格式**：中文 24 小時制（14:00）、英文 AM/PM（2:00 PM）；客人可輸入 `14:00`、`2pm`、`2:30 PM`。金額兩種語言都顯示 `NT$800`。老闆收到的新預約通知使用店家預設語言。
- **看不懂時**：回一句中文＋一句英文，附「我要預約 Book／我的預約 My bookings／English／中文」按鈕。
- **新增語言**：在 `linebot_booking/locales/` 複製 `en.json`、改名（如 `ja.json`）並翻譯，key 與 `{佔位符}` 必須與 `zh_TW.json` 完全一致（`tests/test_bilingual.py` 會檢查）。再把 `default_language` 設為該代碼即可當預設語言；但**自動偵測與英文指令字典只內建中、英**，其他語言需自行擴充 `commands.py`／`i18n.detect_lang`。
- 語言偏好存在記憶體，重啟後會重新偵測；提醒訊息會用客人最後一次使用的語言，若重啟後尚未說話則用預設語言。

### 聽不懂才問語言模型（選用，預設關閉）
關鍵字與按鈕涵蓋不到的句子（例如「想幫我剪個頭髮，下週」），可以讓一個語言模型**只負責分類意圖**，再交回原本的預約流程。

- **預設關閉**，不設任何東西就完全不會連到任何模型服務。
- **費用與金鑰由店家自己的帳號負擔**：用 OpenAI 相容的 `/chat/completions` 端點。在環境變數設定：
  ```bash
  LLM_FALLBACK_ENABLED=true
  LLM_BASE_URL=https://api.your-provider.example/v1   # 必須 https
  LLM_MODEL=your-model-name
  LLM_API_KEY=your-own-api-key
  ```
  缺任何一項啟動時會明確告訴你缺什麼。其他可調參數見 `.env.example`。
- **只有規則比對失敗、且客人不在預約流程中**才會呼叫。
- **模型不能回覆客人**：它只能回傳 `{"intent": ..., "lang": ...}`，intent 限 `book / my_bookings / cancel / confirm / menu / help / unknown`。回覆文字一律由本專案的語言檔產生；`cancel` 只會列出客人**自己**的預約讓他點按鈕，不會代為取消，也不會報價或改價。
- **失敗就退回**：逾時、HTTP 非 2xx、輸出不是合法 JSON 或不在白名單、超過限流，都回雙語提示與按鈕，模型原文不會給客人看。
- **防護**：送入模型的訊息截斷至 200 字、請求逾時 5 秒、每位客人每分鐘 5 次、全店每分鐘 60 次；固定 system prompt，客人訊息以 JSON 資料傳入；log 只記意圖與錯誤類型，不記訊息內容與金鑰。
- **測試**：全部用假的 provider 與 `httpx.MockTransport`，**沒有呼叫過任何真實模型服務**；實際回應品質與延遲未驗證，上線前請用你選的模型試幾十句。

## 怎麼跑
```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q                        # 約 250 個測試
.venv/bin/python -m linebot_booking.demo             # 假資料 demo

# 本機展示（不連 LINE、資料不落地）：
export LINE_CHANNEL_SECRET="<你的-channel-secret>" TASK_SECRET="<長隨機字串>" LINE_REPLY_DISABLED=1 BOOKING_REPO=memory
.venv/bin/uvicorn linebot_booking.main:app --port 8000
curl localhost:8000/healthz                          # 看到 {"status":"ok",...} 即成功
```
**正式使用**請改為：`cp .env.example .env` 填入自己的值（.env 已在 .gitignore），再 `set -a; source .env; set +a`；並把 `LINE_REPLY_DISABLED` 與 `BOOKING_REPO=memory` 拿掉（預設 `csv` 會寫到 `./data/bookings.csv`，目錄不存在會自動建立）。
- 端點：`GET /healthz`、`POST /webhook/line`（驗 `X-Line-Signature`）、`POST /tasks/remind`（驗 `X-Task-Secret`）。
- 程式只讀環境變數，**不會自動載入 `.env`**；請用 `set -a; source .env; set +a` 或平台的環境變數。
- `LINE_REPLY_DISABLED=1` 時不會呼叫 LINE API。

### config.yaml（店家設定）
時區固定 `Asia/Taipei`。欄位：`business_hours`（`mon`~`sun`，`null` 為固定公休）、`closed_dates`、`slot_interval_minutes`、`booking_days_ahead`、`reminder_hours_before`、`capacity`（預設 1）、`max_active_bookings_per_user`（每位客人同時有效預約上限，預設 3）、`services`（id／name／duration_minutes／price）。
啟動時會檢查設定：間隔／時長／容量／提醒小時需為正整數、營業時間需為 `HH:MM`、服務 id 不可重複，錯誤會直接說明哪個欄位怎麼改。
時段規則：依間隔遞增，且「開始 + 服務長度 ≤ 營業結束」；當日已過排除；與已確認預約重疊達 capacity 即不可預約；已取消不佔位。

### 儲存層（`BOOKING_REPO`）
- `csv`（`BOOKING_CSV_PATH`）只適合本機或有持久磁碟的環境；無狀態容器的檔案系統通常是暫存的，正式環境請用 `gsheets`。
- `gsheets` 欄位（第 1 列表頭，自動建立，請勿手改順序）：`booking_id, user_id, user_name, service_id, service_name, date, start_time, end_time, duration_minutes, status, created_at, cancelled_at, reminded_at`。
- 設定：建立服務帳號，把試算表共用給該帳號 email（編輯者），設 `GOOGLE_SHEETS_ID`、`GOOGLE_SERVICE_ACCOUNT_JSON`（檔案路徑或 JSON 字串，建議放平台的密鑰管理）。寫入用 `RAW` 模式，並對 `= + - @` 開頭的值加前綴。
- 搶位：寫入前檢查、寫入後再讀一次，重疊超過 capacity 時列號較後者標為 cancelled 並回報已被搶先；單實例另有 Lock。Sheets 沒有交易，這是「收斂」而非嚴格保證，預約量大請改用資料庫。

### 提醒排程
`POST /tasks/remind[?hours_before=24]`，Header `X-Task-Secret: <TASK_SECRET>`。挑出「已確認、未提醒、開始時間落在 (現在, 現在+N 小時]」的預約，推播後寫入 `reminded_at`；推播失敗不標記，下次重試。建議由外部排程器每 10~30 分鐘呼叫一次。同一程序內若上一次尚未結束，新的呼叫會回 `skipped` 不重複推播；**跨實例／跨程序沒有保護**，請只設一個排程器。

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

## 安全性

已做、且有自動化測試（`tests/test_security_*.py`，全部用假資料與本機 mock）的防護：

- **簽章**：`X-Line-Signature` 以 HMAC-SHA256 常數時間比對；缺漏、截斷、錯密鑰、密鑰未設定一律 403。`/tasks/remind` 同樣未設 `TASK_SECRET` 即 403。
- **請求大小**：webhook 在驗簽前先限制 1 MB（含 chunked 傳輸），超過回 413；畸形或超深 JSON 回 400，不會 500。
- **越權**：只能列出／取消自己的預約；他人編號、大小寫變化都無效；不接受未簽章的偽造 userId。
- **輸入驗證**：日期（含全形、不存在日期、過去、超出可預約天數、公休）與時間（營業時間邊界）皆在伺服器端驗證。
- **濫用**：每位客人同時最多 `max_active_bookings_per_user`（預設 3）筆未來預約；對話 session 數量有上限。
- **儲存**：CSV 寫入使用唯一暫存檔名＋檔案鎖，同機多個 worker 搶同一時段只會成功一筆（以兩個程序實測）。
- **語言模型備援**：只回傳白名單意圖，即使模型被提示注入而「完全聽從」，也無法取消他人預約、無法在沒有流程時確認、無法回覆折扣等承諾。
- **超長輸入**：指令比對只處理 200 字以內的文字，並以線性時間去除結尾標點；5000 字的空白／標點洗版不會拖慢服務。
- **儲存層**：試算表公式起始字元（`= + - @`、Tab、換行）加前綴，且寫入／讀回可逆，使用者識別碼不會被混淆。
- **回覆失敗**：LINE reply 失敗時改用 push 補發確認訊息。
- 不公開 `/docs`、`/redoc`、`/openapi.json`。

沒做／沒測：沒有第三方滲透測試；未對真實 LINE、真實 Google Sheets、真實語言模型供應商測試；多實例（跨機器）仍須共用儲存才安全，事件去重與 session 只存在單一程序記憶體（重放過期的已簽章封包仍可能被再處理一次，目前流程大多冪等）；全店語言模型限流可被多個帳號耗盡（僅退回雙語提示）；Google Sheets 競態只用假物件測過。

## 常見問題
- **webhook 一直回 403**：`LINE_CHANNEL_SECRET` 沒設或不對（啟動時 log 會警告）；也可能 body 被反向代理改過，簽章需用原始 body。
- **`/tasks/remind` 回 403**：沒設 `TASK_SECRET`，或 `X-Task-Secret` 不一致。
- **啟動時出現 `ValueError`**：多半是 `config.yaml` 欄位錯誤，訊息會寫明欄位與期待格式。
- **客人說了話但 bot 沒反應**：非預約相關的句子預設交回宿主（獨立模式則回雙語提示）；可開啟上面的語言模型備援。
- **重啟後預約不見**：用了 `BOOKING_REPO=memory`，或容器檔案系統是暫存的；改用 `gsheets` 或持久磁碟。

## 怎麼部署
本專案是一個標準 ASGI app（`linebot_booking.main:app`），可放在任何能跑 Python 的主機或容器平台。**我沒有實際部署過**，以下是需要自己完成的步驟：
1. 在 LINE Developers Console 建立 Messaging API channel，取得 channel secret／access token，Webhook URL 設為 `https://<你的網域>/webhook/line`（必須 HTTPS）。
2. 以環境變數設定 `LINE_CHANNEL_SECRET`、`LINE_CHANNEL_ACCESS_TOKEN`、`OWNER_USER_ID`、`TASK_SECRET`、`BOOKING_REPO=gsheets` 等（範例見 `.env.example`；`OWNER_LINE_USER_ID` 亦可）。
3. 用 `uvicorn linebot_booking.main:app --host 0.0.0.0 --port $PORT` 啟動。對話狀態與去重存在記憶體，**請只跑單一實例**（同機多 worker 的 CSV 寫入已有檔案鎖，但對話狀態不共享，仍建議單一 worker）。
4. 設定外部排程器定時 `POST /tasks/remind` 並帶 `X-Task-Secret`。

## 限制與沒驗證的地方
- **未實測**：真實 LINE webhook 與 reply/push、Quick Reply 在手機的顯示、Flex 版面、Google Sheets 讀寫與權限、排程觸發、多實例併發。
- 對話 session 與事件去重存在記憶體：重啟會遺失，多實例不共享。
- 客人顯示名稱不會向 LINE 取得（`user_name` 為空，通知以 user ID 顯示），需另呼叫 LINE profile API（未實作）。
- Quick Reply 項目上限（程式用 13）、按鈕 label 上限（程式截 20 字）：**未查證，上線前請核對**。台灣 LINE 訊息方案與價格：**未查證**。
- Google Sheets 非交易式儲存，高併發請換資料庫；CSV 的鎖（含檔案鎖）只在同一台機器上有效，多台實例仍可能遺失更新或重複搶位。
- 提醒與事件去重只在單一程序內有保護；多實例可能重複推播或重複處理重送事件，正式環境需共享儲存的原子操作或分散式鎖（未實作）。
- 回覆（reply）失敗時事件仍視為已處理，不會因 LINE 重送而重跑（避免重複寫入）；失敗只記 log。
- 搶位以試算表列號決定先後，不保證等同實際送出順序。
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
> **Honest note:** the 155 tests are written by me and use mocks, a fake worksheet and a fake LINE client. **Real LINE, Google Sheets and schedulers were NOT tested.**

## Demo
One command, no secrets, no network (time is pinned to 2026-12-07 09:00 so output is reproducible):
```bash
python -m linebot_booking.demo
```
Full output: [docs/demo-output.txt](docs/demo-output.txt). It covers a complete booking, two users racing for the same slot (the loser is told and re-prompted), listing / unauthorized cancel / owner cancel, reminders being sent exactly once, and an English-speaking customer plus the bilingual "didn't catch that" hint.

## Features
- Conversation flow: service → date → time slot → confirm → done (Quick Reply and Flex message JSON).
- Slot engine: business hours, weekly and one-off closures, service duration, past slots today, per-slot `capacity`, cancelled bookings free the slot.
- Customers can list/cancel their own bookings; the owner gets a push on new bookings; reminders N hours before start.
- Bilingual: replies in Chinese or English to match the customer, switchable any time (see below).
- Pluggable storage: `csv` (default), `memory` (tests), `gsheets` (Google Sheets).
- Security: LINE signature check (HMAC-SHA256, constant-time compare), `webhookEventId` de-duplication (single-process memory only), strict input validation, ownership check on cancel, spreadsheet formula-injection guard, `/tasks/remind` returns 403 when `TASK_SECRET` is unset.

## Bilingual (Chinese / English)
The bot answers in whatever language the customer writes — no setup needed.

- **Commands** are case-insensitive and tolerate extra spaces and trailing punctuation: `book`, `Book now!`, `my bookings`, `My Booking`, `cancel`, `confirm`, `menu`, `help`, `English`, `中文`. Only whole messages match, so chat like "I want to book a table elsewhere" is not treated as a command.
- **Language choice** priority: explicit switch > language of the first message or command > shop default. Text with Chinese characters counts as Chinese, plain Latin text as English; emoji and digits change nothing. LINE profile language is **not used** (it would need an extra profile API call; not implemented).
- **Switching:** customers send `English` or `中文`, or tap the language button. An explicit choice sticks and never gets overridden; a booking in progress is not interrupted.
- **Shop settings** (`config.yaml`, overridable with `DEFAULT_LANGUAGE` / `AUTO_DETECT_LANGUAGE`): `default_language` (`zh_TW` or `en`) and `auto_detect_language`. Set it to `false` to lock the default language and ignore switch commands.
- **English names:** `shop_name_en` and per-service `name_en` in `config.yaml` (falls back to the Chinese name).
- **Formats:** 24-hour time in Chinese (14:00), AM/PM in English (2:00 PM); customers may type `14:00`, `2pm` or `2:30 PM`. Prices show as `NT$800` in both. Owner notifications use the shop's default language.
- **Unrecognized input** gets one Chinese and one English sentence plus buttons (Book / My bookings / English / 中文).
- **Adding a language:** copy `linebot_booking/locales/en.json` to e.g. `ja.json`, translate it, keep keys and `{placeholders}` identical to `zh_TW.json` (`tests/test_bilingual.py` checks this), then set it as `default_language`. Auto-detection and the command dictionary only ship with Chinese and English; extend `commands.py` / `i18n.detect_lang` for others.
- Language preferences live in memory: after a restart the language is detected again; reminders use the customer's last known language, or the shop default.

### Ask a language model only when confused (optional, off by default)
For phrases keywords can't catch ("could I get a trim next week?"), a model can **classify the intent only**; the normal booking flow does the rest.

- **Off by default.** With no settings, nothing ever contacts a model service.
- **Your own key, your own bill:** any OpenAI-compatible `/chat/completions` endpoint:
  ```bash
  LLM_FALLBACK_ENABLED=true
  LLM_BASE_URL=https://api.your-provider.example/v1   # must be https
  LLM_MODEL=your-model-name
  LLM_API_KEY=your-own-api-key
  ```
  A missing value stops startup with a message naming it. More knobs are in `.env.example`.
- Called **only when rules fail and the customer is not mid-booking**.
- **The model never replies to customers.** It may only return `{"intent": ..., "lang": ...}` with intent in `book / my_bookings / cancel / confirm / menu / help / unknown`. All reply text comes from the locale files; `cancel` merely lists the customer's **own** bookings with buttons — it never cancels, quotes or changes prices.
- **Any failure falls back** to the bilingual hint: timeout, non-2xx, invalid JSON or off-whitelist output, rate limit. Raw model text is never shown.
- **Guards:** input cut to 200 characters, 5 s timeout, 5 calls/min per customer and 60/min per shop, fixed system prompt with the message passed as JSON data, logs record only intent and error type.
- **Tests** use a fake provider and `httpx.MockTransport` only; **no real model service was ever called**. Real-world accuracy and latency are unverified — try a few dozen phrases with your model before going live.

## Run it
```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q                        # ~250 tests
.venv/bin/python -m linebot_booking.demo             # fictional-data demo

# Local demo (no LINE calls, nothing persisted):
export LINE_CHANNEL_SECRET="<your-channel-secret>" TASK_SECRET="<long-random-string>" LINE_REPLY_DISABLED=1 BOOKING_REPO=memory
.venv/bin/uvicorn linebot_booking.main:app --port 8000
curl localhost:8000/healthz                          # {"status":"ok",...} means it works
```
**For real use:** `cp .env.example .env`, fill in your own values (.env is git-ignored), run `set -a; source .env; set +a`, and drop `LINE_REPLY_DISABLED` / `BOOKING_REPO=memory` (the default `csv` writes `./data/bookings.csv`, creating the folder if needed).
Endpoints: `GET /healthz`, `POST /webhook/line` (checks `X-Line-Signature`), `POST /tasks/remind` (checks `X-Task-Secret`). The app reads environment variables only and does **not** auto-load `.env`. With `LINE_REPLY_DISABLED=1` no LINE API call is made.

Shop settings live in `config.yaml` (timezone fixed to `Asia/Taipei`; `business_hours`, `closed_dates`, `slot_interval_minutes`, `booking_days_ahead`, `reminder_hours_before`, `capacity`, `services`). Sheets columns: `booking_id, user_id, user_name, service_id, service_name, date, start_time, end_time, duration_minutes, status, created_at, cancelled_at, reminded_at` (created automatically; do not reorder). Race handling on Sheets is write-then-recheck: convergent, not a strict guarantee.

To embed in an existing bot, call `BookingFlow.try_handle(user_id, text)` first; `None` means "not a booking message", so hand it back to your own handler (see the Chinese section for a snippet).

## Security
Covered by automated tests in `tests/test_security_*.py` (fake data, local mocks only): constant-time signature check with fail-closed secrets, 1 MB body cap before verification (413), malformed JSON handled as 400, owner-only cancel/list, server-side date/time validation, per-customer active-booking cap (default 3), bounded session table, unique temp files plus a file lock for CSV (two-process race tested), prompt-injection resistance of the optional LLM fallback (whitelisted intents only), bounded-time command matching on very long text, lossless spreadsheet-cell quoting (formula-injection safe), push fallback when a reply fails, and no public API docs. Not done / not tested: no third-party penetration test; real LINE, Google Sheets and LLM providers were never contacted; multi-machine deployments still need shared storage; event de-dup and sessions live in one process's memory.

## FAQ
- **Webhook always returns 403:** `LINE_CHANNEL_SECRET` is missing or wrong (a warning is logged at startup), or a proxy altered the raw body the signature is computed over.
- **`/tasks/remind` returns 403:** `TASK_SECRET` unset or `X-Task-Secret` mismatch.
- **`ValueError` at startup:** almost always a `config.yaml` field; the message names the field and the expected format.
- **Bookings vanish after restart:** `BOOKING_REPO=memory`, or an ephemeral container filesystem; use `gsheets` or a persistent disk.

## Deploy
It is a plain ASGI app (`linebot_booking.main:app`) that runs anywhere Python runs. **I have not deployed it.** You need to: create a Messaging API channel and set the webhook to `https://<your-domain>/webhook/line` (HTTPS required); provide the environment variables from `.env.example` (use `BOOKING_REPO=gsheets` in production); start with `uvicorn linebot_booking.main:app --host 0.0.0.0 --port $PORT` as a **single instance** (sessions and de-dup live in memory); have an external scheduler `POST /tasks/remind` with `X-Task-Secret` every 10–30 minutes.

## Limitations / not verified
- **Not tested against real services:** LINE webhook and reply/push, Quick Reply/Flex rendering on phones, Google Sheets I/O and permissions, scheduler triggering, multi-instance concurrency.
- Sessions and event de-dup are in memory (lost on restart, not shared across instances).
- Customer display names are not fetched from LINE (not implemented).
- Quick Reply item limit (code uses 13) and label length limit (code truncates at 20): **unverified, check before going live**. LINE message pricing for Taiwan: **unverified**.
- Google Sheets is not transactional; use a database for heavy traffic. The CSV lock (thread lock plus file lock) only works on one machine; multiple instances can still lose updates or double-book. Reminder and event de-dup protection is single-process; multiple instances may double-send or re-process redeliveries (needs shared atomic storage; not implemented). If a reply fails, a push is attempted; if that fails too the customer gets nothing (the event is still marked as seen). Race winners are decided by sheet row order, not true arrival order. Single shop, single timezone, one resource (capacity only; no per-staff scheduling).

## Sources (checked 2026-12-06)
LINE Developers documentation: [signature verification](https://developers.line.biz/en/docs/messaging-api/verify-webhook-signature/), [receiving messages / webhookEventId](https://developers.line.biz/en/docs/messaging-api/receiving-messages/), [sending messages (max 5 per request)](https://developers.line.biz/en/docs/messaging-api/sending-messages/), [Messaging API reference](https://developers.line.biz/en/reference/messaging-api/), [pricing](https://developers.line.biz/en/docs/messaging-api/pricing/).

## License
MIT — see [LICENSE](LICENSE). Copyright (c) 2026 soymilk0211.
