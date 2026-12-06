"""預約對話狀態機（選服務 → 選日期 → 選時段 → 確認 → 完成；查詢/取消自己的預約）。"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Callable

from . import commands, messages
from .config import now_taipei
from .i18n import LangPrefs, detect_lang, fmt_time, parse_time, t
from .line_client import LineMessagingClient
from .models import TAIPEI_TZ, Booking, Service, SessionState, ShopConfig
from .llm_fallback import IntentClassifier
from .repo import BookingNotFoundError, BookingRepo, SlotUnavailableError
from .slots import compute_end_time, get_available_dates, get_available_slots, is_closed_date

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
CANCEL_CMD_RE = re.compile(r"^(?:book:cancel:|取消\s+|cancel\s+)(BK[A-Za-z0-9-]{1,30})$", re.IGNORECASE)

MAX_SESSIONS = 5000  # 同時進行中的對話上限

# 模型（備援）回傳的意圖 -> 內部指令
LLM_INTENT_TO_CMD = {"book": "start", "my_bookings": "my", "cancel": "my", "menu": "menu", "help": "help"}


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
        llm: IntentClassifier | None = None,
    ):
        self.cfg = cfg
        self.repo = repo
        self.line_client = line_client
        self.now_fn = now_fn
        self.session_ttl = timedelta(minutes=session_ttl_minutes)
        self._sessions: dict[str, SessionState] = {}
        self.llm = llm
        self.prefs = LangPrefs()

    def lang_of(self, user_id: str) -> str:
        """使用者目前的回覆語言（關閉自動偵測時固定為店家預設）。"""
        pref = self.prefs.get(user_id)
        if pref is None or not self.cfg.auto_detect_lang:
            return self.cfg.default_lang
        return pref.lang

    def _update_lang(self, user_id: str, raw: str, cmd: tuple[str, str | None] | None) -> str:
        """依指令語言／第一句語言記住偏好；使用者明確切換過就不再自動改。"""
        if not self.cfg.auto_detect_lang:
            return self.cfg.default_lang
        pref = self.prefs.get(user_id)
        if cmd and cmd[0] in ("lang_en", "lang_zh"):
            self.prefs.set(user_id, "en" if cmd[0] == "lang_en" else "zh_TW", explicit=True)
        elif pref is None or not pref.explicit:
            detected = cmd[1] if cmd else (detect_lang(raw) if pref is None and not raw.startswith(("book:", "lang:")) else None)
            if detected:
                self.prefs.set(user_id, detected, explicit=False)
        return self.lang_of(user_id)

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
        if len(self._sessions) >= MAX_SESSIONS and user_id not in self._sessions:
            self._evict_sessions()
        for k, v in kwargs.items():
            setattr(st, k, v)
        st.updated_at = self._now()
        self._sessions[user_id] = st
        return st

    def _evict_sessions(self) -> None:
        """session 數達上限：先清過期的，仍滿就丟最舊的，避免記憶體無限成長。"""
        now = self._now()
        for uid in [u for u, s in self._sessions.items() if now - s.updated_at > self.session_ttl]:
            del self._sessions[uid]
        while len(self._sessions) >= MAX_SESSIONS:
            del self._sessions[next(iter(self._sessions))]

    def clear_session(self, user_id: str) -> None:
        self._sessions.pop(user_id, None)

    def try_handle(
        self,
        user_id: str,
        text_or_data: str,
        user_name: str = "",
        standalone: bool = False,
    ) -> list[dict] | None:
        """處理預約相關訊息；若非預約指令且無進行中流程，回傳 None。

        standalone=True（獨立執行）時另外處理 menu／help 指令；嵌入宿主時不攔截，交回宿主。
        """
        raw = (text_or_data or "").strip()
        if not raw:
            return None

        now = self._now()

        # 1. 全域指令：取消特定編號的預約（編號一律大寫）
        m_cancel = CANCEL_CMD_RE.match(raw)
        if m_cancel:
            self._update_lang(user_id, raw, None)
            return self._handle_cancel_booking(user_id, m_cancel.group(1).upper(), now)

        cmd = commands.match(raw)
        if cmd and cmd[0] in ("lang_en", "lang_zh") and not self.cfg.auto_detect_lang:
            cmd = None  # 固定單一語言：不接受切換
        lang = self._update_lang(user_id, raw, cmd)
        intent = cmd[0] if cmd else None

        # 2. 全域指令：切換語言、說明、選單
        if intent in ("lang_en", "lang_zh"):
            return [messages.language_switched_message(lang)]
        if standalone and intent == "help":
            return [messages.help_message(lang)]
        if standalone and intent == "menu":
            return [messages.menu_message(self.cfg.shop_label(lang), lang)]

        # 3. 全域指令：查詢我的預約／開始新預約
        if intent == "my":
            self.clear_session(user_id)
            return self._handle_my_bookings(user_id, now, lang)
        if intent == "start":
            return self._start_booking(user_id, lang)

        # 4. 檢查是否有進行中的預約狀態（或預約 postback）
        st = self.get_session(user_id)
        if st is None or st.step == "idle":
            if raw.startswith("book:"):
                return [messages.text_message(t(lang, "flow.expired"))]
            return None if intent else self._fallback_to_llm(user_id, raw, standalone, now)

        # 5. 流程中放棄
        if intent == "abort":
            self.clear_session(user_id)
            return [messages.text_message(t(lang, "flow.aborted"))]

        # 6. 依目前步驟處理
        if st.step == "select_service":
            return self._step_select_service(user_id, raw, now, lang)
        if st.step == "select_date":
            return self._step_select_date(user_id, st, raw, now, lang)
        if st.step == "select_slot":
            return self._step_select_slot(user_id, st, raw, now, lang)
        if st.step == "confirm":
            return self._step_confirm(user_id, user_name, st, raw, intent == "confirm", now, lang)

        self.clear_session(user_id)
        return None

    def handle_standalone(self, user_id: str, text_or_data: str, user_name: str = "") -> list[dict]:
        """獨立執行模式：非預約訊息時回覆雙語提示與按鈕。"""
        msgs = self.try_handle(user_id, text_or_data, user_name=user_name, standalone=True)
        return msgs if msgs is not None else [messages.unknown_message()]

    def _start_booking(self, user_id: str, lang: str) -> list[dict]:
        self._set_session(user_id, step="select_service", service_id=None, date_str=None, start_time=None)
        return [messages.service_selection_message(self.cfg.shop_label(lang), self.cfg.services, lang)]

    def _fallback_to_llm(self, user_id: str, raw: str, standalone: bool, now: datetime) -> list[dict] | None:
        """規則比對失敗才問模型；模型只給意圖，仍由原流程產生回覆。失敗／unknown 回傳 None。"""
        if self.llm is None:
            return None
        res = self.llm.classify(user_id, raw)
        if res is None:
            return None
        if res.lang and self.cfg.auto_detect_lang:
            pref = self.prefs.get(user_id)
            if pref is None or not pref.explicit:
                self.prefs.set(user_id, res.lang, explicit=False)
        lang = self.lang_of(user_id)
        cmd = LLM_INTENT_TO_CMD.get(res.intent)
        if cmd == "start":
            return self._start_booking(user_id, lang)
        if cmd == "my":
            return self._handle_my_bookings(user_id, now, lang)  # 「取消」只列出自己的預約，由客人按鈕確認
        if standalone and cmd == "help":
            return [messages.help_message(lang)]
        if standalone and cmd == "menu":
            return [messages.menu_message(self.cfg.shop_label(lang), lang)]
        return None

    # ---------- 各步驟實作 ----------

    def _shop(self, lang: str) -> str:
        return self.cfg.shop_label(lang)

    def _date_choices(self, svc: Service, now: datetime, lang: str, notice: str | None = None) -> list[dict]:
        dates = get_available_dates(self.cfg, now.date(), max_dates=12)
        out = [messages.date_selection_message(svc, dates, lang)]
        return [messages.text_message(notice), *out] if notice else out

    def _slot_choices(self, svc: Service, target_date: date, now: datetime, lang: str, notice: str | None = None) -> list[dict]:
        slots = get_available_slots(self.cfg, target_date, svc, self.repo.list_by_date(target_date.isoformat()), now=now)
        out = [messages.slot_selection_message(svc, target_date, slots, lang)]
        return [messages.text_message(notice), *out] if notice else out

    def _step_select_service(self, user_id: str, raw: str, now: datetime, lang: str) -> list[dict]:
        if raw.startswith("book:service:"):
            svc = self.cfg.get_service(raw.removeprefix("book:service:"))
        else:
            svc = self.cfg.get_service_by_name(raw)
        if svc is None:
            return [
                messages.text_message(t(lang, "service.not_found")),
                messages.service_selection_message(self._shop(lang), self.cfg.services, lang),
            ]
        self._set_session(user_id, step="select_date", service_id=svc.id, date_str=None, start_time=None)
        return self._date_choices(svc, now, lang)

    def _step_select_date(self, user_id: str, st: SessionState, raw: str, now: datetime, lang: str) -> list[dict]:
        svc = self.cfg.get_service(st.service_id or "")
        if svc is None:
            self.clear_session(user_id)
            return [messages.service_selection_message(self._shop(lang), self.cfg.services, lang)]

        date_str = raw.removeprefix("book:date:") if raw.startswith("book:date:") else raw
        if not DATE_RE.match(date_str):
            return self._date_choices(svc, now, lang, t(lang, "date.bad_format"))
        try:
            target_date = date.fromisoformat(date_str)
        except ValueError:
            return self._date_choices(svc, now, lang)

        max_date = now.date() + timedelta(days=self.cfg.booking_days_ahead - 1)
        if target_date < now.date() or target_date > max_date:
            return self._date_choices(svc, now, lang, t(lang, "date.out_of_range", days=self.cfg.booking_days_ahead))

        if is_closed_date(self.cfg, target_date):
            return self._date_choices(svc, now, lang, t(lang, "date.closed", date=date_str))

        slots = get_available_slots(self.cfg, target_date, svc, self.repo.list_by_date(date_str), now=now)
        if not slots:
            return self._date_choices(svc, now, lang, t(lang, "slot.none", date=date_str))

        self._set_session(user_id, step="select_slot", date_str=date_str, start_time=None)
        return [messages.slot_selection_message(svc, target_date, slots, lang)]

    def _step_select_slot(self, user_id: str, st: SessionState, raw: str, now: datetime, lang: str) -> list[dict]:
        svc = self.cfg.get_service(st.service_id or "")
        if svc is None or not st.date_str:
            self.clear_session(user_id)
            return [messages.service_selection_message(self._shop(lang), self.cfg.services, lang)]

        if raw == "book:back:date" or raw == t(lang, "btn.reselect_date"):
            self._set_session(user_id, step="select_date", date_str=None, start_time=None)
            return self._date_choices(svc, now, lang)

        slot_str = raw.removeprefix("book:slot:") if raw.startswith("book:slot:") else parse_time(raw)
        target_date = date.fromisoformat(st.date_str)
        slots = get_available_slots(self.cfg, target_date, svc, self.repo.list_by_date(st.date_str), now=now)

        if slot_str not in slots:
            return self._slot_choices(svc, target_date, now, lang, t(lang, "slot.invalid"))

        end_time = compute_end_time(slot_str, svc.duration_minutes)
        self._set_session(user_id, step="confirm", start_time=slot_str)
        return [messages.confirm_booking_message(self._shop(lang), svc, target_date, slot_str, end_time, lang)]

    def _step_confirm(
        self,
        user_id: str,
        user_name: str,
        st: SessionState,
        raw: str,
        is_confirm: bool,
        now: datetime,
        lang: str,
    ) -> list[dict]:
        svc = self.cfg.get_service(st.service_id or "")
        if svc is None or not st.date_str or not st.start_time:
            self.clear_session(user_id)
            return [messages.service_selection_message(self._shop(lang), self.cfg.services, lang)]
        target_date = date.fromisoformat(st.date_str)

        if raw == "book:back:slot" or raw == t(lang, "btn.reselect_slot"):
            self._set_session(user_id, step="select_slot", start_time=None)
            return self._slot_choices(svc, target_date, now, lang)

        if not is_confirm:
            end_time = compute_end_time(st.start_time, svc.duration_minutes)
            return [
                messages.text_message(t(lang, "confirm.hint")),
                messages.confirm_booking_message(self._shop(lang), svc, target_date, st.start_time, end_time, lang),
            ]

        if len(self._upcoming_of(user_id, now)) >= self.cfg.max_active_bookings_per_user:
            self.clear_session(user_id)
            return [messages.text_message(t(lang, "booking.limit", limit=self.cfg.max_active_bookings_per_user))]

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
            lost = t(lang, "slot.taken", date=st.date_str, time=fmt_time(st.start_time, lang))  # 先組訊息，_set_session 會清掉 start_time
            self._set_session(user_id, step="select_slot", start_time=None)
            return self._slot_choices(svc, target_date, now, lang, lost)

        self.clear_session(user_id)

        # 通知老闆（best-effort：通知失敗不影響客人預約結果；老闆訊息用店家預設語言）
        if self.line_client is not None:
            subject, body = messages.owner_new_booking_text(self.cfg.shop_name, booking, self.cfg.default_lang)
            self.line_client.notify_owner(subject, body)

        return [messages.booking_done_message(self._shop(lang), booking, lang, svc.label(lang))]

    def display_name_of(self, booking: Booking, lang: str) -> str:
        svc = self.cfg.get_service(booking.service_id)
        return svc.label(lang) if svc else booking.service_name

    def _upcoming_of(self, user_id: str, now: datetime) -> list[Booking]:
        return [b for b in self.repo.list_by_user(user_id, include_cancelled=False) if b.start_dt(TAIPEI_TZ) >= now]

    def _handle_my_bookings(self, user_id: str, now: datetime, lang: str) -> list[dict]:
        upcoming = self._upcoming_of(user_id, now)
        return [messages.my_bookings_message(upcoming, lang, lambda b: self.display_name_of(b, lang))]

    def _handle_cancel_booking(self, user_id: str, booking_id: str, now: datetime) -> list[dict]:
        lang = self.lang_of(user_id)
        try:
            b = self.repo.cancel(booking_id, user_id, now)
        except BookingNotFoundError:
            return [messages.text_message(t(lang, "cancel.not_found", id=booking_id))]
        return [
            messages.text_message(
                t(
                    lang,
                    "cancel.done",
                    id=b.booking_id,
                    service=self.display_name_of(b, lang),
                    when=messages.when_text(b.date_str, b.start_time, b.end_time, lang),
                )
            )
        ]
