# -*- coding: utf-8 -*-
"""Google Sheets 및 로컬 CSV 백엔드 입출력 클라이언트."""
from __future__ import annotations

import csv
import json
import os
from pathlib import Path
from typing import Iterable, Optional

from src.models import AlertRecord, Holding, StrategyConfig, WatchItem

TAB_HOLDINGS = "보유현황"
TAB_WATCHLIST = "관심_구름신호"
TAB_CONFIG = "설정"
TAB_ALERTS = "알림이력"

HOLDINGS_HEADERS = ["자산구분", "종목명", "티커", "보유수량", "평균매입가", "통화", "투자내_목표비중(%)", "개별손절선(%)", "비고"]
WATCHLIST_HEADERS = ["자산구분", "종목명", "티커", "목표_진입비중(%)", "활성화(Y/N)"]
CONFIG_HEADERS = ["항목", "값", "설명"]
ALERTS_HEADERS = ["발송시각", "티커", "신호종류", "당시가격", "상세"]

CONFIG_DEFAULTS: list[dict[str, str]] = [
    {"항목": "기본_손절선(%)", "값": "-7.0", "설명": "개별손절선 미입력 시 적용되는 기본 손절선"},
    {"항목": "비율모드", "값": "AUTO_TAA", "설명": "AUTO_TAA(유기적 자동) 또는 MANUAL(수동 고정)"},
    {"항목": "수동_투자비율(%)", "값": "60", "설명": "비율모드가 MANUAL일 때 적용할 투자자산 비율(%)"},
    {"항목": "리밸런싱_최소편차(%)", "값": "3.0", "설명": "목표비중과 현재비중 차이가 이 값(%p) 미만이면 유지"},
    {"항목": "알림_쿨다운(시간)", "값": "12", "설명": "동일 종목·동일 신호 재알림 방지 시간"},
]


def parse_number(value: object, default: Optional[float] = 0.0) -> Optional[float]:
    """쉼표·통화기호·퍼센트가 포함된 문자열을 float로 안전하게 변환."""
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return default
    cleaned = (
        text.replace(",", "")
        .replace("%", "")
        .replace("원", "")
        .replace("₩", "")
        .replace("$", "")
        .strip()
    )
    if not cleaned:
        return default
    return float(cleaned)


def parse_bool(value: object, default: bool = True) -> bool:
    if value is None:
        return default
    text = str(value).strip().upper()
    if not text:
        return default
    return text in {"Y", "YES", "TRUE", "1", "ON", "활성", "예"}


def _holding_to_row(holding: "Holding") -> dict[str, object]:
    return {
        "자산구분": holding.category,
        "종목명": holding.name,
        "티커": holding.ticker,
        "보유수량": holding.quantity,
        "평균매입가": holding.avg_buy_price,
        "통화": holding.currency,
        "투자내_목표비중(%)": holding.target_invest_weight_pct,
        "개별손절선(%)": "" if holding.stop_loss_pct is None else holding.stop_loss_pct,
        "비고": holding.account,
    }


def _watch_item_to_row(item: "WatchItem") -> dict[str, object]:
    return {
        "자산구분": item.category,
        "종목명": item.name,
        "티커": item.ticker,
        "목표_진입비중(%)": item.target_entry_weight_pct,
        "활성화(Y/N)": "Y" if item.enabled else "N",
    }


