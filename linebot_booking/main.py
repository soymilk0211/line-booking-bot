"""FastAPI 入口：可獨立啟動，也可透過 create_booking_router() 掛載進既有 FastAPI app。"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
from collections import OrderedDict
from pathlib import Path

from fastapi import APIRouter, FastAPI, Header, HTTPException, Query, Request

from .config import env, load_config, now_taipei
from .flow import BookingFlow
from .llm_fallback import build_classifier_from_env
from .line_client import LineMessagingClient, parse_line_events, verify_line_signature
from .models import ShopConfig
from .reminder import run_reminders
from .repo import BookingRepo, CsvBookingRepo, GoogleSheetsRepo, InMemoryRepo

log = logging.getLogger("linebot_booking")

MAX_BODY_BYTES = 1_000_000  # LINE webhook 遠小於此；驗簽前先限制，避免被灌大包耗盡記憶體


def build_repo() -> BookingRepo:
    """依環境變數 BOOKING_REPO 建立儲存層（memory / csv / gsheets）。"""
    kind = env("BOOKING_REPO", "csv").lower()
    if kind == "memory":
        return InMemoryRepo()
    if kind == "gsheets":
        return GoogleSheetsRepo()
    if kind == "csv":
        return CsvBookingRepo(env("BOOKING_CSV_PATH", "./data/bookings.csv"))
    raise ValueError(f"不支援的 BOOKING_REPO：{kind!r}（可選 memory / csv / gsheets）")


def create_booking_router(
    *,
    cfg: ShopConfig,
    repo: BookingRepo,
    line_client: LineMessagingClient,
    flow: BookingFlow | None = None,
    channel_secret: str | None = None,
    task_secret: str | None = None,
    standalone_menu: bool = True,
) -> APIRouter:
    """建立預約路由（/webhook/line 與 /tasks/remind），可獨立使用或掛載到既有的 FastAPI app。"""
    router = APIRouter()
    booking_flow = flow or BookingFlow(cfg=cfg, repo=repo, line_client=line_client)
    secret_val = channel_secret if channel_secret is not None else env("LINE_CHANNEL_SECRET")
    task_secret_val = task_secret if task_secret is not None else env("TASK_SECRET")

    if not secret_val:
        log.warning("LINE_CHANNEL_SECRET 未設定：所有 /webhook/line 請求都會被拒絕（403）。請在環境變數設定後重啟。")
    if not task_secret_val:
        log.warning("TASK_SECRET 未設定：/tasks/remind 會一律回 403（提醒功能停用）。")

    # shortcut: 單實例記憶體去重，多實例 Cloud Run 需改用共用儲存（如試算表/Redis）
    seen_events: OrderedDict[str, None] = OrderedDict()

    @router.post("/webhook/line")
    async def webhook_line(
        request: Request,
        x_line_signature: str = Header(default="", alias="X-Line-Signature"),
    ):
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > MAX_BODY_BYTES:
            raise HTTPException(status_code=413, detail="payload too large")
        chunks, size = [], 0
        async for chunk in request.stream():  # chunked 傳輸沒有 Content-Length，邊讀邊檢查
            size += len(chunk)
            if size > MAX_BODY_BYTES:
                raise HTTPException(status_code=413, detail="payload too large")
            chunks.append(chunk)
        body = b"".join(chunks)
        if not verify_line_signature(secret_val, body, x_line_signature):
            raise HTTPException(status_code=403, detail="invalid signature")
        try:
            payload = json.loads(body)
        except (ValueError, RecursionError):
            raise HTTPException(status_code=400, detail="invalid json")
        events = payload.get("events", []) if isinstance(payload, dict) else None
        if not isinstance(events, list):
            raise HTTPException(status_code=400, detail="invalid payload")

        handled = 0
        for event_id, user_id, _ev_type, text_or_data, reply_token in parse_line_events(payload, with_event_id=True):
            # LINE 重送（webhookEventId 相同）時只處理一次，避免重複建立預約／重複通知
            if event_id:
                if event_id in seen_events:
                    continue
                seen_events[event_id] = None
                while len(seen_events) > 2000:
                    seen_events.popitem(last=False)
            try:
                # 放到執行緒：儲存層與（開啟時）語言模型呼叫都是同步阻塞的
                handler = booking_flow.handle_standalone if standalone_menu else booking_flow.try_handle
                msgs = await asyncio.to_thread(handler, user_id, text_or_data)
                if msgs and reply_token:
                    ok = await asyncio.to_thread(line_client.reply, reply_token, msgs)
                    if not ok and user_id:  # reply 失敗（token 過期、LINE 5xx）：改用 push 補發，避免客人收不到確認
                        log.warning("reply 失敗，改用 push 補發")
                        ok = await asyncio.to_thread(line_client.push, user_id, msgs)
                    if ok:
                        handled += 1
            except Exception:
                seen_events.pop(event_id, None)  # 失敗的事件允許 LINE 重送後再處理
                log.exception("處理 LINE 事件失敗")
        return {"ok": True, "handled": handled}

    @router.post("/tasks/remind")
    async def tasks_remind(
        hours_before: float | None = Query(default=None, gt=0, le=720),
        x_task_secret: str = Header(default="", alias="X-Task-Secret"),
    ):
        # 未設定 TASK_SECRET 時一律拒絕（fail closed），避免任何人都能觸發推播
        if not task_secret_val or not hmac.compare_digest(task_secret_val.encode(), x_task_secret.encode()):
            raise HTTPException(status_code=403, detail="invalid task secret")
        result = await asyncio.to_thread(
            run_reminders,
            repo=repo,
            line_client=line_client,
            cfg=cfg,
            hours_before=hours_before,
            now_fn=booking_flow.now_fn,
            lang_of=booking_flow.lang_of,
        )
        return {"ok": True, **result}

    return router


def create_app(
    *,
    cfg: ShopConfig | None = None,
    repo: BookingRepo | None = None,
    line_client: LineMessagingClient | None = None,
    flow: BookingFlow | None = None,
    channel_secret: str | None = None,
    task_secret: str | None = None,
    config_path: str | Path | None = None,
) -> FastAPI:
    shop_cfg = cfg or load_config(config_path)
    booking_repo = repo or build_repo()
    client = line_client or LineMessagingClient()
    booking_flow = flow or BookingFlow(cfg=shop_cfg, repo=booking_repo, line_client=client, now_fn=now_taipei, llm=build_classifier_from_env())

    # 不公開 /docs、/redoc、/openapi.json，減少對外暴露的端點資訊
    app = FastAPI(title=f"{shop_cfg.shop_name} LINE Booking", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.cfg = shop_cfg
    app.state.repo = booking_repo
    app.state.flow = booking_flow
    app.state.line_client = client

    @app.get("/healthz")
    def healthz():
        return {"status": "ok", "shop": shop_cfg.shop_name, "timezone": shop_cfg.timezone}

    app.include_router(
        create_booking_router(
            cfg=shop_cfg,
            repo=booking_repo,
            line_client=client,
            flow=booking_flow,
            channel_secret=channel_secret,
            task_secret=task_secret,
            standalone_menu=True,
        )
    )
    return app


app = create_app()
