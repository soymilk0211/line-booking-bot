"""LINE Quick Reply 與 Flex Message JSON 組裝器（不依賴 LINE SDK）。文案全在 locales/*.json。"""
from __future__ import annotations

from datetime import date
from typing import Callable

from .i18n import DEFAULT_LANG, fmt_date, fmt_price, fmt_time, t
from .models import Booking, Service

NameOf = Callable[[Booking], str]


def _quick_reply_postback(label: str, data: str, display_text: str | None = None) -> dict:
    action: dict = {
        "type": "postback",
        "label": label[:20],
        "data": data[:300],
    }
    if display_text:
        action["displayText"] = display_text[:300]
    return {"type": "action", "action": action}


def _btn(lang: str, key: str, data: str) -> dict:
    label = t(lang, key)
    return _quick_reply_postback(label, data, label)


def text_message(text: str, quick_reply_items: list[dict] | None = None) -> dict:
    msg: dict = {"type": "text", "text": text[:5000]}
    if quick_reply_items:
        msg["quickReply"] = {"items": quick_reply_items[:13]}
    return msg


def _main_buttons(lang: str) -> list[dict]:
    return [_btn(lang, "btn.book", "book:start"), _btn(lang, "btn.my", "book:my")]


def when_text(date_str: str, start: str, end: str, lang: str) -> str:
    return f"{fmt_date(date.fromisoformat(date_str), lang, long=True)} {fmt_time(start, lang)}-{fmt_time(end, lang)}"


def menu_message(shop_name: str, lang: str = DEFAULT_LANG) -> dict:
    return text_message(
        t(lang, "menu.welcome", shop=shop_name),
        _main_buttons(lang) + [_btn(lang, "btn.help", "book:help"), _lang_button(lang)],
    )


def _lang_button(lang: str) -> dict:
    """切換語言的按鈕：顯示「另一種」語言。"""
    return _btn(lang, "btn.lang_zh", "lang:zh_TW") if lang == "en" else _btn(lang, "btn.lang_en", "lang:en")


def help_message(lang: str = DEFAULT_LANG) -> dict:
    return text_message(t(lang, "help.text"), _main_buttons(lang) + [_lang_button(lang)])


def unknown_message() -> dict:
    """看不懂時的雙語提示（一句中文＋一句英文）與按鈕。"""
    zh, en = "zh_TW", "en"
    items = [
        _quick_reply_postback(f"{t(zh, 'btn.book')} Book", "book:start", t(zh, "btn.book")),
        _quick_reply_postback(f"{t(zh, 'btn.my')} My bookings", "book:my", t(zh, "btn.my")),
        _btn(zh, "btn.lang_en", "lang:en"),
        _btn(en, "btn.lang_zh", "lang:zh_TW"),
    ]
    return text_message(f"{t(zh, 'hint')}\n{t(en, 'hint')}", items)


def language_switched_message(lang: str) -> dict:
    return text_message(t(lang, "lang.switched"), _main_buttons(lang))


def service_selection_message(shop_name: str, services: tuple[Service, ...], lang: str = DEFAULT_LANG) -> dict:
    lines = [t(lang, "service.title", shop=shop_name), t(lang, "service.prompt")]
    items: list[dict] = []
    for svc in services[:12]:
        price = t(lang, "fmt.price_suffix", n=svc.price) if svc.price else ""
        lines.append(t(lang, "service.line", name=svc.label(lang), minutes=svc.duration_minutes, price=price))
        items.append(
            _quick_reply_postback(
                label=svc.label(lang),
                data=f"book:service:{svc.id}",
                display_text=svc.label(lang),
            )
        )
    items.append(_btn(lang, "btn.cancel", "book:abort"))
    return text_message("\n".join(lines), items)


def date_selection_message(service: Service, dates: list[date], lang: str = DEFAULT_LANG) -> dict:
    if not dates:
        return text_message(t(lang, "date.none"))
    items = [
        _quick_reply_postback(
            label=fmt_date(d, lang),
            data=f"book:date:{d.isoformat()}",
            display_text=d.isoformat(),
        )
        for d in dates[:12]
    ]
    items.append(_btn(lang, "btn.cancel", "book:abort"))
    return text_message(
        t(lang, "date.prompt", service=service.label(lang), minutes=service.duration_minutes),
        items,
    )


def slot_selection_message(service: Service, target_date: date, slots: list[str], lang: str = DEFAULT_LANG) -> dict:
    date_label = fmt_date(target_date, lang, long=True)
    if not slots:
        return text_message(
            t(lang, "slot.none", date=date_label),
            [_btn(lang, "btn.reselect_date", "book:back:date"), _btn(lang, "btn.cancel", "book:abort")],
        )
    items = [
        _quick_reply_postback(label=fmt_time(s, lang), data=f"book:slot:{s}", display_text=fmt_time(s, lang))
        for s in slots[:11]
    ]
    items.append(_btn(lang, "btn.reselect_date", "book:back:date"))
    items.append(_btn(lang, "btn.cancel", "book:abort"))
    extra = t(lang, "slot.extra", total=len(slots)) if len(slots) > 11 else ""
    return text_message(
        t(lang, "slot.prompt", service=service.label(lang), date=date_label, extra=extra),
        items,
    )


