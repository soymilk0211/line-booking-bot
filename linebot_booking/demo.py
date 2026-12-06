"""假資料 demo：`python -m linebot_booking.demo`

全部資料皆為虛構；用記憶體儲存與假 LINE client，不連網、不呼叫任何真實服務。
時間固定為 2026-12-07 09:00（Asia/Taipei），輸出每次相同。
"""
from __future__ import annotations

import re
from datetime import datetime

from .config import load_config
from .flow import BookingFlow
from .line_client import LineMessagingClient
from .models import TAIPEI_TZ
from .reminder import run_reminders
from .repo import InMemoryRepo

NOW = datetime(2026, 12, 7, 9, 0, tzinfo=TAIPEI_TZ)


class _PrintClient(LineMessagingClient):
    """不送出任何請求，只把「會推播的內容」印出來。"""

    def __init__(self):
        super().__init__(access_token="demo", owner_user_id="U_DEMO_OWNER", disabled=True)

    def push(self, to_user_id, messages):
        print(f"  [推播給 {to_user_id}] {_render(messages[0])}")
        return True

    def notify_owner(self, subject, body):
        print(f"  [通知老闆] {subject}")
        return True


def _mask(s: str) -> str:
    """預約編號含隨機碼，輸出時遮蔽，讓 demo 輸出每次一致。"""
    return re.sub(r"BK(\d{8})-[0-9A-Fa-f]{6}", r"BK\1-XXXXXX", s)


def _render(msg: dict) -> str:
    text = msg.get("text") or msg.get("altText") or ""
    items = (msg.get("quickReply") or {}).get("items", [])
    if items:
        text += "  選項：" + " / ".join(i["action"]["label"] for i in items[:6]) + (" …" if len(items) > 6 else "")
    return _mask(text.replace("\n", " ⏎ "))


def main() -> None:
    cfg = load_config()
    repo = InMemoryRepo()
    flow = BookingFlow(cfg, repo, _PrintClient(), now_fn=lambda: NOW)

    def say(uid: str, text: str, name: str = "") -> None:
        print(f"[{uid}] > {_mask(text)}")
        for m in flow.try_handle(uid, text, user_name=name) or [{"text": "(與預約無關，交回其他客服流程)"}]:
            print(f"  Bot: {_render(m)}")

    def say_standalone(uid: str, text: str) -> None:
        print(f"[{uid}] > {_mask(text)}")
        for m in flow.handle_standalone(uid, text):
            print(f"  Bot: {_render(m)}")

    def quiet(uid: str, steps: list[str]) -> None:
        for t in steps:
            flow.try_handle(uid, t)

    pick = ["我要預約", "book:service:cut", "book:date:2026-12-07", "book:slot:14:00"]

    print("=== 情境 1：虛構客人 Alice 完成預約 ===")
    say("U_ALICE", "請問你們在哪？")
    for t in pick + ["book:confirm"]:
        say("U_ALICE", t, "Alice")
    bid = repo.list_by_user("U_ALICE")[0].booking_id

    print("\n=== 情境 2：兩人同時確認同一時段（capacity=1），後者被擋 ===")
    # 重置 Alice 預約以重現競爭：先取消，Alice、Bob 同時走到確認步驟
    flow.try_handle("U_ALICE", f"book:cancel:{bid}")
    quiet("U_ALICE", pick)
    quiet("U_BOB", pick)
    say("U_ALICE", "book:confirm", "Alice")
    say("U_BOB", "book:confirm", "Bob")
    bid = repo.list_by_user("U_ALICE")[-1].booking_id

    print("\n=== 情境 3：查詢、他人無權取消、本人取消 ===")
    say("U_ALICE", "我的預約")
    say("U_MALLORY", f"book:cancel:{bid}")
    say("U_ALICE", f"book:cancel:{bid}")

    print("\n=== 情境 4：預約前提醒排程（只提醒一次） ===")
    for t in ["我要預約", "book:service:spa", "book:date:2026-12-07", "book:slot:16:00", "book:confirm"]:
        flow.try_handle("U_BOB", t)
    print("  第一次：", run_reminders(repo, flow.line_client, cfg, now=NOW, hours_before=24)["sent"], "則")
    print("  第二次：", run_reminders(repo, flow.line_client, cfg, now=NOW, hours_before=24)["sent"], "則")

    print("\n=== 情境 5：English 客人（自動偵測語言、英文指令、12 小時制） ===")
    for t in ["My Bookings", "BOOK", "haircut & styling", "book:date:2026-12-07", "3pm", "Confirm"]:
        say_standalone("U_CARL", t)

    print("\n=== 情境 6：看不懂時的雙語提示，以及語言切換 ===")
    for t in ["asdfgh", "中文", "我的預約"]:
        say_standalone("U_CARL", t)


if __name__ == "__main__":
    main()
