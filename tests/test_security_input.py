"""安全情境回歸測試：超長輸入、儲存層引號往返、回覆失敗補發、簽章與去重。全部使用假資料與本機 mock。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from linebot_booking.commands import match, normalize
from linebot_booking.flow import BookingFlow
from linebot_booking.main import create_app
from linebot_booking.models import TAIPEI_TZ
from linebot_booking.repo import InMemoryRepo, _cell, _unquote_cell

NOW = datetime(2026, 12, 7, 9, 0, tzinfo=TAIPEI_TZ)
SECRET = "test-channel-secret"


def _sig(body: bytes) -> str:
    return base64.b64encode(hmac.new(SECRET.encode(), body, hashlib.sha256).digest()).decode()


def _make(sample_cfg, line):
    repo = InMemoryRepo()
    flow = BookingFlow(sample_cfg, repo, line, now_fn=lambda: NOW)
    app = create_app(cfg=sample_cfg, repo=repo, line_client=line, flow=flow,
                     channel_secret=SECRET, task_secret="task-secret")
    return TestClient(app, raise_server_exceptions=False), repo


def _post(client, events):
    raw = json.dumps({"events": events}).encode()
    return client.post("/webhook/line", content=raw, headers={"X-Line-Signature": _sig(raw)})


def _msg(uid, text, eid, token="tok"):
    return {"type": "message", "webhookEventId": eid, "replyToken": token,
            "source": {"type": "user", "userId": uid}, "message": {"type": "text", "text": text}}


def _pb(uid, data, eid, token="tok"):
    return {"type": "postback", "webhookEventId": eid, "replyToken": token,
            "source": {"type": "user", "userId": uid}, "postback": {"data": data}}


# --- 超長文字不可造成運算放大 ---

@pytest.mark.parametrize("filler", [" ", ".", ",", "　", "!? "])
def test_long_whitespace_or_punctuation_input_is_fast(filler):
    text = "a" + filler * 4990 + "b"
    t0 = time.perf_counter()
    for _ in range(20):
        normalize(text)
        match(text)
    assert time.perf_counter() - t0 < 0.5


def test_overlong_text_is_never_a_command():
    assert match("預約" + " " * 5000 + "x") is None
    assert match("book" + "." * 300) is None


def test_normal_commands_still_match_with_trailing_noise():
    assert match("  Book!!  ") == ("start", "en")
    assert match("預約。 ") == ("start", "zh_TW")


# --- 儲存層：寫入再讀回必須一致，userId 不可被混淆 ---

@pytest.mark.parametrize("value", [
    "'=Uabc", "=Uabc", "'", "''x", "'abc", "+1", "-1", "@x",
    "\t=cmd", "\r=cmd", "\n=cmd", "normal", "",
])
def test_cell_roundtrip_is_lossless(value):
    assert _unquote_cell(_cell(value)) == value


@pytest.mark.parametrize("value", ["=1+1", "+1", "-1", "@SUM(A1)", "\t=1", "\r=1", "\n=1"])
def test_cell_neutralises_formula_prefixes(value):
    assert _cell(value).startswith("'")


def test_legacy_quoted_cells_still_readable():
    assert _unquote_cell("'=Uabc") == "=Uabc"  # 舊版寫入格式


# --- reply 失敗時補發，不讓客人收不到確認 ---

def test_reply_failure_falls_back_to_push(sample_cfg, fake_line_client):
    client, repo = _make(sample_cfg, fake_line_client)
    for i, m in enumerate(["預約", "book:service:cut", "book:date:2026-12-09", "book:slot:10:00"]):
        _post(client, [_pb("Ulost", m, f"E{i}")])
    fake_line_client.reply = lambda tok, msgs: False
    before = len(fake_line_client.pushes)
    r = _post(client, [_pb("Ulost", "book:confirm", "CONF1")]).json()
    assert len(repo.list_all()) == 1
    assert len(fake_line_client.pushes) == before + 1
    assert fake_line_client.pushes[-1][0] == "Ulost"
    assert r["handled"] == 1


def test_reply_and_push_both_fail_not_counted_as_handled(sample_cfg, fake_line_client):
    client, _ = _make(sample_cfg, fake_line_client)
    fake_line_client.reply = lambda tok, msgs: False
    fake_line_client.push_should_fail = True
    assert _post(client, [_msg("U1", "預約", "E1")]).json()["handled"] == 0


# --- 簽章與去重（已防禦項目） ---

@pytest.mark.parametrize("sig", ["", "abc", "A" * 44, "  "])
def test_bad_signatures_rejected(sample_cfg, fake_line_client, sig):
    client, _ = _make(sample_cfg, fake_line_client)
    r = client.post("/webhook/line", content=b'{"events": []}', headers={"X-Line-Signature": sig})
    assert r.status_code == 403


def test_tampered_body_rejected(sample_cfg, fake_line_client):
    client, _ = _make(sample_cfg, fake_line_client)
    good = b'{"events": []}'
    r = client.post("/webhook/line", content=good + b" ", headers={"X-Line-Signature": _sig(good)})
    assert r.status_code == 403


def test_duplicate_event_id_processed_once(sample_cfg, fake_line_client):
    client, _ = _make(sample_cfg, fake_line_client)
    ev = _msg("U1", "預約", "SAME")
    assert _post(client, [ev]).json()["handled"] == 1
    assert _post(client, [ev]).json()["handled"] == 0


def test_cancel_by_id_gives_same_reply_for_foreign_and_missing(sample_cfg, fake_line_client):
    client, repo = _make(sample_cfg, fake_line_client)
    flow = client.app.state.flow
    for m in ["預約", "book:service:cut", "book:date:2026-12-09", "book:slot:10:00", "book:confirm"]:
        flow.handle_standalone("Uowner", m)
    bid = repo.list_all()[0].booking_id
    a = json.dumps(flow.handle_standalone("Uatk", f"取消 {bid}"), ensure_ascii=False)
    b = json.dumps(flow.handle_standalone("Uatk", "取消 BK20261209-ZZZZZZ"), ensure_ascii=False)
    assert a.replace(bid, "X") == b.replace("BK20261209-ZZZZZZ", "X")
    assert repo.get(bid).status == "confirmed"