def confirm_booking_message(
    shop_name: str,
    service: Service,
    target_date: date,
    start_time: str,
    end_time: str,
    lang: str = DEFAULT_LANG,
) -> dict:
    date_label = fmt_date(target_date, lang, long=True)
    start, end = fmt_time(start_time, lang), fmt_time(end_time, lang)
    price_str = fmt_price(service.price, lang) if service.price else t(lang, "fmt.price_quote")
    confirm_label, cancel_label = t(lang, "btn.confirm"), t(lang, "btn.cancel")
    return {
        "type": "flex",
        "altText": t(lang, "confirm.alt", service=service.label(lang), date=date_label, start=start, end=end),
        "contents": {
            "type": "bubble",
            "header": {
                "type": "box",
                "layout": "vertical",
                "contents": [
                    {"type": "text", "text": t(lang, "confirm.title", shop=shop_name), "weight": "bold", "size": "md"}
                ],
            },
            "body": {
                "type": "box",
                "layout": "vertical",
                "spacing": "sm",
                "contents": [
                    {"type": "text", "text": t(lang, "confirm.service", service=service.label(lang)), "wrap": True},
                    {"type": "text", "text": t(lang, "confirm.date", date=date_label), "wrap": True},
                    {"type": "text", "text": t(lang, "confirm.time", start=start, end=end, minutes=service.duration_minutes), "wrap": True},
                    {"type": "text", "text": t(lang, "confirm.price", price=price_str), "wrap": True},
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
                        "action": {"type": "postback", "label": confirm_label, "data": "book:confirm", "displayText": confirm_label},
                    },
                    {
                        "type": "button",
                        "style": "secondary",
                        "action": {"type": "postback", "label": cancel_label, "data": "book:abort", "displayText": cancel_label},
                    },
                ],
            },
        },
        "quickReply": {
            "items": [
                _btn(lang, "btn.confirm", "book:confirm"),
                _btn(lang, "btn.reselect_slot", "book:back:slot"),
                _btn(lang, "btn.cancel", "book:abort"),
            ]
        },
    }


def booking_done_message(shop_name: str, booking: Booking, lang: str = DEFAULT_LANG, service_name: str | None = None) -> dict:
    when = when_text(booking.date_str, booking.start_time, booking.end_time, lang)
    return {
        "type": "flex",
        "altText": t(lang, "done.alt", id=booking.booking_id, date=booking.date_str, start=fmt_time(booking.start_time, lang)),
        "contents": {
            "type": "bubble",
            "header": {
                "type": "box",
                "layout": "vertical",
                "contents": [
                    {"type": "text", "text": t(lang, "done.title", shop=shop_name), "weight": "bold", "size": "md", "color": "#1DB446"}
                ],
            },
            "body": {
                "type": "box",
                "layout": "vertical",
                "spacing": "sm",
                "contents": [
                    {"type": "text", "text": t(lang, "done.id", id=booking.booking_id), "weight": "bold", "wrap": True},
                    {"type": "text", "text": t(lang, "done.service", service=service_name or booking.service_name), "wrap": True},
                    {"type": "text", "text": t(lang, "done.time", when=when), "wrap": True},
                    {"type": "text", "text": t(lang, "done.hint"), "size": "xs", "color": "#666666", "wrap": True},
                ],
            },
        },
    }


def my_bookings_message(bookings: list[Booking], lang: str = DEFAULT_LANG, name_of: NameOf | None = None) -> dict:
    if not bookings:
        return text_message(t(lang, "my.empty"), [_btn(lang, "btn.book_now", "book:start")])
    name_of = name_of or (lambda b: b.service_name)
    lines = [t(lang, "my.title")]
    items: list[dict] = []
    for b in bookings[:10]:
        when = when_text(b.date_str, b.start_time, b.end_time, lang)
        lines.append(t(lang, "my.line", id=b.booking_id, when=when, service=name_of(b)))
        items.append(
            _quick_reply_postback(
                label=t(lang, "my.cancel_label", md=b.date_str[5:], start=fmt_time(b.start_time, lang)),
                data=f"book:cancel:{b.booking_id}",
                display_text=t(lang, "my.cancel_display", id=b.booking_id),
            )
        )
    lines.append(t(lang, "my.hint"))
    return text_message("\n".join(lines), items)


def reminder_message(shop_name: str, booking: Booking, lang: str = DEFAULT_LANG, service_name: str | None = None) -> dict:
    return text_message(
        t(
            lang,
            "reminder",
            shop=shop_name,
            id=booking.booking_id,
            service=service_name or booking.service_name,
            when=when_text(booking.date_str, booking.start_time, booking.end_time, lang),
        )
    )


def owner_new_booking_text(shop_name: str, booking: Booking, lang: str = DEFAULT_LANG) -> tuple[str, str]:
    subject = t(lang, "owner.subject", shop=shop_name, date=booking.date_str, start=booking.start_time)
    body = t(
        lang,
        "owner.body",
        id=booking.booking_id,
        customer=booking.user_name or booking.user_id,
        service=booking.service_name,
        minutes=booking.duration_minutes,
        date=booking.date_str,
        start=booking.start_time,
        end=booking.end_time,
    )
    return subject, body