def _rows_to_holdings(rows: list[dict[str, object]]) -> list[Holding]:
    holdings: list[Holding] = []
    for row in rows:
        name = str(row.get("종목명", "")).strip()
        ticker = str(row.get("티커", "")).strip()
        category = str(row.get("자산구분", "")).strip()
        if not name and not ticker:
            continue
        if category not in {"투자_국내", "투자_미국", "투자_코인", "현금_안전자산"}:
            raise ValueError(f"지원하지 않는 자산구분입니다: {category!r} (종목: {name})")
        currency = str(row.get("통화", "KRW")).strip().upper() or "KRW"
        if currency not in {"KRW", "USD"}:
            raise ValueError(f"지원하지 않는 통화입니다: {currency!r} (종목: {name})")

        qty = parse_number(row.get("보유수량"), 0.0) or 0.0
        avg_price = parse_number(row.get("평균매입가"), 0.0) or 0.0
        target_weight = parse_number(row.get("투자내_목표비중(%)"), 0.0) or 0.0
        stop_loss = parse_number(row.get("개별손절선(%)"), None)
        if stop_loss is not None and stop_loss > 0:
            # 사용자가 양수(예: 7)로 입력해도 손절선(-7.0)으로 정규화
            stop_loss = -abs(stop_loss)
        account = str(row.get("비고", row.get("계좌", ""))).strip()

        holdings.append(
            Holding(
                category=category,  # type: ignore[arg-type]
                name=name or ticker,
                ticker=ticker or "CASH",
                quantity=qty,
                avg_buy_price=avg_price,
                currency=currency,  # type: ignore[arg-type]
                target_invest_weight_pct=target_weight,
                stop_loss_pct=stop_loss,
                account=account,
            )
        )
    return holdings


def _rows_to_watchlist(rows: list[dict[str, object]]) -> list[WatchItem]:
    items: list[WatchItem] = []
    for row in rows:
        ticker = str(row.get("티커", "")).strip()
        name = str(row.get("종목명", "")).strip()
        category = str(row.get("자산구분", "")).strip()
        if not ticker:
            continue
        if category not in {"투자_국내", "투자_미국", "투자_코인"}:
            raise ValueError(f"관심_구름신호 자산구분 오류: {category!r} ({ticker})")
        items.append(
            WatchItem(
                category=category,  # type: ignore[arg-type]
                name=name or ticker,
                ticker=ticker,
                target_entry_weight_pct=parse_number(row.get("목표_진입비중(%)"), 5.0) or 5.0,
                enabled=parse_bool(row.get("활성화(Y/N)"), True),
            )
        )
    return items


def _rows_to_config(rows: list[dict[str, object]]) -> StrategyConfig:
    kv: dict[str, object] = {}
    for row in rows:
        key = str(row.get("항목", row.get("key", ""))).strip()
        val = row.get("값", row.get("value", ""))
        if key:
            kv[key] = val

    default_sl = parse_number(kv.get("기본_손절선(%)"), -7.0)
    if default_sl is None:
        default_sl = -7.0
    elif default_sl > 0:
        default_sl = -abs(default_sl)

    mode = str(kv.get("비율모드", "AUTO_TAA")).strip().upper() or "AUTO_TAA"
    if mode not in {"AUTO_TAA", "MANUAL"}:
        mode = "AUTO_TAA"

    return StrategyConfig(
        default_stop_loss_pct=default_sl,
        ratio_mode=mode,  # type: ignore[arg-type]
        manual_invest_ratio_pct=parse_number(kv.get("수동_투자비율(%)"), 60.0) or 60.0,
        rebalance_min_diff_pct=parse_number(kv.get("리밸런싱_최소편차(%)"), 3.0) or 3.0,
        alert_cooldown_hours=parse_number(kv.get("알림_쿨다운(시간)"), 12.0) or 12.0,
    )


def _rows_to_alerts(rows: list[dict[str, object]]) -> list[AlertRecord]:
    alerts: list[AlertRecord] = []
    for row in rows:
        ts = str(row.get("발송시각", "")).strip()
        ticker = str(row.get("티커", "")).strip()
        sig = str(row.get("신호종류", "")).strip()
        if not ts or not ticker:
            continue
        alerts.append(
            AlertRecord(
                timestamp_iso=ts,
                ticker=ticker,
                signal_type=sig,
                price=parse_number(row.get("당시가격"), 0.0) or 0.0,
                detail=str(row.get("상세", "")).strip(),
            )
        )
    return alerts


