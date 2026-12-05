"""儲存層測試：搶位併發、取消權限與釋放、CSV 持久化、GoogleSheetsRepo (mock)。"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pytest

from linebot_booking.models import TAIPEI_TZ
from linebot_booking.repo import (
    BOOKING_COLUMNS,
    BookingNotFoundError,
    CsvBookingRepo,
    GoogleSheetsRepo,
    InMemoryRepo,
    SlotUnavailableError,
)
from tests.conftest import FakeWorksheet


def test_concurrent_race_for_same_slot_only_one_succeeds(sample_cfg):
    repo = InMemoryRepo()
    svc = sample_cfg.get_service("cut")
    now = datetime(2026, 12, 7, 9, 0, tzinfo=TAIPEI_TZ)

    def attempt(uid: str):
        return repo.create_if_available(
            cfg=sample_cfg,
            user_id=uid,
            user_name=f"客人-{uid}",
            service=svc,
            date_str="2026-12-07",
            start_time="14:00",
            now=now,
        )

    successes = []
    conflicts = 0
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(attempt, f"U{i}") for i in range(8)]
        for f in futures:
            try:
                successes.append(f.result())
            except SlotUnavailableError:
                conflicts += 1

    assert len(successes) == 1
    assert conflicts == 7
    assert len(repo.list_by_date("2026-12-07")) == 1


def test_cancel_permissions_and_slot_release(sample_cfg):
    repo = InMemoryRepo()
    svc = sample_cfg.get_service("cut")
    now = datetime(2026, 12, 7, 9, 0, tzinfo=TAIPEI_TZ)

    b = repo.create_if_available(
        cfg=sample_cfg,
        user_id="U_ALICE",
        user_name="Alice",
        service=svc,
        date_str="2026-12-07",
        start_time="14:00",
        now=now,
    )

    # 非本人不能取消
    with pytest.raises(BookingNotFoundError):
        repo.cancel(b.booking_id, "U_BOB", now)

    # 本人取消成功
    cancelled = repo.cancel(b.booking_id, "U_ALICE", now)
    assert cancelled.status == "cancelled"
    assert cancelled.cancelled_at != ""

    # 重複取消維持 cancelled
    again = repo.cancel(b.booking_id, "U_ALICE", now)
    assert again.status == "cancelled"

    # 取消後時段釋放，Bob 可以預約同一時段
    b2 = repo.create_if_available(
        cfg=sample_cfg,
        user_id="U_BOB",
        user_name="Bob",
        service=svc,
        date_str="2026-12-07",
        start_time="14:00",
        now=now,
    )
    assert b2.user_id == "U_BOB"
    assert b2.status == "confirmed"


def test_csv_repo_persistence_and_formula_escape(tmp_path, sample_cfg):
    csv_path = tmp_path / "bookings.csv"
    repo = CsvBookingRepo(csv_path)
    svc = sample_cfg.get_service("cut")
    now = datetime(2026, 12, 7, 9, 0, tzinfo=TAIPEI_TZ)

    created = repo.create_if_available(
        cfg=sample_cfg,
        user_id="U1",
        user_name="=HYPERLINK(\"http://evil\")",
        service=svc,
        date_str="2026-12-07",
        start_time="11:00",
        now=now,
    )

    # CSV 原始內容應已跳脫前導 '='
    raw_text = csv_path.read_text(encoding="utf-8-sig")
    assert "'=HYPERLINK" in raw_text

    # 重新建立實例讀取應可還原
    repo2 = CsvBookingRepo(csv_path)
    items = repo2.list_all()
    assert len(items) == 1
    assert items[0].booking_id == created.booking_id
    assert items[0].user_name == '=HYPERLINK("http://evil")'

    # 再次搶同一時段應失敗
    with pytest.raises(SlotUnavailableError):
        repo2.create_if_available(
            cfg=sample_cfg,
            user_id="U2",
            user_name="Bob",
            service=svc,
            date_str="2026-12-07",
            start_time="11:00",
            now=now,
        )


def test_google_sheets_repo_crud_and_post_write_conflict(sample_cfg):
    ws = FakeWorksheet()
    repo = GoogleSheetsRepo(worksheet=ws)
    svc = sample_cfg.get_service("cut")
    now = datetime(2026, 12, 7, 9, 0, tzinfo=TAIPEI_TZ)

    b = repo.create_if_available(
        cfg=sample_cfg,
        user_id="U1",
        user_name="+886912345678",
        service=svc,
        date_str="2026-12-07",
        start_time="15:00",
        now=now,
    )
    assert ws.rows[1][BOOKING_COLUMNS.index("user_name")] == "'+886912345678"
    assert len(repo.list_by_user("U1")) == 1

    repo.mark_reminded(b.booking_id, now)
    assert repo.get(b.booking_id).reminded_at != ""

    repo.cancel(b.booking_id, "U1", now)
    assert repo.get(b.booking_id).status == "cancelled"

    # 模擬跨實例同時寫入衝突：在 append_row 當下有另一實例已先寫入同日同時段
    class RacingWorksheet(FakeWorksheet):
        def append_row(self, values: list[str], value_input_option: str = "RAW") -> None:
            # 另一實例早一步寫入同一時段
            other = list(values)
            other[BOOKING_COLUMNS.index("booking_id")] = "BK20261207-WINNER"
            other[BOOKING_COLUMNS.index("user_id")] = "U_WINNER"
            self.rows.append(other)
            super().append_row(values, value_input_option=value_input_option)

    racing_ws = RacingWorksheet()
    racing_repo = GoogleSheetsRepo(worksheet=racing_ws)
    with pytest.raises(SlotUnavailableError):
        racing_repo.create_if_available(
            cfg=sample_cfg,
            user_id="U_LOSER",
            user_name="Loser",
            service=svc,
            date_str="2026-12-07",
            start_time="15:00",
            now=now,
        )
    # 較晚寫入的那一列應被自動標記為 cancelled，贏家保持 confirmed
    all_rows = racing_repo.list_all()
    by_user = {r.user_id: r.status for r in all_rows}
    assert by_user["U_WINNER"] == "confirmed"
    assert by_user["U_LOSER"] == "cancelled"
