"""品質補強：設定驗證、提醒不重疊、超長取消編號、非 ASCII 簽章。"""
from __future__ import annotations


import pytest
import yaml

from linebot_booking import reminder
from linebot_booking.config import load_config
from linebot_booking.flow import CANCEL_CMD_RE
from linebot_booking.line_client import verify_line_signature
from linebot_booking.repo import InMemoryRepo
from tests.conftest import FakeLineClient

BASE = {
    "business_hours": {"mon": ["10:00", "18:00"]},
    "services": [{"id": "cut", "name": "剪髮", "duration_minutes": 60}],
}


def _load(tmp_path, **override):
    p = tmp_path / "c.yaml"
    p.write_text(yaml.safe_dump({**BASE, **override}, allow_unicode=True), encoding="utf-8")
    return load_config(p)


def test_valid_config_loads(tmp_path):
    assert _load(tmp_path).capacity == 1


@pytest.mark.parametrize(
    "override,hint",
    [
        ({"slot_interval_minutes": 0}, "slot_interval_minutes"),
        ({"capacity": -1}, "capacity"),
        ({"booking_days_ahead": 0}, "booking_days_ahead"),
        ({"business_hours": {"mon": ["10:00", "25:00"]}}, "HH:MM"),
        ({"business_hours": {"mon": ["早上", "18:00"]}}, "HH:MM"),
        ({"services": [{"id": "a", "name": "x", "duration_minutes": 0}]}, "duration_minutes"),
        ({"services": BASE["services"] * 2}, "重複"),
    ],
)
def test_bad_config_gives_actionable_message(tmp_path, override, hint):
    with pytest.raises(ValueError, match=hint):
        _load(tmp_path, **override)


def test_overlapping_reminder_run_is_skipped(sample_cfg):
    assert reminder._run_lock.acquire(blocking=False)
    try:
        out = reminder.run_reminders(InMemoryRepo(), FakeLineClient(), sample_cfg)
    finally:
        reminder._run_lock.release()
    assert out["skipped"] and out["sent"] == 0


def test_reminder_lock_released_after_run(sample_cfg):
    reminder.run_reminders(InMemoryRepo(), FakeLineClient(), sample_cfg)
    assert "skipped" not in reminder.run_reminders(InMemoryRepo(), FakeLineClient(), sample_cfg)


def test_overlong_cancel_id_not_matched():
    assert CANCEL_CMD_RE.match("取消 BK20261207-ABC123")
    assert not CANCEL_CMD_RE.match("取消 BK" + "A" * 500)


@pytest.mark.parametrize("sig", ["簽章", " ", "x" * 5000, ""])
def test_odd_signatures_rejected_without_error(sig):
    assert verify_line_signature("secret", b"{}", sig) is False
