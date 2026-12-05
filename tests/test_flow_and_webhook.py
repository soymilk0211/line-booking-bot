"""簽章驗證、對話狀態機流程、FastAPI webhook 與 /tasks/remind 整合測試。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import datetime

from fastapi.testclient import TestClient

from linebot_booking.flow import BookingFlow
from linebot_booking.line_client import verify_line_signature
from linebot_booking.main import create_app
from linebot_booking.models import TAIPEI_TZ
from linebot_booking.repo import InMemoryRepo


def _sign(secret: str, body: bytes) -> str:
    return base64.b64encode(hmac.new(secret.encode(), body, hashlib.sha256).digest()).decode()


def test_verify_line_signature():
    secret = "test-channel-secret"
    body = b'{"events":[]}'
    valid_sig = _sign(secret, body)

    assert verify_line_signature(secret, body, valid_sig) is True
    assert verify_line_signature(secret, body, "wrong-signature") is False
    assert verify_line_signature(secret, body, "") is False
    assert verify_line_signature("", body, valid_sig) is False
    # 非 ASCII 簽章不可造成 TypeError / 500
    assert verify_line_signature(secret, body, "中文簽章") is False


def test_full_booking_flow_query_and_cancel(sample_cfg, fake_line_client):
    repo = InMemoryRepo()
    fixed_now = datetime(2026, 12, 7, 9, 0, tzinfo=TAIPEI_TZ)
    flow = BookingFlow(sample_cfg, repo, fake_line_client, now_fn=lambda: fixed_now)

    # 非預約文字在 try_handle 回傳 None（方便 宿主機器人接手一般 AI 客服）
    assert flow.try_handle("U_ALICE", "請問你們店在哪裡？") is None

    # 1. 開始預約 -> 選服務
    m1 = flow.try_handle("U_ALICE", "我要預約")
    assert m1 and "選擇服務" in m1[0]["text"]
    assert flow.get_session("U_ALICE").step == "select_service"

    # 2. 選服務（postback）-> 選日期（應自動跳過 12-08 週二公休與 12-10 週四特定公休）
    m2 = flow.try_handle("U_ALICE", "book:service:cut")
    assert m2 and "請選擇預約日期" in m2[0]["text"]
    qr_dates = [item["action"]["data"] for item in m2[0]["quickReply"]["items"]]
    assert "book:date:2026-12-07" in qr_dates
    assert "book:date:2026-12-08" not in qr_dates
    assert "book:date:2026-12-10" not in qr_dates

    # 3. 若使用者手動輸入公休日，應拒絕並留在 select_date
    m_closed = flow.try_handle("U_ALICE", "2026-12-08")
    assert any("公休日" in m["text"] for m in m_closed)
    assert flow.get_session("U_ALICE").step == "select_date"

    # 4. 選日期 -> 選時段
    m3 = flow.try_handle("U_ALICE", "book:date:2026-12-07")
    assert m3 and "請選擇預約時段" in m3[0]["text"]
    assert flow.get_session("U_ALICE").step == "select_slot"

    # 5. 選時段 -> 確認（Flex 卡片）
    m4 = flow.try_handle("U_ALICE", "book:slot:14:00")
    assert m4 and m4[0]["type"] == "flex"
    assert "14:00-15:00" in m4[0]["altText"]
    assert flow.get_session("U_ALICE").step == "confirm"

    # 6. 確認 -> 完成 + 通知老闆
    m5 = flow.try_handle("U_ALICE", "book:confirm", user_name="Alice")
    assert m5 and m5[0]["type"] == "flex"
    assert "預約成功" in m5[0]["altText"]
    assert flow.get_session("U_ALICE") is None
    assert len(repo.list_by_user("U_ALICE")) == 1
    assert len(fake_line_client.owner_notifications) == 1
    assert "2026-12-07 14:00" in fake_line_client.owner_notifications[0][0]

    booking_id = repo.list_by_user("U_ALICE")[0].booking_id

    # 7. 查詢自己的預約
    m_my = flow.try_handle("U_ALICE", "我的預約")
    assert m_my and booking_id in m_my[0]["text"]

    # 8. 取消自己的預約
    m_cancel = flow.try_handle("U_ALICE", f"book:cancel:{booking_id}")
    assert m_cancel and "已為您取消預約" in m_cancel[0]["text"]
    assert repo.get(booking_id).status == "cancelled"


def test_flow_race_condition_redirects_loser_to_select_slot(sample_cfg, fake_line_client):
    repo = InMemoryRepo()
    fixed_now = datetime(2026, 12, 7, 9, 0, tzinfo=TAIPEI_TZ)
    flow = BookingFlow(sample_cfg, repo, fake_line_client, now_fn=lambda: fixed_now)

    # Alice 與 Bob 同時走到 confirm 步驟，鎖定同一時段 14:00
    for uid in ("U_ALICE", "U_BOB"):
        flow.try_handle(uid, "我要預約")
        flow.try_handle(uid, "book:service:cut")
        flow.try_handle(uid, "book:date:2026-12-07")
        flow.try_handle(uid, "book:slot:14:00")

    # Alice 先確認 -> 成功
    res_a = flow.try_handle("U_ALICE", "book:confirm")
    assert "預約成功" in res_a[0]["altText"]

    # Bob 後確認 -> 被告知已被搶走，回到 select_slot
    res_b = flow.try_handle("U_BOB", "book:confirm")
    assert "搶先預約" in res_b[0]["text"]
    assert "14:00" in res_b[0]["text"] and "None" not in res_b[0]["text"]
    assert flow.get_session("U_BOB").step == "select_slot"
    assert len(repo.list_by_date("2026-12-07")) == 1


def test_fastapi_webhook_and_remind_endpoints(sample_cfg, fake_line_client):
    repo = InMemoryRepo()
    fixed_now = datetime(2026, 12, 7, 9, 0, tzinfo=TAIPEI_TZ)
    flow = BookingFlow(sample_cfg, repo, fake_line_client, now_fn=lambda: fixed_now)
    app = create_app(
        cfg=sample_cfg,
        repo=repo,
        line_client=fake_line_client,
        flow=flow,
        channel_secret="my-secret",
        task_secret="my-task-secret",
    )
    client = TestClient(app)

    # /healthz
    r_health = client.get("/healthz")
    assert r_health.status_code == 200
    assert r_health.json()["timezone"] == "Asia/Taipei"

    # /webhook/line 錯誤簽章 -> 403
    payload = {
        "events": [
            {
                "type": "message",
                "replyToken": "tok-1",
                "source": {"type": "user", "userId": "U_TEST"},
                "message": {"type": "text", "text": "我要預約"},
            }
        ]
    }
    raw = json.dumps(payload).encode()
    assert client.post("/webhook/line", content=raw, headers={"X-Line-Signature": "bad"}).status_code == 403

    # /webhook/line 正確簽章 -> 200 並呼叫 reply
    r_ok = client.post("/webhook/line", content=raw, headers={"X-Line-Signature": _sign("my-secret", raw)})
    assert r_ok.status_code == 200
    assert r_ok.json()["handled"] == 1
    assert len(fake_line_client.replies) == 1
    assert fake_line_client.replies[0][0] == "tok-1"

    # /webhook/line postback 事件 -> 200
    pb_payload = {
        "events": [
            {
                "type": "postback",
                "replyToken": "tok-2",
                "source": {"type": "user", "userId": "U_TEST"},
                "postback": {"data": "book:service:cut"},
            }
        ]
    }
    pb_raw = json.dumps(pb_payload).encode()
    r_pb = client.post("/webhook/line", content=pb_raw, headers={"X-Line-Signature": _sign("my-secret", pb_raw)})
    assert r_pb.status_code == 200
    assert r_pb.json()["handled"] == 1

    # 建立一筆 5 小時後的預約以測試 /tasks/remind
    repo.create_if_available(
        cfg=sample_cfg,
        user_id="U_REMIND",
        user_name="小明",
        service=sample_cfg.get_service("cut"),
        date_str="2026-12-07",
        start_time="14:00",
        now=fixed_now,
    )

    # /tasks/remind 缺密鑰 -> 403
    assert client.post("/tasks/remind").status_code == 403
    # /tasks/remind 正確密鑰 -> 200 並寄出 1 則提醒
    r_rem = client.post("/tasks/remind", headers={"X-Task-Secret": "my-task-secret"})
    assert r_rem.status_code == 200
    data = r_rem.json()
    assert data["ok"] is True
    assert data["sent"] == 1
