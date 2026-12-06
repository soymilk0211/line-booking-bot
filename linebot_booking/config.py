"""讀取 config.yaml 與環境變數設定。時區一律使用 Asia/Taipei。"""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

import yaml

from .i18n import SUPPORTED
from .models import TAIPEI_TZ, WEEKDAY_KEYS, Service, ShopConfig


def env(key: str, default: str = "") -> str:
    return os.getenv(key, default).strip()


def env_bool(key: str, default: bool) -> bool:
    v = env(key)
    return default if not v else v.lower() in {"1", "true", "yes", "on"}


def now_taipei() -> datetime:
    return datetime.now(TAIPEI_TZ)


def _check_hhmm(label: str, value: str) -> None:
    try:
        h, m = value.split(":")
        if not (0 <= int(h) <= 23 and 0 <= int(m) <= 59):
            raise ValueError
    except ValueError:
        raise ValueError(f"{label} 的時間格式不正確：{value!r}，請寫成 HH:MM（例如 10:00）") from None


def _positive(label: str, value: int) -> int:
    if value <= 0:
        raise ValueError(f"config.yaml 的 {label} 必須是大於 0 的整數，目前是 {value}")
    return value


def load_config(path: str | Path | None = None) -> ShopConfig:
    cfg_path = Path(path or env("BOOKING_CONFIG_PATH") or Path(__file__).resolve().parent.parent / "config.yaml")
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}

    tz_name = raw.get("timezone") or "Asia/Taipei"
    if tz_name != "Asia/Taipei":
        raise ValueError(f"本模組時區固定為 Asia/Taipei，收到：{tz_name!r}")

    raw_hours = raw.get("business_hours") or {}
    business_hours: dict[str, tuple[str, str] | None] = {}
    for day in WEEKDAY_KEYS:
        val = raw_hours.get(day)
        if not val:
            business_hours[day] = None
        else:
            if not (isinstance(val, list) and len(val) == 2):
                raise ValueError(f"business_hours.{day} 格式需為 [開始, 結束] 或 null")
            business_hours[day] = (str(val[0]), str(val[1]))
            for t in business_hours[day]:
                _check_hhmm(f"business_hours.{day}", t)

    closed_dates = frozenset(str(d).strip() for d in (raw.get("closed_dates") or []) if str(d).strip())

    services = tuple(
        Service(
            id=str(s["id"]).strip(),
            name=str(s["name"]).strip(),
            duration_minutes=int(s["duration_minutes"]),
            price=int(s.get("price", 0)),
            name_en=str(s.get("name_en", "")).strip(),
        )
        for s in (raw.get("services") or [])
    )
    if not services:
        raise ValueError("config.yaml 至少需要設定一項 services")
    if len({sv.id for sv in services}) != len(services):
        raise ValueError("config.yaml 的 services 有重複的 id，每項服務的 id 必須唯一")
    for sv in services:
        _positive(f"services[{sv.id}].duration_minutes", sv.duration_minutes)

    default_lang = env("DEFAULT_LANGUAGE") or str(raw.get("default_language", "zh_TW"))
    if default_lang not in SUPPORTED:
        raise ValueError(f"default_language 不支援：{default_lang!r}（可選 {', '.join(SUPPORTED)}）")
    auto_detect = env_bool("AUTO_DETECT_LANGUAGE", bool(raw.get("auto_detect_language", True)))

    return ShopConfig(
        shop_name_en=str(raw.get("shop_name_en", "")).strip(),
        default_lang=default_lang,
        auto_detect_lang=auto_detect,
        shop_name=str(raw.get("shop_name", "預約系統")).strip(),
        timezone="Asia/Taipei",
        slot_interval_minutes=_positive("slot_interval_minutes", int(raw.get("slot_interval_minutes", 30))),
        booking_days_ahead=_positive("booking_days_ahead", int(raw.get("booking_days_ahead", 14))),
        reminder_hours_before=_positive("reminder_hours_before", int(raw.get("reminder_hours_before", 24))),
        capacity=_positive("capacity", int(raw.get("capacity", 1))),
        max_active_bookings_per_user=_positive(
            "max_active_bookings_per_user", int(raw.get("max_active_bookings_per_user", 3))
        ),
        business_hours=business_hours,
        closed_dates=closed_dates,
        services=services,
    )
