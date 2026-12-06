"""預約前 N 小時提醒排程函式（可由 Cloud Scheduler 呼叫 /tasks/remind）。"""
from __future__ import annotations

import threading
from datetime import datetime
from typing import Callable

from . import messages
from .config import now_taipei
from .line_client import LineMessagingClient
from .models import ShopConfig
from .repo import BookingRepo

_run_lock = threading.Lock()  # 同一程序內不讓兩次提醒重疊執行（跨實例仍不保證，見 README）


def run_reminders(
    repo: BookingRepo,
    line_client: LineMessagingClient,
    cfg: ShopConfig,
    now: datetime | None = None,
    hours_before: float | None = None,
    now_fn: Callable[[], datetime] = now_taipei,
    lang_of: Callable[[str], str] | None = None,
) -> dict:
    """找出距離開始時間 <= hours_before 小時、已確認且尚未提醒的預約，逐一推播提醒並標記已提醒。"""
    if not _run_lock.acquire(blocking=False):
        return {"checked": 0, "sent": 0, "failed": 0, "booking_ids": [], "failed_ids": [], "skipped": "another_run_in_progress"}
    try:
        return _run(repo, line_client, cfg, now, hours_before, now_fn, lang_of)
    finally:
        _run_lock.release()


def _run(repo, line_client, cfg, now, hours_before, now_fn, lang_of) -> dict:
    current = (now or now_fn()).astimezone(cfg.tz)
    hours = float(hours_before if hours_before is not None else cfg.reminder_hours_before)
    targets = repo.list_upcoming_for_reminder(current, hours_before=hours)

    sent_ids: list[str] = []
    failed_ids: list[str] = []
    for booking in targets:
        lang = lang_of(booking.user_id) if lang_of else cfg.default_lang
        svc = cfg.get_service(booking.service_id)
        msg = messages.reminder_message(cfg.shop_label(lang), booking, lang, svc.label(lang) if svc else None)
        ok = line_client.push(booking.user_id, [msg])
        if ok:
            repo.mark_reminded(booking.booking_id, current)
            sent_ids.append(booking.booking_id)
        else:
            failed_ids.append(booking.booking_id)

    return {
        "checked": len(targets),
        "sent": len(sent_ids),
        "failed": len(failed_ids),
        "booking_ids": sent_ids,
        "failed_ids": failed_ids,
    }
