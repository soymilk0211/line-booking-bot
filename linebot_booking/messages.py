"""LINE Quick Reply 與 Flex Message JSON 組裝器（不依賴 LINE SDK）。"""
from __future__ import annotations

from datetime import date

from .models import Booking, Service

WEEKDAY_ZH = ("一", "二", "三", "四", "五", "六", "日")


def format_date_zh(d: date) -> str:
    return f"{d.strftime('%m/%d')} ({WEEKDAY_ZH[d.weekday()]})"


def _quick_reply_postback(label: str, data: str, display_text: str | None = None) -> dict:
    action: dict = {
        "type": "postback",
        "label": label[:20],
        "data": data[:300],
    }
    if display_text:
        action["displayText"] = display_text[:300]
    return {"type": "action", "action": action}


def text_message(text: str, quick_reply_items: list[dict] | None = None) -> dict:
    msg: dict = {"type": "text", "text": text[:5000]}
    if quick_reply_items:
        msg["quickReply"] = {"items": quick_reply_items[:13]}
    return msg


def menu_message(shop_name: str) -> dict:
    return text_message(
        f"歡迎來到 {shop_name}！請選擇您需要的服務：",
        [
            _quick_reply_postback("我要預約", "book:start", "我要預約"),
            _quick_reply_postback("我的預約", "book:my", "我的預約"),
        ],
    )


def service_selection_message(shop_name: str, services: tuple[Service, ...]) -> dict:
    lines = [f"【{shop_name}｜選擇服務】", "請點選下方要預約的項目："]
    items: list[dict] = []
    for svc in services[:12]:
        price_str = f" NT${svc.price}" if svc.price else ""
        lines.append(f"• {svc.name}（{svc.duration_minutes} 分鐘{price_str}）")
        items.append(
            _quick_reply_postback(
                label=f"{svc.name}",
                data=f"book:service:{svc.id}",
                display_text=svc.name,
            )
        )
    items.append(_quick_reply_postback("取消", "book:abort", "取消"))
    return text_message("\n".join(lines), items)


def date_selection_message(service: Service, dates: list[date]) -> dict:
    if not dates:
        return text_message(f"目前未來開放區間內沒有可預約的營業日，請稍後再試或聯絡店家。")
    items = [
        _quick_reply_postback(
            label=format_date_zh(d),
            data=f"book:date:{d.isoformat()}",
            display_text=d.isoformat(),
        )
        for d in dates[:12]
    ]
    items.append(_quick_reply_postback("取消", "book:abort", "取消"))
    return text_message(
        f"已選服務：{service.name}（{service.duration_minutes} 分鐘）\n請選擇預約日期：",
        items,
    )


def slot_selection_message(service: Service, target_date: date, slots: list[str]) -> dict:
    date_label = f"{target_date.isoformat()} ({WEEKDAY_ZH[target_date.weekday()]})"
    if not slots:
        return text_message(
            f"{date_label} 已無可預約時段，請選擇其他日期：",
            [
                _quick_reply_postback("重選日期", "book:back:date", "重選日期"),
                _quick_reply_postback("取消", "book:abort", "取消"),
            ],
        )
    items = [
        _quick_reply_postback(
            label=s,
            data=f"book:slot:{s}",
            display_text=s,
        )
        for s in slots[:11]
    ]
    items.append(_quick_reply_postback("重選日期", "book:back:date", "重選日期"))
    items.append(_quick_reply_postback("取消", "book:abort", "取消"))
    extra = f"\n（共 {len(slots)} 個時段，按鈕顯示前 11 個，也可直接輸入 HH:MM）" if len(slots) > 11 else ""
    return text_message(
        f"服務：{service.name}\n日期：{date_label}\n請選擇預約時段：{extra}",
        items,
    )


