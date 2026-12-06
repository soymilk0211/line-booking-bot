"""預約資料儲存層：BookingRepo 介面、InMemoryRepo、CsvBookingRepo、GoogleSheetsRepo。

沿用（作者先前專案的寫法，複製並微調）：
- _cell() 防試算表公式注入
- Google 服務帳號憑證載入邏輯（支援 JSON 字串或檔案路徑）
- gspread 工作表自動建立與標題列初始化模式
"""
from __future__ import annotations

import csv
import json
import os
import threading
import uuid
from abc import ABC, abstractmethod
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .config import env
from .models import TAIPEI_TZ, Booking, Service, ShopConfig
from .slots import compute_end_time, is_slot_available

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None

BOOKING_COLUMNS = [
    "booking_id",
    "user_id",
    "user_name",
    "service_id",
    "service_name",
    "date",
    "start_time",
    "end_time",
    "duration_minutes",
    "status",
    "created_at",
    "cancelled_at",
    "reminded_at",
]


class BookingError(Exception):
    """預約儲存層基底例外。"""


class SlotUnavailableError(BookingError):
    """時段已被他人預約或不再可用。"""


class BookingNotFoundError(BookingError):
    """找不到預約紀錄，或非本人預約。"""


_QUOTE_TRIGGERS = ("=", "+", "-", "@", "\t", "\r", "\n", "'")


def _cell(v: Any) -> str:
    v = "" if v is None else str(v)
    # 公式起始字元加 ' 前綴；原值本身以 ' 開頭也加，讓讀回時的還原可逆
    return "'" + v if v.startswith(_QUOTE_TRIGGERS) else v  # no spreadsheet formula injection


def _unquote_cell(v: Any) -> str:
    s = "" if v is None else str(v).strip()
    if len(s) >= 2 and s.startswith("'") and s[1] in "=+-@\t\r\n'":
        return s[1:]
    return s


def _booking_to_row(b: Booking) -> list[str]:
    return [
        _cell(b.booking_id),
        _cell(b.user_id),
        _cell(b.user_name),
        _cell(b.service_id),
        _cell(b.service_name),
        _cell(b.date_str),
        _cell(b.start_time),
        _cell(b.end_time),
        _cell(b.duration_minutes),
        _cell(b.status),
        _cell(b.created_at),
        _cell(b.cancelled_at),
        _cell(b.reminded_at),
    ]


def _row_to_booking(d: dict[str, Any]) -> Booking:
    return Booking(
        booking_id=_unquote_cell(d.get("booking_id", "")),
        user_id=_unquote_cell(d.get("user_id", "")),
        user_name=_unquote_cell(d.get("user_name", "")),
        service_id=_unquote_cell(d.get("service_id", "")),
        service_name=_unquote_cell(d.get("service_name", "")),
        date_str=_unquote_cell(d.get("date", "")),
        start_time=_unquote_cell(d.get("start_time", "")),
        end_time=_unquote_cell(d.get("end_time", "")),
        duration_minutes=int(_unquote_cell(d.get("duration_minutes", "0")) or 0),
        status=_unquote_cell(d.get("status", "confirmed")) or "confirmed",
        created_at=_unquote_cell(d.get("created_at", "")),
        cancelled_at=_unquote_cell(d.get("cancelled_at", "")),
        reminded_at=_unquote_cell(d.get("reminded_at", "")),
    )


def new_booking_id(now: datetime) -> str:
    return f"BK{now.strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"


class BookingRepo(ABC):
    """預約儲存層抽象介面。"""

    @abstractmethod
    def list_all(self) -> list[Booking]:
        raise NotImplementedError

    def list_by_date(self, date_str: str) -> list[Booking]:
        return [b for b in self.list_all() if b.date_str == date_str]

    def list_by_user(self, user_id: str, include_cancelled: bool = False) -> list[Booking]:
        out = [
            b
            for b in self.list_all()
            if b.user_id == user_id and (include_cancelled or b.status == "confirmed")
        ]
        out.sort(key=lambda b: (b.date_str, b.start_time))
        return out

    def list_upcoming_for_reminder(
        self,
        now: datetime,
        hours_before: float,
    ) -> list[Booking]:
        """挑出「已確認、尚未提醒、開始時間在 (now, now + hours_before]」的預約。"""
        now_tp = now.astimezone(TAIPEI_TZ)
        cutoff = now_tp + timedelta(hours=hours_before)
        out: list[Booking] = []
        for b in self.list_all():
            if b.status != "confirmed" or b.reminded_at:
                continue
            start_dt = b.start_dt(TAIPEI_TZ)
            if now_tp < start_dt <= cutoff:
                out.append(b)
        out.sort(key=lambda b: (b.date_str, b.start_time))
        return out

    def get(self, booking_id: str) -> Booking | None:
        for b in self.list_all():
            if b.booking_id == booking_id:
                return b
        return None

    @abstractmethod
    def create_if_available(
        self,
        *,
        cfg: ShopConfig,
        user_id: str,
        user_name: str,
        service: Service,
        date_str: str,
        start_time: str,
        now: datetime,
    ) -> Booking:
        """重新檢查時段可用後寫入；若已被搶走則丟出 SlotUnavailableError。"""
        raise NotImplementedError

    @abstractmethod
    def cancel(self, booking_id: str, user_id: str, now: datetime) -> Booking:
        """取消指定使用者的預約；非本人或找不到丟出 BookingNotFoundError。"""
        raise NotImplementedError

    @abstractmethod
    def mark_reminded(self, booking_id: str, now: datetime) -> None:
        """標記預約已發送提醒。"""
        raise NotImplementedError