class PortfolioStore:
    """포트폴리오 저장소 추상 인터페이스."""

    def load_holdings(self) -> list[Holding]:
        raise NotImplementedError

    def load_watchlist(self) -> list[WatchItem]:
        raise NotImplementedError

    def load_config(self) -> StrategyConfig:
        raise NotImplementedError

    def load_alert_history(self) -> list[AlertRecord]:
        raise NotImplementedError

    def append_alerts(self, records: Iterable[AlertRecord]) -> None:
        raise NotImplementedError

    def upsert_holding(self, holding: Holding) -> str:
        """ticker+account가 같은 행이 있으면 업데이트, 없으면 삽입. 'updated' 또는 'inserted' 반환."""
        raise NotImplementedError

    def delete_holding(self, ticker: str, account: str = "") -> bool:
        """ticker(+account) 일치하는 행 삭제. account 생략 시 ticker 일치 전체 삭제. 삭제 성공 여부 반환."""
        raise NotImplementedError

    def upsert_watch_item(self, item: WatchItem) -> str:
        """ticker가 같은 행이 있으면 업데이트, 없으면 삽입. 'updated' 또는 'inserted' 반환."""
        raise NotImplementedError

    def init_sheet_tabs(self) -> None:
        """4개 탭(보유현황·관심_구름신호·설정·알림이력)이 없으면 생성하고 헤더·기본값을 채운다."""
        raise NotImplementedError


class LocalCsvStore(PortfolioStore):
    """로컬 CSV 디렉터리 기반 저장소 (드라이런·테스트용)."""

    def __init__(self, directory: str | Path) -> None:
        self.dir = Path(directory)

    def _read_csv(self, tab_name: str) -> list[dict[str, object]]:
        path = self.dir / f"{tab_name}.csv"
        if not path.exists():
            return []
        with path.open("r", encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))

    def load_holdings(self) -> list[Holding]:
        return _rows_to_holdings(self._read_csv(TAB_HOLDINGS))

    def load_watchlist(self) -> list[WatchItem]:
        return _rows_to_watchlist(self._read_csv(TAB_WATCHLIST))

    def load_config(self) -> StrategyConfig:
        return _rows_to_config(self._read_csv(TAB_CONFIG))

    def load_alert_history(self) -> list[AlertRecord]:
        return _rows_to_alerts(self._read_csv(TAB_ALERTS))

    def append_alerts(self, records: Iterable[AlertRecord]) -> None:
        records_list = list(records)
        if not records_list:
            return
        path = self.dir / f"{TAB_ALERTS}.csv"
        exists = path.exists() and path.stat().st_size > 0
        with path.open("a", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            if not exists:
                writer.writerow(ALERTS_HEADERS)
            for rec in records_list:
                writer.writerow([rec.timestamp_iso, rec.ticker, rec.signal_type, rec.price, rec.detail])

    def _write_csv(self, tab_name: str, headers: list[str], rows: list[dict[str, object]]) -> None:
        path = self.dir / f"{tab_name}.csv"
        with path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=headers, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)

    def upsert_holding(self, holding: Holding) -> str:
        rows = self._read_csv(TAB_HOLDINGS)
        new_row = _holding_to_row(holding)
        for i, row in enumerate(rows):
            if (str(row.get("티커", "")).strip() == holding.ticker
                    and str(row.get("비고", "")).strip() == holding.account):
                rows[i] = new_row
                self._write_csv(TAB_HOLDINGS, HOLDINGS_HEADERS, rows)
                return "updated"
        rows.append(new_row)
        self._write_csv(TAB_HOLDINGS, HOLDINGS_HEADERS, rows)
        return "inserted"

    def delete_holding(self, ticker: str, account: str = "") -> bool:
        rows = self._read_csv(TAB_HOLDINGS)
        new_rows = [
            r for r in rows
            if not (
                str(r.get("티커", "")).strip() == ticker
                and (not account or str(r.get("비고", "")).strip() == account)
            )
        ]
        if len(new_rows) == len(rows):
            return False
        self._write_csv(TAB_HOLDINGS, HOLDINGS_HEADERS, new_rows)
        return True

    def upsert_watch_item(self, item: WatchItem) -> str:
        rows = self._read_csv(TAB_WATCHLIST)
        new_row = _watch_item_to_row(item)
        for i, row in enumerate(rows):
            if str(row.get("티커", "")).strip() == item.ticker:
                rows[i] = new_row
                self._write_csv(TAB_WATCHLIST, WATCHLIST_HEADERS, rows)
                return "updated"
        rows.append(new_row)
        self._write_csv(TAB_WATCHLIST, WATCHLIST_HEADERS, rows)
        return "inserted"

    def init_sheet_tabs(self) -> None:
        for tab_name, headers, defaults in [
            (TAB_HOLDINGS, HOLDINGS_HEADERS, []),
            (TAB_WATCHLIST, WATCHLIST_HEADERS, []),
            (TAB_ALERTS, ALERTS_HEADERS, []),
            (TAB_CONFIG, CONFIG_HEADERS, CONFIG_DEFAULTS),
        ]:
            path = self.dir / f"{tab_name}.csv"
            if not path.exists():
                self._write_csv(tab_name, headers, defaults)


