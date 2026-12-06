"""指令辨識：把客人輸入對應到意圖（整句比對，不分大小寫，容忍空白與常見標點）。

只做「整句相等」比對，避免把「I want to book a table elsewhere」這類一般聊天誤判成指令。
"""
from __future__ import annotations

import re
import unicodedata

# 意圖 -> {語言: 同義詞}（同義詞皆為正規化後的形式：小寫、單一空白、無結尾標點）
LEXICON: dict[str, dict[str, set[str]]] = {
    "start": {
        "zh_TW": {"預約", "我要預約", "開始預約", "線上預約"},
        "en": {"book", "booking", "book now", "book an appointment", "make a booking", "make a reservation",
               "make an appointment", "new booking", "reserve", "appointment", "i want to book",
               "i'd like to book", "i would like to book", "i want to make a booking",
               "i want to book an appointment"},
    },
    "my": {
        "zh_TW": {"我的預約", "查詢預約", "查預約", "取消預約"},
        "en": {"my bookings", "my booking", "my appointments", "my appointment", "my reservations",
               "my reservation", "bookings", "view bookings", "view my bookings", "check booking",
               "check my booking", "check my bookings", "show my bookings", "cancel booking",
               "cancel my booking", "cancel my bookings", "cancel bookings", "cancel appointment",
               "cancel my appointment", "cancel reservation", "cancel my reservation"},
    },
    "abort": {
        "zh_TW": {"取消", "取消操作", "結束", "重新開始"},
        "en": {"cancel", "stop", "quit", "exit", "start over", "never mind", "nevermind"},
    },
    "confirm": {
        "zh_TW": {"確認", "確認預約", "確定"},
        "en": {"confirm", "confirm booking", "confirm my booking", "yes", "ok", "okay"},
    },
    "menu": {"zh_TW": {"選單", "主選單"}, "en": {"menu", "main menu", "home", "start", "hi", "hello"}},
    "help": {"zh_TW": {"說明", "幫助", "使用說明"}, "en": {"help", "commands", "how does this work"}},
    "lang_en": {"zh_TW": {"英文", "英語"}, "en": {"english", "en"}},
    "lang_zh": {"zh_TW": {"中文", "繁體中文", "國語"}, "en": {"chinese", "zh", "traditional chinese"}},
}

# 按鈕 postback（與語言無關）
PAYLOADS = {
    "book:start": "start", "book:my": "my", "book:abort": "abort", "book:confirm": "confirm",
    "lang:en": "lang_en", "lang:zh_TW": "lang_zh", "book:help": "help",
}

_INDEX = {w: (intent, lang) for intent, by_lang in LEXICON.items() for lang, ws in by_lang.items() for w in ws}
_TRAIL_CHARS = " \t\r\n\f\v.!?。！？~～,，、"
MAX_COMMAND_CHARS = 200  # 指令詞都很短；過長的文字直接視為非指令，避免正規表達式在超長輸入上耗時
_POLITE_RE = re.compile(r"^(?:please|pls|plz)\s+|\s+(?:please|pls|plz|thanks|thank you)$")


def normalize(text: str) -> str:
    if len(text or "") > MAX_COMMAND_CHARS:
        return ""
    s = unicodedata.normalize("NFKC", text or "").casefold().replace("’", "'")
    s = s.strip().rstrip(_TRAIL_CHARS)  # rstrip 為線性時間，不用會回溯的正規表達式
    s = re.sub(r"\s+", " ", s)
    return _POLITE_RE.sub("", s)


def match(text: str) -> tuple[str, str | None] | None:
    """回傳 (意圖, 語言)；按鈕 payload 的語言為 None；不是指令回傳 None。"""
    raw = (text or "").strip()
    if raw in PAYLOADS:
        return PAYLOADS[raw], None
    return _INDEX.get(normalize(raw))