def confirm_booking_message(
    shop_name: str,
    service: Service,
    target_date: date,
    start_time: str,
    end_time: str,
) -> dict:
    date_label = f"{target_date.isoformat()} ({WEEKDAY_ZH[target_date.weekday()]})"
    price_str = f"NT${service.price}" if service.price else "現場報價"
    return {
        "type": "flex",
        "altText": f"請確認預約：{service.name} {date_label} {start_time}-{end_time}",
        "contents": {
            "type": "bubble",
            "header": {
                "type": "box",
                "layout": "vertical",
                "contents": [
                    {"type": "text", "text": f"{shop_name}｜確認預約", "weight": "bold", "size": "md"}
                ],
            },
            "body": {
                "type": "box",
                "layout": "vertical",
                "spacing": "sm",
                "contents": [
                    {"type": "text", "text": f"服務項目：{service.name}", "wrap": True},
                    {"type": "text", "text": f"預約日期：{date_label}", "wrap": True},
                    {"type": "text", "text": f"預約時段：{start_time} - {end_time}（{service.duration_minutes} 分鐘）", "wrap": True},
                    {"type": "text", "text": f"參考費用：{price_str}", "wrap": True},
                ],
            },
            "footer": {
                "type": "box",
                "layout": "horizontal",
                "spacing": "sm",
                "contents": [
                    {
                        "type": "button",
                        "style": "primary",
                        "action": {
                            "type": "postback",
                            "label": "確認預約",
                            "data": "book:confirm",
                            "displayText": "確認預約",
                        },
                    },
                    {
                        "type": "button",
                        "style": "secondary",
                        "action": {
                            "type": "postback",
                            "label": "取消",
                            "data": "book:abort",
                            "displayText": "取消",
                        },
                    },
                ],
            },
        },
        "quickReply": {
            "items": [
                _quick_reply_postback("確認預約", "book:confirm", "確認預約"),
                _quick_reply_postback("重選時段", "book:back:slot", "重選時段"),
                _quick_reply_postback("取消", "book:abort", "取消"),
            ]
        },
    }


def booking_done_message(shop_name: str, booking: Booking) -> dict:
    return {
        "type": "flex",
        "altText": f"預約成功！編號 {booking.booking_id}（{booking.date_str} {booking.start_time}）",
        "contents": {
            "type": "bubble",
            "header": {
                "type": "box",
                "layout": "vertical",
                "contents": [
                    {"type": "text", "text": f"{shop_name}｜預約成功", "weight": "bold", "size": "md", "color": "#1DB446"}
                ],
            },
            "body": {
                "type": "box",
                "layout": "vertical",
                "spacing": "sm",
                "contents": [
                    {"type": "text", "text": f"預約編號：{booking.booking_id}", "weight": "bold", "wrap": True},
                    {"type": "text", "text": f"服務項目：{booking.service_name}", "wrap": True},
                    {"type": "text", "text": f"預約時間：{booking.date_str} {booking.start_time}-{booking.end_time}", "wrap": True},
                    {"type": "text", "text": "如需取消，請輸入「我的預約」。", "size": "xs", "color": "#666666", "wrap": True},
                ],
            },
        },
    }


def my_bookings_message(bookings: list[Booking]) -> dict:
    if not bookings:
        return text_message(
            "您目前沒有進行中的預約。",
            [_quick_reply_postback("立即預約", "book:start", "我要預約")],
        )
    lines = ["【您的預約紀錄】"]
    items: list[dict] = []
    for b in bookings[:10]:
        lines.append(f"• {b.booking_id}｜{b.date_str} {b.start_time}-{b.end_time}｜{b.service_name}")
        items.append(
            _quick_reply_postback(
                label=f"取消 {b.date_str[5:]} {b.start_time}",
                data=f"book:cancel:{b.booking_id}",
                display_text=f"取消 {b.booking_id}",
            )
        )
    lines.append("\n點選下方按鈕可直接取消對應預約：")
    return text_message("\n".join(lines), items)


def reminder_message(shop_name: str, booking: Booking) -> dict:
    return text_message(
        f"【{shop_name} 預約提醒】\n"
        f"提醒您即將到來的預約：\n"
        f"• 預約編號：{booking.booking_id}\n"
        f"• 服務項目：{booking.service_name}\n"
        f"• 時間：{booking.date_str} {booking.start_time}-{booking.end_time}\n"
        f"如需異動或取消，請回覆「我的預約」。"
    )


def owner_new_booking_text(shop_name: str, booking: Booking) -> tuple[str, str]:
    subject = f"【新預約】{shop_name}｜{booking.date_str} {booking.start_time}"
    body = (
        f"預約編號：{booking.booking_id}\n"
        f"客人：{booking.user_name or booking.user_id}\n"
        f"服務：{booking.service_name}（{booking.duration_minutes} 分鐘）\n"
        f"時段：{booking.date_str} {booking.start_time}-{booking.end_time}"
    )
    return subject, body