class GoogleSheetsStore(PortfolioStore):
    """Google Sheets API (gspread + Service Account) 저장소."""

    def __init__(
        self,
        sheet_id: str,
        service_account_file: Optional[str] = None,
        service_account_json: Optional[str] = None,
    ) -> None:
        import gspread
        from google.oauth2.service_account import Credentials

        scopes = [
            "https://www.googleapis.com/auth/spreadsheets",
            "https://www.googleapis.com/auth/drive.readonly",
        ]
        if service_account_json:
            info = json.loads(service_account_json)
            creds = Credentials.from_service_account_info(info, scopes=scopes)
        elif service_account_file:
            creds = Credentials.from_service_account_file(service_account_file, scopes=scopes)
        else:
            raise ValueError("GOOGLE_SERVICE_ACCOUNT_JSON 또는 GOOGLE_SERVICE_ACCOUNT_FILE 중 하나가 필요합니다.")

        client = gspread.authorize(creds)
        self._spreadsheet = client.open_by_key(sheet_id)

    def _get_records(self, tab_name: str, optional: bool = False) -> list[dict[str, object]]:
        import gspread

        try:
            ws = self._spreadsheet.worksheet(tab_name)
        except gspread.WorksheetNotFound:
            if optional:
                return []
            raise
        return ws.get_all_records()

    def load_holdings(self) -> list[Holding]:
        return _rows_to_holdings(self._get_records(TAB_HOLDINGS))

    def load_watchlist(self) -> list[WatchItem]:
        return _rows_to_watchlist(self._get_records(TAB_WATCHLIST, optional=True))

    def load_config(self) -> StrategyConfig:
        return _rows_to_config(self._get_records(TAB_CONFIG, optional=True))

    def load_alert_history(self) -> list[AlertRecord]:
        return _rows_to_alerts(self._get_records(TAB_ALERTS, optional=True))

    def append_alerts(self, records: Iterable[AlertRecord]) -> None:
        import gspread

        records_list = list(records)
        if not records_list:
            return
        try:
            ws = self._spreadsheet.worksheet(TAB_ALERTS)
        except gspread.WorksheetNotFound:
            ws = self._spreadsheet.add_worksheet(title=TAB_ALERTS, rows=500, cols=len(ALERTS_HEADERS))
            ws.append_row(ALERTS_HEADERS)

        rows = [
            [rec.timestamp_iso, rec.ticker, rec.signal_type, rec.price, rec.detail]
            for rec in records_list
        ]
        ws.append_rows(rows, value_input_option="USER_ENTERED")

    def _get_or_create_worksheet(self, tab_name: str, headers: list[str], rows: int = 200) -> object:
        import gspread

        try:
            return self._spreadsheet.worksheet(tab_name)
        except gspread.WorksheetNotFound:
            ws = self._spreadsheet.add_worksheet(title=tab_name, rows=rows, cols=len(headers))
            ws.append_row(headers)
            return ws

    def upsert_holding(self, holding: Holding) -> str:
        ws = self._get_or_create_worksheet(TAB_HOLDINGS, HOLDINGS_HEADERS, rows=500)
        records = ws.get_all_records()
        new_row = _holding_to_row(holding)
        row_values = [new_row[h] for h in HOLDINGS_HEADERS]
        end_col = chr(64 + len(HOLDINGS_HEADERS))
        for i, rec in enumerate(records, start=2):
            if (str(rec.get("티커", "")).strip() == holding.ticker
                    and str(rec.get("비고", "")).strip() == holding.account):
                ws.update(f"A{i}:{end_col}{i}", [row_values], value_input_option="USER_ENTERED")
                return "updated"
        ws.append_row(row_values, value_input_option="USER_ENTERED")
        return "inserted"

    def delete_holding(self, ticker: str, account: str = "") -> bool:
        import gspread

        try:
            ws = self._spreadsheet.worksheet(TAB_HOLDINGS)
        except gspread.WorksheetNotFound:
            return False
        records = ws.get_all_records()
        # 뒤에서 앞으로 순회해야 행 번호가 흔들리지 않음
        deleted = False
        for i in range(len(records) - 1, -1, -1):
            rec = records[i]
            if str(rec.get("티커", "")).strip() == ticker and (
                not account or str(rec.get("비고", "")).strip() == account
            ):
                ws.delete_rows(i + 2)  # 헤더 행(1) + 0-indexed offset
                deleted = True
        return deleted

    def upsert_watch_item(self, item: WatchItem) -> str:
        ws = self._get_or_create_worksheet(TAB_WATCHLIST, WATCHLIST_HEADERS, rows=200)
        records = ws.get_all_records()
        new_row = _watch_item_to_row(item)
        row_values = [new_row[h] for h in WATCHLIST_HEADERS]
        end_col = chr(64 + len(WATCHLIST_HEADERS))
        for i, rec in enumerate(records, start=2):
            if str(rec.get("티커", "")).strip() == item.ticker:
                ws.update(f"A{i}:{end_col}{i}", [row_values], value_input_option="USER_ENTERED")
                return "updated"
        ws.append_row(row_values, value_input_option="USER_ENTERED")
        return "inserted"

    def init_sheet_tabs(self) -> None:
        for tab_name, headers, row_count in [
            (TAB_HOLDINGS, HOLDINGS_HEADERS, 500),
            (TAB_WATCHLIST, WATCHLIST_HEADERS, 200),
            (TAB_ALERTS, ALERTS_HEADERS, 1000),
            (TAB_CONFIG, CONFIG_HEADERS, 20),
        ]:
            ws = self._get_or_create_worksheet(tab_name, headers, rows=row_count)
            # 설정 탭만 기본값이 비어 있을 때 채움
            if tab_name == TAB_CONFIG and not ws.get_all_records():
                for row in CONFIG_DEFAULTS:
                    ws.append_row([row["항목"], row["값"], row["설명"]])


def create_store_from_env() -> PortfolioStore:
    """환경변수 기준으로 LocalCsvStore 또는 GoogleSheetsStore 생성."""
    local_dir = os.getenv("LOCAL_TEMPLATE_DIR", "").strip()
    if local_dir:
        return LocalCsvStore(local_dir)

    sheet_id = os.getenv("GOOGLE_SHEET_ID", "").strip()
    if not sheet_id:
        raise ValueError("GOOGLE_SHEET_ID 또는 LOCAL_TEMPLATE_DIR 환경변수를 설정해 주세요.")

    sa_json = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip() or None
    sa_file = os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE", "").strip() or None
    return GoogleSheetsStore(sheet_id=sheet_id, service_account_file=sa_file, service_account_json=sa_json)