class InMemoryRepo(BookingRepo):
    """記憶體儲存（測試與開發用），以 Lock 保護同時搶位。"""

    def __init__(self, initial: list[Booking] | None = None):
        self._lock = threading.Lock()
        self._items: list[Booking] = list(initial or [])

    def list_all(self) -> list[Booking]:
        with self._lock:
            return list(self._items)

    def create_if_available(
        self,
        *,
        cfg: ShopConfig,
        user_id: str,
        user_name: str,
        service: Service,
        date_str: str,
        start_time: str,
        now: datetime,
    ) -> Booking:
        target_date = datetime.strptime(date_str, "%Y-%m-%d").date()
        now_tp = now.astimezone(cfg.tz)
        with self._lock:
            same_day = [b for b in self._items if b.date_str == date_str]
            if not is_slot_available(cfg, target_date, service, start_time, same_day, now=now_tp):
                raise SlotUnavailableError(f"時段 {date_str} {start_time} 已被預約或不可用")
            booking = Booking(
                booking_id=new_booking_id(now_tp),
                user_id=user_id,
                user_name=user_name,
                service_id=service.id,
                service_name=service.name,
                date_str=date_str,
                start_time=start_time,
                end_time=compute_end_time(start_time, service.duration_minutes),
                duration_minutes=service.duration_minutes,
                status="confirmed",
                created_at=now_tp.isoformat(timespec="seconds"),
            )
            self._items.append(booking)
            return booking

    def cancel(self, booking_id: str, user_id: str, now: datetime) -> Booking:
        now_tp = now.astimezone(TAIPEI_TZ)
        with self._lock:
            for b in self._items:
                if b.booking_id == booking_id and b.user_id == user_id:
                    if b.status == "cancelled":
                        return b
                    b.status = "cancelled"
                    b.cancelled_at = now_tp.isoformat(timespec="seconds")
                    return b
        raise BookingNotFoundError(f"找不到屬於您的預約：{booking_id}")

    def mark_reminded(self, booking_id: str, now: datetime) -> None:
        now_tp = now.astimezone(TAIPEI_TZ)
        with self._lock:
            for b in self._items:
                if b.booking_id == booking_id:
                    b.reminded_at = now_tp.isoformat(timespec="seconds")
                    return


