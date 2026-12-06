"""資料模型定義（服務、店家設定、預約紀錄、對話狀態）。"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

TAIPEI_TZ = ZoneInfo("Asia/Taipei")

WEEKDAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


@dataclass(frozen=True)
class Service:
    id: str
    name: str
    duration_minutes: int
    price: int = 0
    name_en: str = ""  # 英文顯示名稱；留空則英文介面也顯示 name

    def label(self, lang: str) -> str:
        return self.name_en if lang == "en" and self.name_en else self.name


@dataclass(frozen=True)
class ShopConfig:
    shop_name: str
    timezone: str = "Asia/Taipei"
    slot_interval_minutes: int = 30
    booking_days_ahead: int = 14
    reminder_hours_before: int = 24
    capacity: int = 1
    max_active_bookings_per_user: int = 3  # 每位客人同時有效（未來）預約上限，防止單一帳號霸佔時段
    business_hours: dict[str, tuple[str, str] | None] = field(default_factory=dict)
    closed_dates: frozenset[str] = field(default_factory=frozenset)
    services: tuple[Service, ...] = field(default_factory=tuple)
    shop_name_en: str = ""
    default_lang: str = "zh_TW"
    auto_detect_lang: bool = True

    def shop_label(self, lang: str) -> str:
        return self.shop_name_en if lang == "en" and self.shop_name_en else self.shop_name

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    def get_service(self, service_id: str) -> Service | None:
        for svc in self.services:
            if svc.id == service_id:
                return svc
        return None

    def get_service_by_name(self, name: str) -> Service | None:
        target = name.strip()
        for svc in self.services:
            if svc.name == target or svc.id == target or target.casefold() in (svc.name_en.casefold(), svc.id.casefold()):
                return svc
        return None


@dataclass
class Booking:
    booking_id: str
    user_id: str
    user_name: str
    service_id: str
    service_name: str
    date_str: str          # YYYY-MM-DD
    start_time: str        # HH:MM
    end_time: str          # HH:MM
    duration_minutes: int
    status: str = "confirmed"  # confirmed | cancelled
    created_at: str = ""       # ISO-8601 (Asia/Taipei)
    cancelled_at: str = ""
    reminded_at: str = ""

    def start_dt(self, tz: ZoneInfo = TAIPEI_TZ) -> datetime:
        return datetime.strptime(f"{self.date_str} {self.start_time}", "%Y-%m-%d %H:%M").replace(tzinfo=tz)

    def end_dt(self, tz: ZoneInfo = TAIPEI_TZ) -> datetime:
        return datetime.strptime(f"{self.date_str} {self.end_time}", "%Y-%m-%d %H:%M").replace(tzinfo=tz)


@dataclass
class SessionState:
    user_id: str
    step: str = "idle"  # idle | select_service | select_date | select_slot | confirm
    service_id: str | None = None
    date_str: str | None = None
    start_time: str | None = None
    updated_at: datetime = field(default_factory=lambda: datetime.now(TAIPEI_TZ))
