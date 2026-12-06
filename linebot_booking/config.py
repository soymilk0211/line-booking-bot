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
        slot_interval_minutes=int(raw.get("slot_interval_minutes", 30)),
        booking_days_ahead=int(raw.get("booking_days_ahead", 14)),
        reminder_hours_before=int(raw.get("reminder_hours_before", 24)),
        capacity=int(raw.get("capacity", 1)),
        business_hours=business_hours,
        closed_dates=closed_dates,
        services=services,
    )
