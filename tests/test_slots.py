"""時段計算測試：跨公休、營業結束前不夠長、已滿重疊、取消釋放、過去時段。"""
from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime

from linebot_booking.models import TAIPEI_TZ, Booking
from linebot_booking.slots import get_available_dates, get_available_slots, is_closed_date


def _make_booking(date_str: str, start: str, end: str, status: str = "confirmed") -> Booking:
    return Booking(
        booking_id="BK20261207-AAAAAA",
        user_id="U1",
        user_name="測試客人",
        service_id="cut",
        service_name="洗剪造型",
        date_str=date_str,
        start_time=start,
        end_time=end,
        duration_minutes=60,
        status=status,
    )


def test_available_dates_skips_weekly_and_specific_closed_days(sample_cfg):
    # 2026-12-07 是週一；12-08 週二（固定公休）；12-10 週四（特定公休）
    assert is_closed_date(sample_cfg, date(2026, 12, 7)) is False
    assert is_closed_date(sample_cfg, date(2026, 12, 8)) is True
    assert is_closed_date(sample_cfg, date(2026, 12, 10)) is True

    dates = get_available_dates(sample_cfg, date(2026, 12, 7), max_dates=5)
    assert [d.isoformat() for d in dates] == [
        "2026-12-07",  # 週一
        "2026-12-09",  # 週三（跳過週二）
        "2026-12-11",  # 週五（跳過週四特定公休）
        "2026-12-12",  # 週六
        "2026-12-13",  # 週日
    ]


def test_closed_day_returns_no_slots(sample_cfg):
    svc = sample_cfg.get_service("cut")
    assert get_available_slots(sample_cfg, date(2026, 12, 8), svc, []) == []
    assert get_available_slots(sample_cfg, date(2026, 12, 10), svc, []) == []


def test_slots_respect_closing_time_for_service_duration(sample_cfg):
    # 週日 2026-12-13 營業 11:00 ~ 16:00
    sun = date(2026, 12, 13)

    # 60 分鐘服務：最後可約 15:00（15:30 結束於 16:30 超過 16:00）
    cut_slots = get_available_slots(sample_cfg, sun, sample_cfg.get_service("cut"), [])
    assert cut_slots[0] == "11:00"
    assert cut_slots[-1] == "15:00"
    assert "15:30" not in cut_slots

    # 120 分鐘服務：最後可約 14:00（14:30 結束於 16:30 超過 16:00）
    color_slots = get_available_slots(sample_cfg, sun, sample_cfg.get_service("color"), [])
    assert color_slots == ["11:00", "11:30", "12:00", "12:30", "13:00", "13:30", "14:00"]

    # 45 分鐘服務（間隔 30 分鐘）：15:00 結束於 15:45 OK；15:30 結束於 16:15 不夠長
    spa_slots = get_available_slots(sample_cfg, sun, sample_cfg.get_service("spa"), [])
    assert spa_slots[-1] == "15:00"
    assert "15:30" not in spa_slots


def test_slots_exclude_overlapping_confirmed_bookings(sample_cfg):
    # 週日 11:00 ~ 16:00，已有 12:00-13:00 預約
    sun = date(2026, 12, 13)
    existing = [_make_booking("2026-12-13", "12:00", "13:00", status="confirmed")]
    cut = sample_cfg.get_service("cut")  # 60 分鐘

    slots = get_available_slots(sample_cfg, sun, cut, existing)
    # 11:00 (11-12) OK
    # 11:30 (11:30-12:30) 重疊 -> 排除
    # 12:00 (12-13) 重疊 -> 排除
    # 12:30 (12:30-13:30) 重疊 -> 排除
    # 13:00 (13-14) OK
    assert slots == ["11:00", "13:00", "13:30", "14:00", "14:30", "15:00"]


def test_cancelled_booking_does_not_block_slot(sample_cfg):
    sun = date(2026, 12, 13)
    existing = [_make_booking("2026-12-13", "12:00", "13:00", status="cancelled")]
    slots = get_available_slots(sample_cfg, sun, sample_cfg.get_service("cut"), existing)
    assert "12:00" in slots


def test_past_slots_on_same_day_are_excluded(sample_cfg):
    sun = date(2026, 12, 13)
    now = datetime(2026, 12, 13, 13, 0, tzinfo=TAIPEI_TZ)
    slots = get_available_slots(sample_cfg, sun, sample_cfg.get_service("cut"), [], now=now)
    # 13:00 <= now 被排除，從 13:30 開始
    assert slots == ["13:30", "14:00", "14:30", "15:00"]


def test_capacity_allows_multiple_concurrent_bookings(sample_cfg):
    cfg2 = replace(sample_cfg, capacity=2)
    sun = date(2026, 12, 13)
    one = [_make_booking("2026-12-13", "12:00", "13:00")]
    two = [
        _make_booking("2026-12-13", "12:00", "13:00"),
        _make_booking("2026-12-13", "12:00", "13:00"),
    ]
    cut = cfg2.get_service("cut")
    assert "12:00" in get_available_slots(cfg2, sun, cut, one)
    assert "12:00" not in get_available_slots(cfg2, sun, cut, two)


def test_load_default_config_yaml():
    from linebot_booking.config import load_config

    cfg = load_config()
    assert cfg.timezone == "Asia/Taipei"
    assert len(cfg.services) >= 1
    assert cfg.business_hours["tue"] is None

