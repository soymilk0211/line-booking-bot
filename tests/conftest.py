"""共用測試 fixtures 與 mock 物件。"""
from __future__ import annotations

import pytest

from linebot_booking.line_client import LineMessagingClient
from linebot_booking.models import Service, ShopConfig
from linebot_booking.repo import BOOKING_COLUMNS


@pytest.fixture
def sample_cfg() -> ShopConfig:
    return ShopConfig(
        shop_name="測試美髮工作室",
        timezone="Asia/Taipei",
        slot_interval_minutes=30,
        booking_days_ahead=14,
        reminder_hours_before=24,
        capacity=1,
        business_hours={
            "mon": ("10:00", "18:00"),
            "tue": None,  # 固定週二公休
            "wed": ("10:00", "18:00"),
            "thu": ("10:00", "18:00"),
            "fri": ("10:00", "20:00"),
            "sat": ("10:00", "18:00"),
            "sun": ("11:00", "16:00"),
        },
        closed_dates=frozenset({"2026-12-10"}),  # 週四特定公休
        services=(
            Service(id="cut", name="洗剪造型", duration_minutes=60, price=800),
            Service(id="color", name="質感染髮", duration_minutes=120, price=2500),
            Service(id="spa", name="頭皮護理", duration_minutes=45, price=1200),
        ),
    )


class FakeLineClient(LineMessagingClient):
    """記錄所有 reply / push / notify_owner 呼叫，不發送真實網路請求。"""

    def __init__(self, *, push_should_fail: bool = False):
        super().__init__(access_token="fake-token", owner_user_id="U_OWNER", disabled=False)
        self.replies: list[tuple[str, list[dict]]] = []
        self.pushes: list[tuple[str, list[dict]]] = []
        self.owner_notifications: list[tuple[str, str]] = []
        self.push_should_fail = push_should_fail

    def reply(self, reply_token: str, messages: list[dict]) -> bool:
        self.replies.append((reply_token, messages))
        return True

    def push(self, to_user_id: str, messages: list[dict]) -> bool:
        if self.push_should_fail:
            return False
        self.pushes.append((to_user_id, messages))
        return True

    def notify_owner(self, subject: str, body: str) -> bool:
        self.owner_notifications.append((subject, body))
        return super().notify_owner(subject, body)


class FakeWorksheet:
    """模擬 gspread Worksheet 的最小實作，用於測試 GoogleSheetsRepo。"""

    def __init__(self, rows: list[list[str]] | None = None):
        self.rows: list[list[str]] = [list(BOOKING_COLUMNS)]
        if rows:
            self.rows.extend([list(r) for r in rows])

    def row_values(self, idx: int) -> list[str]:
        if 1 <= idx <= len(self.rows):
            return list(self.rows[idx - 1])
        return []

    def get_all_values(self) -> list[list[str]]:
        return [list(r) for r in self.rows]

    def append_row(self, values: list[str], value_input_option: str = "RAW") -> None:
        self.rows.append([str(v) for v in values])

    def update_cell(self, row: int, col: int, value: str) -> None:
        self.rows[row - 1][col - 1] = str(value)


@pytest.fixture
def fake_line_client() -> FakeLineClient:
    return FakeLineClient()
