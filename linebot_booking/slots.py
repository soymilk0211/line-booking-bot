"""可預約日期與時段計算（時區固定 Asia/Taipei）。"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

from .models import TAIPEI_TZ, WEEKDAY_KEYS, Booking, Service, ShopConfig


def _parse_hhmm(hhmm: str) -> time:
    h, m = hhmm.split(":")
    return time(int(h), int(m))


def is_closed_date(cfg: ShopConfig, target_date: date) -> bool:
    """判斷某日是否公休（固定星期公休或特定公休日）。"""
    if target_date.isoformat() in cfg.closed_dates:
        return True
    day_key = WEEKDAY_KEYS[target_date.weekday()]
    return cfg.business_hours.get(day_key) is None


def get_business_window(cfg: ShopConfig, target_date: date) -> tuple[datetime, datetime] | None:
    """回傳當日營業起訖（Asia/Taipei）；若公休回傳 None。"""
    if is_closed_date(cfg, target_date):
        return None
    day_key = WEEKDAY_KEYS[target_date.weekday()]
    pair = cfg.business_hours.get(day_key)
    if not pair:
        return None
    open_t = _parse_hhmm(pair[0])
    close_t = _parse_hhmm(pair[1])
    open_dt = datetime.combine(target_date, open_t, tzinfo=cfg.tz)
    close_dt = datetime.combine(target_date, close_t, tzinfo=cfg.tz)
    if close_dt <= open_dt:
        return None
    return open_dt, close_dt


def get_available_dates(
    cfg: ShopConfig,
    start_date: date,
    max_dates: int | None = None,
) -> list[date]:
    """列出未來 booking_days_ahead 天內有營業的日期（自動跳過固定公休與特定公休日）。"""
    out: list[date] = []
    for offset in range(cfg.booking_days_ahead):
        d = start_date + timedelta(days=offset)
        if not is_closed_date(cfg, d):
            out.append(d)
            if max_dates is not None and len(out) >= max_dates:
                break
    return out


def compute_end_time(start_time: str, duration_minutes: int) -> str:
    base = datetime.strptime(start_time, "%H:%M")
    end = base + timedelta(minutes=duration_minutes)
    return end.strftime("%H:%M")


def get_available_slots(
    cfg: ShopConfig,
    target_date: date,
    service: Service,
    existing_bookings: list[Booking],
    now: datetime | None = None,
) -> list[str]:
    """計算指定日期與服務的可預約起始時段（HH:MM）。

    規則：
    1. 公休日直接回傳空陣列。
    2. 候選起始時段依 slot_interval_minutes 遞增，且 `start + duration_minutes <= close_time`。
    3. 若為當日，排除已過去的時段（candidate_start <= now）。
    4. 與既有已確認預約重疊者，重疊數達 capacity（預設 1）即不可預約。
    """
    window = get_business_window(cfg, target_date)
    if window is None:
        return []
    open_dt, close_dt = window

    now_tp = now.astimezone(cfg.tz) if now is not None else None
    duration = timedelta(minutes=service.duration_minutes)
    step = timedelta(minutes=cfg.slot_interval_minutes)

    date_str = target_date.isoformat()
    active_ranges: list[tuple[datetime, datetime]] = []
    for b in existing_bookings:
        if b.status != "confirmed" or b.date_str != date_str:
            continue
        active_ranges.append((b.start_dt(cfg.tz), b.end_dt(cfg.tz)))

    slots: list[str] = []
    cursor = open_dt
    while cursor + duration <= close_dt:
        if now_tp is not None and cursor <= now_tp:
            cursor += step
            continue
        cand_end = cursor + duration
        overlaps = sum(1 for s, e in active_ranges if s < cand_end and cursor < e)
        if overlaps < cfg.capacity:
            slots.append(cursor.strftime("%H:%M"))
        cursor += step
    return slots


def is_slot_available(
    cfg: ShopConfig,
    target_date: date,
    service: Service,
    start_time: str,
    existing_bookings: list[Booking],
    now: datetime | None = None,
) -> bool:
    """檢查單一時段是否仍可預約。"""
    return start_time in get_available_slots(cfg, target_date, service, existing_bookings, now=now)