class CsvBookingRepo(BookingRepo):
    """本機 CSV 檔案儲存（無需 GCP 憑證，適合本機執行與測試）。"""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    @contextmanager
    def _locked(self):
        """執行緒鎖＋檔案鎖（fcntl）：同機多個 worker 也不會同時讀改寫；Windows 無 fcntl 則只有執行緒鎖。"""
        with self._lock:
            if fcntl is None:
                yield
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.with_suffix(self.path.suffix + ".lock").open("a") as lf:
                fcntl.flock(lf, fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(lf, fcntl.LOCK_UN)

    def _read_all_unlocked(self) -> list[Booking]:
        if not self.path.exists():
            return []
        with self.path.open("r", newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            return [_row_to_booking(row) for row in reader if row.get("booking_id")]

    def _write_all_unlocked(self, items: list[Booking]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f"{self.path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")  # 先寫暫存再 replace，避免寫到一半損毀
        with tmp.open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(BOOKING_COLUMNS)
            for b in items:
                writer.writerow(_booking_to_row(b))
        tmp.replace(self.path)

    def list_all(self) -> list[Booking]:
        with self._locked():
            return self._read_all_unlocked()

    def create_if_available(
        self,
        *,
        cfg: ShopConfig,
        user_id: str,
        user_name: str,
        service: Service,
        date_str: str,
        start_time: str,
        now: datetime,
    ) -> Booking:
        target_date = datetime.strptime(date_str, "%Y-%m-%d").date()
        now_tp = now.astimezone(cfg.tz)
        with self._locked():
            items = self._read_all_unlocked()
            same_day = [b for b in items if b.date_str == date_str]
            if not is_slot_available(cfg, target_date, service, start_time, same_day, now=now_tp):
                raise SlotUnavailableError(f"時段 {date_str} {start_time} 已被預約或不可用")
            booking = Booking(
                booking_id=new_booking_id(now_tp),
                user_id=user_id,
                user_name=user_name,
                service_id=service.id,
                service_name=service.name,
                date_str=date_str,
                start_time=start_time,
                end_time=compute_end_time(start_time, service.duration_minutes),
                duration_minutes=service.duration_minutes,
                status="confirmed",
                created_at=now_tp.isoformat(timespec="seconds"),
            )
            items.append(booking)
            self._write_all_unlocked(items)
            return booking

    def cancel(self, booking_id: str, user_id: str, now: datetime) -> Booking:
        now_tp = now.astimezone(TAIPEI_TZ)
        with self._locked():
            items = self._read_all_unlocked()
            for b in items:
                if b.booking_id == booking_id and b.user_id == user_id:
                    if b.status != "cancelled":
                        b.status = "cancelled"
                        b.cancelled_at = now_tp.isoformat(timespec="seconds")
                        self._write_all_unlocked(items)
                    return b
        raise BookingNotFoundError(f"找不到屬於您的預約：{booking_id}")

    def mark_reminded(self, booking_id: str, now: datetime) -> None:
        now_tp = now.astimezone(TAIPEI_TZ)
        with self._locked():
            items = self._read_all_unlocked()
            changed = False
            for b in items:
                if b.booking_id == booking_id:
                    b.reminded_at = now_tp.isoformat(timespec="seconds")
                    changed = True
                    break
            if changed:
                self._write_all_unlocked(items)


class GoogleSheetsRepo(BookingRepo):
    """Google Sheets 儲存層（gspread + 服務帳號）。

    同時搶位處理：
    1. 單實例內以 threading.Lock 序列化寫入。
    2. 寫入前重新讀取工作表，確認時段仍可用。
    3. 寫入後再次讀取確認：若跨實例同時寫入造成重疊超過 capacity，
       由較後寫入（列號較大）的一方將自身標記為 cancelled 並丟出 SlotUnavailableError。
    """

    SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]

    def __init__(
        self,
        sheet_id: str | None = None,
        worksheet_name: str | None = None,
        service_account_json: str | None = None,
        worksheet: Any | None = None,  # 測試可直接注入 mock worksheet
    ):
        self.sheet_id = sheet_id if sheet_id is not None else env("GOOGLE_SHEETS_ID")
        self.worksheet_name = worksheet_name or env("GOOGLE_SHEETS_WORKSHEET", "bookings")
        self.service_account_json = (
            service_account_json if service_account_json is not None else env("GOOGLE_SERVICE_ACCOUNT_JSON")
        )
        self._worksheet = worksheet
        self._lock = threading.Lock()

    def _get_worksheet(self) -> Any:
        if self._worksheet is not None:
            return self._worksheet
        if not self.sheet_id or not self.service_account_json:
            raise RuntimeError("請設定 GOOGLE_SHEETS_ID 與 GOOGLE_SERVICE_ACCOUNT_JSON")
        try:
            import gspread
            from google.oauth2 import service_account
        except ImportError as e:
            raise RuntimeError("需要安裝 gspread 與 google-auth：pip install gspread google-auth") from e

        # 服務帳號載入方式沿用作者先前專案的寫法
        raw = self.service_account_json
        info = json.loads(raw if raw.lstrip().startswith("{") else Path(raw).read_text(encoding="utf-8"))
        creds = service_account.Credentials.from_service_account_info(info, scopes=self.SCOPES)
        client = gspread.authorize(creds)
        book = client.open_by_key(self.sheet_id)
        try:
            ws = book.worksheet(self.worksheet_name)
        except gspread.WorksheetNotFound:
            ws = book.add_worksheet(title=self.worksheet_name, rows=1000, cols=len(BOOKING_COLUMNS))
        header = ws.row_values(1)
        if not header:
            ws.append_row(BOOKING_COLUMNS, value_input_option="RAW")
        self._worksheet = ws
        return ws

    def _read_rows_with_index(self, ws: Any) -> list[tuple[int, Booking]]:
        values = ws.get_all_values()
        if not values:
            return []
        header = [h.strip().lstrip("\ufeff") for h in values[0]]
        out: list[tuple[int, Booking]] = []
        for row_idx, rec in enumerate(values[1:], start=2):
            if not any(str(c).strip() for c in rec):
                continue
            padded = list(rec) + [""] * (len(header) - len(rec))
            d = dict(zip(header, padded))
            if d.get("booking_id"):
                out.append((row_idx, _row_to_booking(d)))
        return out

    def list_all(self) -> list[Booking]:
        ws = self._get_worksheet()
        return [b for _, b in self._read_rows_with_index(ws)]

    def create_if_available(
        self,
        *,
        cfg: ShopConfig,
        user_id: str,
        user_name: str,
        service: Service,
        date_str: str,
        start_time: str,
        now: datetime,
    ) -> Booking:
        target_date = datetime.strptime(date_str, "%Y-%m-%d").date()
        now_tp = now.astimezone(cfg.tz)
        ws = self._get_worksheet()
        with self._lock:
            # 1. 寫入前重新讀取檢查
            existing = [b for _, b in self._read_rows_with_index(ws) if b.date_str == date_str]
            if not is_slot_available(cfg, target_date, service, start_time, existing, now=now_tp):
                raise SlotUnavailableError(f"時段 {date_str} {start_time} 已被預約或不可用")

            booking = Booking(
                booking_id=new_booking_id(now_tp),
                user_id=user_id,
                user_name=user_name,
                service_id=service.id,
                service_name=service.name,
                date_str=date_str,
                start_time=start_time,
                end_time=compute_end_time(start_time, service.duration_minutes),
                duration_minutes=service.duration_minutes,
                status="confirmed",
                created_at=now_tp.isoformat(timespec="seconds"),
            )
            ws.append_row(_booking_to_row(booking), value_input_option="RAW")

            # 2. 寫入後複查（處理多實例同時寫入同一時段）
            after_rows = self._read_rows_with_index(ws)
            my_row_idx: int | None = None
            cand_start = booking.start_dt(cfg.tz)
            cand_end = booking.end_dt(cfg.tz)
            overlapping_indices: list[int] = []
            for row_idx, b in after_rows:
                if b.booking_id == booking.booking_id:
                    my_row_idx = row_idx
                if b.status == "confirmed" and b.date_str == date_str:
                    if b.start_dt(cfg.tz) < cand_end and cand_start < b.end_dt(cfg.tz):
                        overlapping_indices.append(row_idx)
            overlapping_indices.sort()
            if my_row_idx is not None and my_row_idx not in overlapping_indices[: cfg.capacity]:
                status_col = BOOKING_COLUMNS.index("status") + 1
                cancelled_col = BOOKING_COLUMNS.index("cancelled_at") + 1
                ws.update_cell(my_row_idx, status_col, "cancelled")
                ws.update_cell(my_row_idx, cancelled_col, now_tp.isoformat(timespec="seconds"))
                raise SlotUnavailableError(f"時段 {date_str} {start_time} 剛剛已被他人搶先預約")

            return booking

    def cancel(self, booking_id: str, user_id: str, now: datetime) -> Booking:
        now_tp = now.astimezone(TAIPEI_TZ)
        ws = self._get_worksheet()
        status_col = BOOKING_COLUMNS.index("status") + 1
        cancelled_col = BOOKING_COLUMNS.index("cancelled_at") + 1
        with self._lock:
            for row_idx, b in self._read_rows_with_index(ws):
                if b.booking_id == booking_id and b.user_id == user_id:
                    if b.status != "cancelled":
                        b.status = "cancelled"
                        b.cancelled_at = now_tp.isoformat(timespec="seconds")
                        ws.update_cell(row_idx, status_col, "cancelled")
                        ws.update_cell(row_idx, cancelled_col, b.cancelled_at)
                    return b
        raise BookingNotFoundError(f"找不到屬於您的預約：{booking_id}")

    def mark_reminded(self, booking_id: str, now: datetime) -> None:
        now_tp = now.astimezone(TAIPEI_TZ)
        ws = self._get_worksheet()
        reminded_col = BOOKING_COLUMNS.index("reminded_at") + 1
        with self._lock:
            for row_idx, b in self._read_rows_with_index(ws):
                if b.booking_id == booking_id:
                    ws.update_cell(row_idx, reminded_col, now_tp.isoformat(timespec="seconds"))
                    return
