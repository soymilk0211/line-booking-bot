"""預約前 N 小時提醒挑選與排程執行測試。"""
from __future__ import annotations

from datetime import datetime

from linebot_booking.models import TAIPEI_TZ, Booking
from linebot_booking.reminder import run_reminders
from linebot_booking.repo import InMemoryRepo
from tests.conftest import FakeLineClient


def _mk(bid: str, uid: str, date_str: str, start: str, end: str, status="confirmed", reminded_at="") -> Booking:
    return Booking(
        booking_id=bid,
        user_id=uid,
        user_name=uid,
        service_id="cut",
        service_name="洗剪造型",
        date_str=date_str,
        start_time=start,
        end_time=end,
        duration_minutes=60,
        status=status,
        reminded_at=reminded_at,
    )


def test_reminder_selects_only_eligible_bookings(sample_cfg, fake_line_client):
    # 現在時間：2026-12-07 10:00 (Asia/Taipei)，提醒門檻 24 小時 -> 區間 (12/07 10:00, 12/08 10:00]
    now = datetime(2026, 12, 7, 10, 0, tzinfo=TAIPEI_TZ)
    repo = InMemoryRepo(
        [
            _mk("BK-PAST", "U1", "2026-12-07", "09:00", "10:00"),  # 已過期 -> 排除
            _mk("BK-NOW", "U2", "2026-12-07", "10:00", "11:00"),  # 正好等於 now -> 排除
            _mk("BK-OK-1", "U3", "2026-12-07", "15:00", "16:00"),  # 5 小時後 -> 應提醒
            _mk("BK-OK-2", "U4", "2026-12-08", "10:00", "11:00"),  # 正好 24 小時後 -> 應提醒
            _mk("BK-FAR", "U5", "2026-12-08", "10:30", "11:30"),  # 24.5 小時後 -> 排除
            _mk("BK-CANCEL", "U6", "2026-12-07", "16:00", "17:00", status="cancelled"),  # 已取消 -> 排除
            _mk("BK-DONE", "U7", "2026-12-07", "17:00", "18:00", reminded_at="2026-12-07T08:00:00+08:00"),  # 已提醒 -> 排除
        ]
    )

    res = run_reminders(repo, fake_line_client, sample_cfg, now=now, hours_before=24)
    assert res["checked"] == 2
    assert res["sent"] == 2
    assert res["failed"] == 0
    assert res["booking_ids"] == ["BK-OK-1", "BK-OK-2"]
    assert [uid for uid, _ in fake_line_client.pushes] == ["U3", "U4"]

    # 再次執行不應重複發送
    res2 = run_reminders(repo, fake_line_client, sample_cfg, now=now, hours_before=24)
    assert res2["checked"] == 0
    assert res2["sent"] == 0


def test_reminder_does_not_mark_reminded_when_push_fails(sample_cfg):
    now = datetime(2026, 12, 7, 10, 0, tzinfo=TAIPEI_TZ)
    repo = InMemoryRepo([_mk("BK-FAIL", "U3", "2026-12-07", "15:00", "16:00")])
    failing_client = FakeLineClient(push_should_fail=True)

    res = run_reminders(repo, failing_client, sample_cfg, now=now, hours_before=24)
    assert res["checked"] == 1
    assert res["sent"] == 0
    assert res["failed"] == 1
    assert res["failed_ids"] == ["BK-FAIL"]
    assert repo.get("BK-FAIL").reminded_at == ""
