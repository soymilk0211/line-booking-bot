"""雙語支援：指令辨識、語言偵測／偏好、語言檔對齊、雙語提示。全部不連網。"""
from __future__ import annotations

import re
from dataclasses import replace
from datetime import datetime

import pytest

from linebot_booking import commands, i18n, messages
from linebot_booking.flow import BookingFlow
from linebot_booking.models import TAIPEI_TZ, Service
from linebot_booking.repo import InMemoryRepo

NOW = datetime(2026, 12, 7, 9, 0, tzinfo=TAIPEI_TZ)


def make_flow(cfg, client=None, **kw) -> BookingFlow:
    cfg = replace(
        cfg,
        shop_name_en="Test Studio",
        services=tuple(replace(s, name_en=n) for s, n in zip(cfg.services, ("Cut & Style", "Color", "Scalp Spa"))),
        **kw,
    )
    return BookingFlow(cfg, InMemoryRepo(), client, now_fn=lambda: NOW)


def text_of(msgs) -> str:
    return "\n".join(m.get("text") or m.get("altText", "") for m in msgs)


# ---------- 指令辨識 ----------

@pytest.mark.parametrize("text,intent", [
    ("book", "start"), ("Book", "start"), ("  BOOKING  ", "start"), ("Book now!", "start"),
    ("please book", "start"), ("I want to book.", "start"), ("I’d like to book", "start"),
    ("my bookings", "my"), ("My Bookings", "my"), ("my booking", "my"), ("MY  BOOKINGS?", "my"),
    ("cancel booking", "my"), ("Cancel my booking", "my"),
    ("CANCEL", "abort"), ("cancel!", "abort"), ("Confirm", "confirm"), ("yes", "confirm"),
    ("menu", "menu"), ("Help", "help"), ("English", "lang_en"), ("EN", "lang_en"), ("中文", "lang_zh"),
    ("ＢＯＯＫ", "start"),  # 全形
    ("我要預約", "start"), ("預約", "start"), ("我的預約！", "my"), ("取消", "abort"), ("確認預約", "confirm"),
    ("book:start", "start"), ("lang:en", "lang_en"),
])
def test_command_variants(text, intent):
    assert commands.match(text)[0] == intent


@pytest.mark.parametrize("text", [
    "", "   ", "hello there, are you open on sunday?", "I want to book a table at another place",
    "booking fee?", "can I cancel tomorrow's thing", "請問你們在哪？", "What's the price", "😀", "123",
])
def test_chat_sentences_are_not_commands(text):
    assert commands.match(text) is None


# ---------- 語言偵測 ----------

@pytest.mark.parametrize("text,expected", [
    ("我要預約", "zh_TW"), ("book", "en"), ("book 洗剪", "zh_TW"), ("我想 book 2pm", "zh_TW"),
    ("", None), ("   ", None), ("😀👍", None), ("12:30", None), ("book:start", "en"),
])
def test_detect_lang(text, expected):
    assert i18n.detect_lang(text) == expected


def test_auto_detect_ignores_payloads_and_emoji(sample_cfg):
    flow = make_flow(sample_cfg)
    flow.try_handle("U1", "book:start")  # postback 不代表語言
    assert flow.prefs.get("U1") is None
    flow.try_handle("U1", "😀")
    assert flow.prefs.get("U1") is None


# ---------- 偏好記憶與切換 ----------

def test_english_user_gets_english_and_remembers(sample_cfg):
    flow = make_flow(sample_cfg)
    first = flow.try_handle("U1", "My Bookings")
    assert "no upcoming bookings" in text_of(first)
    # 之後的 postback（無語言資訊）仍用英文
    out = flow.try_handle("U1", "book:start")
    assert "Choose a service" in text_of(out) and "Cut & Style" in text_of(out)
    assert flow.lang_of("U1") == "en"


def test_chinese_user_unchanged(sample_cfg):
    flow = make_flow(sample_cfg)
    out = flow.try_handle("U1", "我要預約")
    assert "選擇服務" in text_of(out) and "洗剪造型" in text_of(out)


