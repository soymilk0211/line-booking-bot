"""LINE Messaging API 客戶端與簽章驗證。

沿用（作者先前專案 shop-agent 的寫法，複製並微調）：簽章驗證、reply / push 呼叫模式、notify_owner；
parse_line_events() 為擴充版，新增支援 postback 事件。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
from typing import Iterator

import httpx

from .config import env

log = logging.getLogger("linebot_booking.line_client")

LINE_REPLY_URL = "https://api.line.me/v2/bot/message/reply"
LINE_PUSH_URL = "https://api.line.me/v2/bot/message/push"


def verify_line_signature(secret: str, body: bytes, signature: str) -> bool:
    if not secret or not signature:
        return False
    digest = base64.b64encode(hmac.new(secret.encode(), body, hashlib.sha256).digest()).decode()
    return hmac.compare_digest(digest.encode(), signature.encode())  # bytes: str with non-ASCII would raise TypeError -> 500


def parse_line_events(payload: dict, with_event_id: bool = False) -> Iterator[tuple]:
    """解析 LINE webhook events，回傳 (user_id, event_type, text_or_data, reply_token)。

    支援：
    - type == "message" 且 message.type == "text"
    - type == "postback"（Quick Reply / Flex 按鈕回傳的 postback.data）
    with_event_id=True 時在最前面多回傳 webhookEventId（可能為空字串），供去重。
    """
    for ev in payload.get("events", []):
        if not isinstance(ev, dict):
            continue
        source = ev.get("source")
        user_id = source.get("userId") if isinstance(source, dict) else None
        if not isinstance(user_id, str):
            user_id = None
        if not user_id:
            continue
        reply_token = ev.get("replyToken")
        ev_type = ev.get("type")
        eid = str(ev.get("webhookEventId") or "")
        pre = (eid,) if with_event_id else ()
        if ev_type == "message":
            m = ev.get("message")
            m = m if isinstance(m, dict) else {}
            if m.get("type") == "text" and m.get("text") is not None:
                yield (*pre, user_id, "text", str(m["text"]), reply_token)
        elif ev_type == "postback":
            pb = ev.get("postback")
            pb = pb if isinstance(pb, dict) else {}
            if pb.get("data"):
                yield (*pre, user_id, "postback", str(pb["data"]), reply_token)


class LineMessagingClient:
    """LINE Messaging API 傳送端（支援 reply / push / 通知老闆，不依賴 LINE SDK）。"""

    def __init__(
        self,
        access_token: str | None = None,
        owner_user_id: str | None = None,
        disabled: bool | None = None,
        http_client: httpx.Client | None = None,
    ):
        self.access_token = access_token if access_token is not None else env("LINE_CHANNEL_ACCESS_TOKEN")
        # 同時相容 OWNER_USER_ID（本模組）與 OWNER_LINE_USER_ID
        self.owner_user_id = (
            owner_user_id
            if owner_user_id is not None
            else (env("OWNER_USER_ID") or env("OWNER_LINE_USER_ID"))
        )
        self.disabled = disabled if disabled is not None else (env("LINE_REPLY_DISABLED") == "1")
        self._http = http_client

    def _post(self, url: str, payload: dict) -> bool:
        if self.disabled:
            log.info("LINE_REPLY_DISABLED=1, skip POST %s", url)
            return True
        if not self.access_token:
            log.warning("LINE_CHANNEL_ACCESS_TOKEN 未設定，略過傳送")
            return False
        headers = {"Authorization": f"Bearer {self.access_token}"}
        try:
            if self._http is not None:
                r = self._http.post(url, json=payload, headers=headers, timeout=15)
            else:
                r = httpx.post(url, json=payload, headers=headers, timeout=15)
            r.raise_for_status()
            return True
        except httpx.HTTPError as e:
            log.error("LINE API 呼叫失敗: %s", type(e).__name__)
            return False

    def reply(self, reply_token: str, messages: list[dict]) -> bool:
        if not reply_token or not messages:
            return False
        return self._post(LINE_REPLY_URL, {"replyToken": reply_token, "messages": messages[:5]})

    def push(self, to_user_id: str, messages: list[dict]) -> bool:
        if not to_user_id or not messages:
            return False
        return self._post(LINE_PUSH_URL, {"to": to_user_id, "messages": messages[:5]})

    def notify_owner(self, subject: str, body: str) -> bool:
        if not self.owner_user_id:
            log.info("OWNER_USER_ID 未設定，略過通知老闆")
            return False
        text = f"{subject}\n\n{body}"[:5000]
        return self.push(self.owner_user_id, [{"type": "text", "text": text}])
