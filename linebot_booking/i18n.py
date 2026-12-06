"""多語言：語言檔載入、文案取用、語言偵測、日期／時間／金額格式、使用者語言偏好。

新增語言：在 locales/ 放 <代碼>.json（key 需與 zh_TW.json 完全一致，測試會檢查）。
"""
from __future__ import annotations

import json
import re
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date
from pathlib import Path

DEFAULT_LANG = "zh_TW"
_LOCALE_DIR = Path(__file__).resolve().parent / "locales"

CATALOGS: dict[str, dict[str, str]] = {
    p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(_LOCALE_DIR.glob("*.json"))
}
SUPPORTED = tuple(CATALOGS)

_CJK_RE = re.compile(r"[㐀-䶿一-鿿぀-ヿ]")
_LATIN_RE = re.compile(r"[A-Za-z]")


def t(lang: str, key: str, **kw) -> str:
    """取文案；該語言缺 key 時退回預設語言，再缺就回傳 key 本身（不丟例外）。"""
    for code in (lang, DEFAULT_LANG):
        tpl = CATALOGS.get(code, {}).get(key)
        if tpl is not None:
            try:
                return tpl.format(**kw)
            except (KeyError, IndexError, ValueError):
                break
    return key


def detect_lang(text: str) -> str | None:
    """含中文字 → zh_TW；只有英文字母 → en；空字串、純數字、emoji → None（無法判斷）。"""
    if _CJK_RE.search(text or ""):
        return "zh_TW"
    if _LATIN_RE.search(text or ""):
        return "en"
    return None


def fmt_date(d: date, lang: str, long: bool = False) -> str:
    key = "fmt.date_long" if long else "fmt.date_short"
    return t(lang, key, y=d.year, m=d.month, d=d.day, wd=t(lang, f"weekday.{d.weekday()}"), mon=t(lang, f"month.{d.month}"))


def fmt_time(hhmm: str, lang: str) -> str:
    if t(lang, "fmt.time12") != "1":
        return hhmm
    h, m = int(hhmm[:2]), hhmm[3:5]
    return f"{(h % 12) or 12}:{m} {'AM' if h < 12 else 'PM'}"


def fmt_price(n: int, lang: str) -> str:
    return t(lang, "fmt.price", n=n)


_TIME_RE = re.compile(r"^(\d{1,2})(?::(\d{2}))?\s*(am|pm)?$")


def parse_time(raw: str) -> str | None:
    """客人輸入的時間 → "HH:MM"。接受 14:00、9:30、2pm、2:30 PM；其餘回 None。"""
    m = _TIME_RE.match(raw.strip().casefold())
    if not m:
        return None
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if ap is None and m.group(2) is None:
        return None  # 單獨的數字（如 "2"）太含糊
    if ap:
        if not 1 <= h <= 12:
            return None
        h = h % 12 + (12 if ap == "pm" else 0)
    if h > 23 or mi > 59:
        return None
    return f"{h:02d}:{mi:02d}"


@dataclass
class LangPref:
    lang: str
    explicit: bool  # True = 使用者明確切換過，不再被自動偵測覆蓋


class LangPrefs:
    """每位使用者的語言偏好（記憶體，上限 maxsize 筆，LRU）。

    shortcut: 重啟會遺失、多實例不共享；需要持久化時換成試算表／資料庫。
    """

    def __init__(self, maxsize: int = 5000):
        self._d: OrderedDict[str, LangPref] = OrderedDict()
        self._max = maxsize

    def get(self, user_id: str) -> LangPref | None:
        return self._d.get(user_id)

    def set(self, user_id: str, lang: str, explicit: bool) -> None:
        self._d[user_id] = LangPref(lang, explicit)
        self._d.move_to_end(user_id)
        while len(self._d) > self._max:
            self._d.popitem(last=False)