def test_explicit_switch_sticks_and_midflow_keeps_session(sample_cfg):
    flow = make_flow(sample_cfg)
    flow.try_handle("U1", "我要預約")
    out = flow.try_handle("U1", "English")
    assert "English" in text_of(out)
    assert flow.get_session("U1").step == "select_service"  # 流程不中斷
    # 明確切換後，中文指令也不再把語言切回去
    flow.try_handle("U1", "我的預約")
    assert flow.lang_of("U1") == "en"
    flow.try_handle("U1", "中文")
    assert flow.lang_of("U1") == "zh_TW"
    flow.try_handle("U1", "lang:en")  # 按鈕 payload
    assert flow.lang_of("U1") == "en"


def test_midflow_free_text_does_not_flip_language(sample_cfg):
    flow = make_flow(sample_cfg)
    flow.try_handle("U1", "book")
    flow.try_handle("U1", "洗剪造型")  # 中文服務名稱，不應把英文使用者切成中文
    assert flow.lang_of("U1") == "en"


def test_users_are_independent(sample_cfg):
    flow = make_flow(sample_cfg)
    flow.try_handle("U1", "book")
    flow.try_handle("U2", "預約")
    assert (flow.lang_of("U1"), flow.lang_of("U2")) == ("en", "zh_TW")


def test_auto_detect_off_fixes_language(sample_cfg):
    flow = make_flow(sample_cfg, auto_detect_lang=False, default_lang="zh_TW")
    out = flow.try_handle("U1", "book")
    assert "選擇服務" in text_of(out)
    assert "找不到此服務" in text_of(flow.try_handle("U1", "English"))  # 不當成切換指令
    assert flow.lang_of("U1") == "zh_TW"  # 切換指令無效
    flow2 = make_flow(sample_cfg, auto_detect_lang=False, default_lang="en")
    assert "Choose a service" in text_of(flow2.try_handle("U9", "預約"))


def test_load_config_language_settings(tmp_path, monkeypatch):
    from linebot_booking.config import load_config

    base = 'shop_name: "X"\nservices:\n  - {id: a, name: A, duration_minutes: 30}\n'
    p = tmp_path / "c.yaml"
    p.write_text(base, encoding="utf-8")
    cfg = load_config(p)
    assert (cfg.default_lang, cfg.auto_detect_lang) == ("zh_TW", True)
    monkeypatch.setenv("DEFAULT_LANGUAGE", "en")
    monkeypatch.setenv("AUTO_DETECT_LANGUAGE", "false")
    cfg = load_config(p)
    assert (cfg.default_lang, cfg.auto_detect_lang) == ("en", False)
    monkeypatch.setenv("DEFAULT_LANGUAGE", "fr")
    with pytest.raises(ValueError, match="default_language"):
        load_config(p)


# ---------- 語言檔 ----------

def _placeholders(s: str) -> set[str]:
    return set(re.findall(r"\{(\w+)", s))


def test_locale_keys_aligned():
    base = i18n.CATALOGS["zh_TW"]
    assert set(i18n.SUPPORTED) >= {"zh_TW", "en"}
    for code, cat in i18n.CATALOGS.items():
        assert set(cat) == set(base), f"{code} 與 zh_TW key 不一致：{set(cat) ^ set(base)}"
        for k in (k for k in base if not k.startswith("fmt.date")):  # 日期格式各語言可用不同欄位
            assert _placeholders(cat[k]) == _placeholders(base[k]), f"{code}:{k} 佔位符不一致"


def test_missing_key_falls_back_without_error(monkeypatch):
    monkeypatch.setitem(i18n.CATALOGS, "en", {k: v for k, v in i18n.CATALOGS["en"].items() if k != "hint"})
    assert i18n.t("en", "hint") == i18n.CATALOGS["zh_TW"]["hint"]  # 退回預設語言
    assert i18n.t("en", "no.such.key") == "no.such.key"
    assert i18n.t("xx", "btn.book") == "我要預約"  # 未知語言
    assert i18n.t("en", "menu.welcome") == "menu.welcome"  # 缺佔位符參數不丟例外


def test_no_hardcoded_cjk_in_messages_and_flow():
    from pathlib import Path

    for f in ("messages.py", "flow.py", "reminder.py"):
        src = Path(messages.__file__).with_name(f).read_text(encoding="utf-8")
        code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#") and "CANCEL_CMD_RE =" not in l)
        code = re.sub(r'""".*?"""', "", code, flags=re.S)
        code = re.sub(r"#.*", "", code)
        assert not re.search(r"[一-鿿]", code), f"{f} 仍有寫死的中文"


