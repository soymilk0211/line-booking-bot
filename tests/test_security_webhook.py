"""安全情境回歸測試：webhook 請求大小、畸形 payload、公開端點、重送。全部使用假資料與本機 mock。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from linebot_booking.flow import BookingFlow
from linebot_booking.main import MAX_BODY_BYTES, create_app
from linebot_booking.models import TAIPEI_TZ
from linebot_booking.repo import InMemoryRepo

NOW = datetime(2026, 12, 7, 9, 0, tzinfo=TAIPEI_TZ)
SECRET = "test-channel-secret"


def _sig(body: bytes, secret: str = SECRET) -> str:
    return base64.b64encode(hmac.new(secret.encode(), body, hashlib.sha256).digest()).decode()


@pytest.fixture
def client(sample_cfg, fake_line_client):
    repo = InMemoryRepo()
    flow = BookingFlow(sample_cfg, repo, fake_line_client, now_fn=lambda: NOW)
    app = create_app(cfg=sample_cfg, repo=repo, line_client=fake_line_client, flow=flow,
                     channel_secret=SECRET, task_secret="task-secret")
    return TestClient(app, raise_server_exceptions=False)


def _signed(client, raw: bytes):
    return client.post("/webhook/line", content=raw, headers={"X-Line-Signature": _sig(raw)})


def test_oversized_body_rejected_before_signature_check(client):
    big = b"A" * (MAX_BODY_BYTES + 1)
    r = client.post("/webhook/line", content=big, headers={"X-Line-Signature": "bad"})
    assert r.status_code == 413


def test_oversized_chunked_body_rejected(client):
    def gen():  # 沒有 Content-Length 的串流，一樣要被擋
        for _ in range(MAX_BODY_BYTES // 100_000 + 2):
            yield b"A" * 100_000

    r = client.post("/webhook/line", content=gen(), headers={"X-Line-Signature": "bad"})
    assert r.status_code == 413


def test_normal_sized_signed_body_still_accepted(client):
    r = _signed(client, json.dumps({"events": []}).encode())
    assert r.status_code == 200


@pytest.mark.parametrize("raw", [
    b'{"events": "abc"}', b'{"events": null}', b"[]", b"null", b"",
    b"[" * 100_000 + b"]" * 100_000,
])
def test_malformed_signed_payload_returns_400(client, raw):
    assert _signed(client, raw).status_code == 400


@pytest.mark.parametrize("events", [
    [1, 2], [{"source": "x"}], [{"source": {"userId": 5}, "type": "message", "message": {"type": "text", "text": "x"}}],
    [{"source": {"userId": "U1"}, "type": "message", "message": "oops"}],
    [{"source": {"userId": "U1"}, "type": "postback", "postback": []}],
])
def test_malformed_events_are_skipped_not_crash(client, events):
    r = _signed(client, json.dumps({"events": events}).encode())
    assert r.status_code == 200 and r.json()["handled"] == 0


def test_bad_signature_variants_rejected(client):
    raw = json.dumps({"events": []}).encode()
    good = _sig(raw)
    for sig in ["", good[:-4], good + "AA", _sig(raw, "wrong"), good.lower(), " " + good, "\xe9" * 10]:
        r = client.post("/webhook/line", content=raw, headers={"X-Line-Signature": sig.encode("latin-1")})
        assert r.status_code == 403, sig
    assert client.post("/webhook/line", content=raw + b" ", headers={"X-Line-Signature": good}).status_code == 403


def test_empty_secrets_fail_closed(sample_cfg, fake_line_client):
    app = create_app(cfg=sample_cfg, repo=InMemoryRepo(), line_client=fake_line_client, channel_secret="", task_secret="")
    c = TestClient(app, raise_server_exceptions=False)
    raw = b'{"events": []}'
    assert c.post("/webhook/line", content=raw, headers={"X-Line-Signature": _sig(raw, "")}).status_code == 403
    assert c.post("/tasks/remind", headers={"X-Task-Secret": ""}).status_code == 403


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_api_docs_not_exposed(client, path):
    assert client.get(path).status_code == 404


@pytest.mark.parametrize("val", ["0", "-1", "721", "nan", "inf", "abc"])
def test_remind_rejects_bad_hours(client, val):
    r = client.post(f"/tasks/remind?hours_before={val}", headers={"X-Task-Secret": "task-secret"})
    assert r.status_code == 422
