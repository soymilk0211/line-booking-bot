"""預約對話狀態機（選服務 → 選日期 → 選時段 → 確認 → 完成；查詢/取消自己的預約）。"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Callable

from . import messages
from .config import now_taipei
from .line_client import LineMessagingClient
from .models import TAIPEI_TZ, SessionState, ShopConfig
from .repo import BookingNotFoundError, BookingRepo, SlotUnavailableError
from .slots import compute_end_time, get_available_dates, get_available_slots, is_closed_date

START_KEYWORDS = {"預約", "我要預約", "開始預約", "線上預約", "book:start"}
MY_BOOKINGS_KEYWORDS = {"我的預約", "查詢預約", "查預約", "取消預約", "book:my"}
ABORT_KEYWORDS = {"取消", "取消操作", "結束", "重新開始", "book:abort"}
CONFIRM_KEYWORDS = {"確認", "確認預約", "book:confirm"}

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TIME_RE = re.compile(r"^\d{2}:\d{2}$")
CANCEL_CMD_RE = re.compile(r"^(?:book:cancel:|取消\s+)(BK[A-Za-z0-9-]+)$")


class BookingFlow:
    """管理每位使用者的預約對話流程。

    整合進既有機器人時，可在 webhook 呼叫 `try_handle(user_id, text_or_data)`：
    - 若回傳 `list[dict]`：代表此訊息屬於預約流程，直接回覆這些 LINE 訊息即可。
    - 若回傳 `None`：代表與預約無關，交回 宿主原有的客服邏輯處理。
    """

    def __init__(
        self,
        cfg: ShopConfig,
        repo: BookingRepo,
        line_client: LineMessagingClient | None = None,
        now_fn: Callable[[], datetime] = now_taipei,
        session_ttl_minutes: int = 30,
    ):
        self.cfg = cfg
        self.repo = repo
        self.line_client = line_client
        self.now_fn = now_fn
        self.session_ttl = timedelta(minutes=session_ttl_minutes)
        self._sessions: dict[str, SessionState] = {}

    def _now(self) -> datetime:
        return self.now_fn().astimezone(self.cfg.tz)

    def get_session(self, user_id: str) -> SessionState | None:
        st = self._sessions.get(user_id)
        if st is None:
            return None
        if self._now() - st.updated_at > self.session_ttl:
            self._sessions.pop(user_id, None)
            return None
        return st

    def _set_session(self, user_id: str, **kwargs) -> SessionState:
        st = self._sessions.get(user_id) or SessionState(user_id=user_id)
        for k, v in kwargs.items():
            setattr(st, k, v)
        st.updated_at = self._now()
        self._sessions[user_id] = st
        return st

    def clear_session(self, user_id: str) -> None:
        self._sessions.pop(user_id, None)

    def try_handle(
        self,
        user_id: str,
        text_or_data: str,
        user_name: str = "",
    ) -> list[dict] | None:
        """處理預約相關訊息；若非預約指令且無進行中流程，回傳 None。"""
        raw = (text_or_data or "").strip()
        if not raw:
            return None

        now = self._now()

        # 1. 全域指令：取消特定編號的預約
        m_cancel = CANCEL_CMD_RE.match(raw)
        if m_cancel:
            booking_id = m_cancel.group(1)
            return self._handle_cancel_booking(user_id, booking_id, now)

        # 2. 全域指令：查詢我的預約
        if raw in MY_BOOKINGS_KEYWORDS:
            self.clear_session(user_id)
            return self._handle_my_bookings(user_id, now)

        # 3. 全域指令：開始新預約
        if raw in START_KEYWORDS:
            self._set_session(user_id, step="select_service", service_id=None, date_str=None, start_time=None)
            return [messages.service_selection_message(self.cfg.shop_name, self.cfg.services)]

        # 4. 檢查是否有進行中的預約狀態（或預約 postback）
        st = self.get_session(user_id)
        if st is None or st.step == "idle":
            if raw.startswith("book:"):
                return [messages.text_message("操作已逾時或無效，請重新輸入「我要預約」。")]
            return None

        # 5. 流程中放棄
        if raw in ABORT_KEYWORDS:
            self.clear_session(user_id)
            return [messages.text_message("已取消本次預約操作。需要時隨時輸入「我要預約」。")]

        # 6. 依目前步驟處理
        if st.step == "select_service":
            return self._step_select_service(user_id, raw, now)
        if st.step == "select_date":
            return self._step_select_date(user_id, st, raw, now)
        if st.step == "select_slot":
            return self._step_select_slot(user_id, st, raw, now)
        if st.step == "confirm":
            return self._step_confirm(user_id, user_name, st, raw, now)

        self.clear_session(user_id)
        return None

    def handle_standalone(self, user_id: str, text_or_data: str, user_name: str = "") -> list[dict]:
        """獨立執行模式：非預約訊息時回覆主選單。"""
        msgs = self.try_handle(user_id, text_or_data, user_name=user_name)
        if msgs is not None:
            return msgs
        return [messages.menu_message(self.cfg.shop_name)]

    # ---------- 各步驟實作 ----------

    def _step_select_service(self, user_id: str, raw: str, now: datetime) -> list[dict]:
        svc = None
        if raw.startswith("book:service:"):
            svc = self.cfg.get_service(raw.removeprefix("book:service:"))
        else:
            svc = self.cfg.get_service_by_name(raw)
        if svc is None:
            return [
                messages.text_message("找不到此服務項目，請從下方按鈕重新選擇："),
                messages.service_selection_message(self.cfg.shop_name, self.cfg.services),
            ]
        dates = get_available_dates(self.cfg, now.date(), max_dates=12)
        self._set_session(user_id, step="select_date", service_id=svc.id, date_str=None, start_time=None)
        return [messages.date_selection_message(svc, dates)]

    def _step_select_date(self, user_id: str, st: SessionState, raw: str, now: datetime) -> list[dict]:
        svc = self.cfg.get_service(st.service_id or "")
        if svc is None:
            self.clear_session(user_id)
            return [messages.service_selection_message(self.cfg.shop_name, self.cfg.services)]

        date_str = raw.removeprefix("book:date:") if raw.startswith("book:date:") else raw
        if not DATE_RE.match(date_str):
            dates = get_available_dates(self.cfg, now.date(), max_dates=12)
            return [
                messages.text_message("日期格式不正確，請點選下方日期按鈕（或輸入 YYYY-MM-DD）："),
                messages.date_selection_message(svc, dates),
            ]
        try:
            target_date = date.fromisoformat(date_str)
        except ValueError:
            dates = get_available_dates(self.cfg, now.date(), max_dates=12)
            return [messages.date_selection_message(svc, dates)]

        max_date = now.date() + timedelta(days=self.cfg.booking_days_ahead - 1)
        if target_date < now.date() or target_date > max_date:
            dates = get_available_dates(self.cfg, now.date(), max_dates=12)
            return [
                messages.text_message(f"僅開放預約今日起 {self.cfg.booking_days_ahead} 天內的日期，請重新選擇："),
                messages.date_selection_message(svc, dates),
            ]

        if is_closed_date(self.cfg, target_date):
            dates = get_available_dates(self.cfg, now.date(), max_dates=12)
            return [
                messages.text_message(f"{date_str} 為公休日，請選擇其他日期："),
                messages.date_selection_message(svc, dates),
            ]

        existing = self.repo.list_by_date(date_str)
        slots = get_available_slots(self.cfg, target_date, svc, existing, now=now)
        if not slots:
            dates = get_available_dates(self.cfg, now.date(), max_dates=12)
            return [
                messages.text_message(f"{date_str} 已無可預約時段，請選擇其他日期："),
                messages.date_selection_message(svc, dates),
            ]

        self._set_session(user_id, step="select_slot", date_str=date_str, start_time=None)
        return [messages.slot_selection_message(svc, target_date, slots)]

    def _step_select_slot(self, user_id: str, st: SessionState, raw: str, now: datetime) -> list[dict]:
        svc = self.cfg.get_service(st.service_id or "")
        if svc is None or not st.date_str:
            self.clear_session(user_id)
            return [messages.service_selection_message(self.cfg.shop_name, self.cfg.services)]

        if raw in ("book:back:date", "重選日期"):
            dates = get_available_dates(self.cfg, now.date(), max_dates=12)
            self._set_session(user_id, step="select_date", date_str=None, start_time=None)
            return [messages.date_selection_message(svc, dates)]

        slot_str = raw.removeprefix("book:slot:") if raw.startswith("book:slot:") else raw
        target_date = date.fromisoformat(st.date_str)
        existing = self.repo.list_by_date(st.date_str)
        slots = get_available_slots(self.cfg, target_date, svc, existing, now=now)

        if not TIME_RE.match(slot_str) or slot_str not in slots:
            return [
                messages.text_message("此時段不可預約或格式不符，請從目前可用時段重新選擇："),
                messages.slot_selection_message(svc, target_date, slots),
            ]

        end_time = compute_end_time(slot_str, svc.duration_minutes)
        self._set_session(user_id, step="confirm", start_time=slot_str)
        return [messages.confirm_booking_message(self.cfg.shop_name, svc, target_date, slot_str, end_time)]

    def _step_confirm(
        self,
        user_id: str,
        user_name: str,
        st: SessionState,
        raw: str,
        now: datetime,
    ) -> list[dict]:
        svc = self.cfg.get_service(st.service_id or "")
        if svc is None or not st.date_str or not st.start_time:
            self.clear_session(user_id)
            return [messages.service_selection_message(self.cfg.shop_name, self.cfg.services)]

        if raw in ("book:back:slot", "重選時段"):
            target_date = date.fromisoformat(st.date_str)
            existing = self.repo.list_by_date(st.date_str)
            slots = get_available_slots(self.cfg, target_date, svc, existing, now=now)
            self._set_session(user_id, step="select_slot", start_time=None)
            return [messages.slot_selection_message(svc, target_date, slots)]

        if raw not in CONFIRM_KEYWORDS:
            end_time = compute_end_time(st.start_time, svc.duration_minutes)
            return [
                messages.text_message("請點選「確認預約」完成預約，或點選「取消」。"),
                messages.confirm_booking_message(
                    self.cfg.shop_name, svc, date.fromisoformat(st.date_str), st.start_time, end_time
                ),
            ]

        try:
            booking = self.repo.create_if_available(
                cfg=self.cfg,
                user_id=user_id,
                user_name=user_name,
                service=svc,
                date_str=st.date_str,
                start_time=st.start_time,
                now=now,
            )
        except SlotUnavailableError:
            target_date = date.fromisoformat(st.date_str)
            existing = self.repo.list_by_date(st.date_str)
            remaining = get_available_slots(self.cfg, target_date, svc, existing, now=now)
            lost_time = st.start_time  # _set_session 會清掉 st.start_time，先留存
            self._set_session(user_id, step="select_slot", start_time=None)
            return [
                messages.text_message(f"抱歉，{st.date_str} {lost_time} 剛剛已被他人搶先預約，請改選其他時段："),
                messages.slot_selection_message(svc, target_date, remaining),
            ]

        self.clear_session(user_id)

        # 通知老闆（best-effort：通知失敗不影響客人預約結果）
        if self.line_client is not None:
            subject, body = messages.owner_new_booking_text(self.cfg.shop_name, booking)
            self.line_client.notify_owner(subject, body)

        return [messages.booking_done_message(self.cfg.shop_name, booking)]

    def _handle_my_bookings(self, user_id: str, now: datetime) -> list[dict]:
        all_user = self.repo.list_by_user(user_id, include_cancelled=False)
        upcoming = [b for b in all_user if b.start_dt(TAIPEI_TZ) >= now]
        return [messages.my_bookings_message(upcoming)]

    def _handle_cancel_booking(self, user_id: str, booking_id: str, now: datetime) -> list[dict]:
        try:
            b = self.repo.cancel(booking_id, user_id, now)
        except BookingNotFoundError:
            return [messages.text_message(f"找不到屬於您的預約編號 {booking_id}。")]
        return [
            messages.text_message(
                f"已為您取消預約：\n• 編號：{b.booking_id}\n• 項目：{b.service_name}\n• 原訂時間：{b.date_str} {b.start_time}"
            )
        ]