# ---------- 格式 ----------

def test_formats():
    from datetime import date

    assert i18n.fmt_time("14:05", "en") == "2:05 PM" and i18n.fmt_time("00:00", "en") == "12:00 AM"
    assert i18n.fmt_time("12:30", "en") == "12:30 PM" and i18n.fmt_time("14:05", "zh_TW") == "14:05"
    assert i18n.fmt_date(date(2026, 12, 7), "en", long=True) == "Mon, Dec 7, 2026"
    assert i18n.fmt_date(date(2026, 12, 7), "zh_TW") == "12/07 (一)"
    assert i18n.fmt_price(800, "en") == i18n.fmt_price(800, "zh_TW") == "NT$800"


@pytest.mark.parametrize("raw,expected", [
    ("14:00", "14:00"), ("9:30", "09:30"), ("2pm", "14:00"), ("2:30 PM", "14:30"), ("12am", "00:00"),
    ("12 PM", "12:00"), ("2", None), ("25:00", None), ("13pm", None), ("abc", None), ("", None),
])
def test_parse_time(raw, expected):
    assert i18n.parse_time(raw) == expected


def test_english_booking_end_to_end_with_12h_input(sample_cfg, fake_line_client):
    flow = make_flow(sample_cfg, fake_line_client)
    for t in ["book", "cut & style", "book:date:2026-12-07"]:
        flow.try_handle("U1", t)
    out = flow.try_handle("U1", "2pm")
    assert "2:00 PM - 3:00 PM" in text_of(out) or "2:00 PM" in text_of(out)
    done = flow.try_handle("U1", "Confirm")
    assert "You're booked" in text_of(done)
    assert "Cut & Style" in str(done)
    # 老闆通知維持店家預設語言（中文）
    assert "新預約" in fake_line_client.owner_notifications[-1][0]
    listing = flow.try_handle("U1", "my bookings")
    assert "Mon, Dec 7, 2026 2:00 PM-3:00 PM" in text_of(listing)
    bid = re.search(r"BK\d{8}-[0-9A-F]{6}", text_of(listing)).group(0)
    assert "cancelled" in text_of(flow.try_handle("U1", f"cancel {bid.lower()}"))  # 大小寫不拘


def test_in_flow_english_abort_and_confirm_variants(sample_cfg):
    flow = make_flow(sample_cfg)
    flow.try_handle("U1", "book")
    assert "cancelled" in text_of(flow.try_handle("U1", "CANCEL"))
    assert flow.get_session("U1") is None


# ---------- 看不懂時的雙語提示 ----------

def test_unknown_message_is_bilingual_with_buttons():
    msg = messages.unknown_message()
    assert re.search(r"[一-鿿]", msg["text"]) and "Sorry" in msg["text"]
    items = msg["quickReply"]["items"]
    labels = [i["action"]["label"] for i in items]
    assert len(items) <= 13 and all(len(l) <= 20 for l in labels)
    assert {i["action"]["data"] for i in items} == {"book:start", "book:my", "lang:en", "lang:zh_TW"}


def test_standalone_unknown_returns_hint_and_embedded_returns_none(sample_cfg):
    flow = make_flow(sample_cfg)
    assert flow.try_handle("U1", "asdf qwer") is None  # 嵌入模式：交回宿主
    assert flow.handle_standalone("U1", "asdf qwer") == [messages.unknown_message()]
    assert flow.handle_standalone("U1", "")[0]["quickReply"]
    # menu／help 只在獨立模式攔截
    assert flow.try_handle("U1", "menu") is None
    assert "Welcome" in text_of(flow.handle_standalone("U2", "menu"))
    assert flow.handle_standalone("U2", "help")[0]["quickReply"]


def test_reminder_uses_user_language(sample_cfg, fake_line_client):
    from linebot_booking.reminder import run_reminders

    flow = make_flow(sample_cfg, fake_line_client)
    for t in ["book", "cut & style", "book:date:2026-12-07", "4pm", "confirm"]:
        flow.try_handle("U1", t)
    run_reminders(flow.repo, fake_line_client, flow.cfg, now=NOW, hours_before=24, lang_of=flow.lang_of)
    assert "Booking reminder" in [p for p in fake_line_client.pushes if p[0] == "U1"][-1][1][0]["text"]
