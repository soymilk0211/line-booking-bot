"""審查後補強：排程密鑰 fail-closed、webhook 重送去重、非法 payload、嵌入宿主 app、CSV 原子寫入。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import datetime

from fastapi import FastAPI
from fastapi.testclient import TestClient

from linebot_booking.flow import BookingFlow
from linebot_booking.main import create_app
from linebot_booking.models import TAIPEI_TZ
from linebot_booking.repo import CsvBookingRepo, InMemoryRepo

NOW = datetime(2026, 12, 7, 9, 0, tzinfo=TAIPEI_TZ)


def _sig(secret: str, body: bytes) -> str:
    return base64.b64encode(hmac.new(secret.encode(), body, hashlib.sha256).digest()).decode()


def _app(cfg, line, **kw):
    repo = InMemoryRepo()
    flow = BookingFlow(cfg, repo, line, now_fn=lambda: NOW)
    return create_app(cfg=cfg, repo=repo, line_client=line, flow=flow, channel_secret="sec", **kw), repo


def _post(client, payload):
    raw = json.dumps(payload).encode()
    return client.post("/webhook/line", content=raw, headers={"X-Line-Signature": _sig("sec", raw)})


def _ev(eid, data, token):
    return {"type": "postback", "webhookEventId": eid, "replyToken": token,
            "source": {"userId": "U1"}, "postback": {"data": data}}


def test_remind_rejects_when_task_secret_unset(sample_cfg, fake_line_client):
    app, _ = _app(sample_cfg, fake_line_client, task_secret="")
    c = TestClient(app)
    assert c.post("/tasks/remind").status_code == 403
    assert c.post("/tasks/remind", headers={"X-Task-Secret": ""}).status_code == 403


def test_remind_rejects_wrong_secret_and_bad_hours(sample_cfg, fake_line_client):
    app, _ = _app(sample_cfg, fake_line_client, task_secret="ts")
    c = TestClient(app)
    assert c.post("/tasks/remind", headers={"X-Task-Secret": "nope"}).status_code == 403
    assert c.post("/tasks/remind?hours_before=-1", headers={"X-Task-Secret": "ts"}).status_code == 422
    assert c.post("/tasks/remind?hours_before=99999", headers={"X-Task-Secret": "ts"}).status_code == 422


def test_webhook_redelivery_is_processed_once(sample_cfg, fake_line_client):
    app, repo = _app(sample_cfg, fake_line_client, task_secret="ts")
    c = TestClient(app)
    for e in [_ev("e1", "book:start", "t1")]:
        assert _post(c, {"events": [e]}).json()["handled"] == 1
    assert _post(c, {"events": [_ev("e1", "book:start", "t1")]}).json()["handled"] == 0
    assert len(fake_line_client.replies) == 1


def test_confirm_redelivery_creates_single_booking_and_one_owner_push(sample_cfg, fake_line_client):
    app, repo = _app(sample_cfg, fake_line_client, task_secret="ts")
    c = TestClient(app)
    seq = [("a", "book:start"), ("b", "book:service:cut"), ("c", "book:date:2026-12-07"),
           ("d", "book:slot:14:00"), ("e", "book:confirm")]
    for eid, data in seq:
        _post(c, {"events": [_ev(eid, data, "t" + eid)]})
    _post(c, {"events": [_ev("e", "book:confirm", "te2")]})  # 重送
    _post(c, {"events": [_ev("e9", "book:confirm", "te3")]})  # 新事件但 session 已清除
    assert len(repo.list_all()) == 1
    assert len(fake_line_client.owner_notifications) == 1
    assert fake_line_client.owner_notifications[0][1].count("2026-12-07 14:00") == 1


def test_invalid_payloads(sample_cfg, fake_line_client):
    app, _ = _app(sample_cfg, fake_line_client, task_secret="ts")
    c = TestClient(app)
    for body in (b"not json", b"[1,2]"):
        r = c.post("/webhook/line", content=body, headers={"X-Line-Signature": _sig("sec", body)})
        assert r.status_code == 400
    # 缺 userId / 非文字訊息會被忽略而不是 500
    r = _post(c, {"events": [{"type": "message", "message": {"type": "image"}, "source": {}}]})
    assert r.status_code == 200 and r.json()["handled"] == 0


def test_flow_rejects_injection_like_inputs(sample_cfg, fake_line_client):
    flow = BookingFlow(sample_cfg, InMemoryRepo(), fake_line_client, now_fn=lambda: NOW)
    flow.try_handle("U1", "book:start")
    flow.try_handle("U1", "book:service:cut")
    for bad in ("2026-12-07'; DROP", "9999-99-99", "2020-01-01", "book:date:../../etc"):
        out = flow.try_handle("U1", bad)
        assert flow.get_session("U1").step == "select_date", bad
        assert out
    assert flow.try_handle("U1", "book:cancel:BK../x") is not None  # 不符格式不當作取消指令也不崩


def test_mount_into_host_app_with_try_handle(sample_cfg, fake_line_client):
    """README 的掛載寫法：宿主 webhook 先問 try_handle，None 才交回原本 AI 客服。"""
    repo = InMemoryRepo()
    flow = BookingFlow(sample_cfg, repo, fake_line_client, now_fn=lambda: NOW)
    host = FastAPI()
    fallback = []

    @host.post("/hook")
    async def hook(payload: dict):
        from linebot_booking.line_client import parse_line_events
        for uid, _t, text, token in parse_line_events(payload):
            msgs = flow.try_handle(uid, text)
            if msgs is None:
                fallback.append(text)
            else:
                fake_line_client.reply(token, msgs)
        return {"ok": True}

    c = TestClient(host)
    ev = lambda t: {"events": [{"type": "message", "replyToken": "r", "source": {"userId": "U1"},
                                "message": {"type": "text", "text": t}}]}
    c.post("/hook", json=ev("你們有賣洗髮精嗎"))
    c.post("/hook", json=ev("我要預約"))
    assert fallback == ["你們有賣洗髮精嗎"]
    assert len(fake_line_client.replies) == 1


def test_csv_write_leaves_no_tmp_file(tmp_path, sample_cfg):
    repo = CsvBookingRepo(tmp_path / "b.csv")
    repo.create_if_available(cfg=sample_cfg, user_id="U1", user_name="=cmd", service=sample_cfg.get_service("cut"),
                             date_str="2026-12-07", start_time="14:00", now=NOW)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["b.csv", "b.csv.lock"]  # 只剩資料檔與鎖檔，沒有殘留暫存檔
    assert repo.list_all()[0].user_name == "=cmd"
