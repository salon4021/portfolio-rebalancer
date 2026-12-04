# -*- coding: utf-8 -*-
"""LocalCsvStore 의 upsert/delete/init 메서드 단위 테스트."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from src.models import Holding, WatchItem
from src.sheets_client import (
    CONFIG_DEFAULTS,
    TAB_ALERTS,
    TAB_CONFIG,
    TAB_HOLDINGS,
    TAB_WATCHLIST,
    LocalCsvStore,
)


def _make_store(tmp: str) -> LocalCsvStore:
    return LocalCsvStore(tmp)


def _qqq(account: str = "토스증권") -> Holding:
    return Holding(
        category="투자_미국",
        name="QQQ",
        ticker="QQQ",
        quantity=10.0,
        avg_buy_price=480.0,
        currency="USD",
        target_invest_weight_pct=30.0,
        stop_loss_pct=-7.0,
        account=account,
    )


def _schd() -> WatchItem:
    return WatchItem(
        category="투자_미국",
        name="SCHD",
        ticker="SCHD",
        target_entry_weight_pct=10.0,
        enabled=True,
    )


class TestInitSheetTabs(unittest.TestCase):
    def test_creates_all_four_csvs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = _make_store(tmp)
            store.init_sheet_tabs()
            for tab in [TAB_HOLDINGS, TAB_WATCHLIST, TAB_CONFIG, TAB_ALERTS]:
                self.assertTrue((Path(tmp) / f"{tab}.csv").exists(), f"{tab}.csv 미생성")

    def test_config_defaults_written(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = _make_store(tmp)
            store.init_sheet_tabs()
            cfg = store.load_config()
            self.assertEqual(cfg.default_stop_loss_pct, -7.0)
            self.assertEqual(cfg.ratio_mode, "AUTO_TAA")

    def test_idempotent_does_not_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = _make_store(tmp)
            store.init_sheet_tabs()
            # QQQ 추가 후 재init → 기존 파일 보존
            store.upsert_holding(_qqq())
            store.init_sheet_tabs()
            self.assertEqual(len(store.load_holdings()), 1)

    def test_config_rows_match_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = _make_store(tmp)
            store.init_sheet_tabs()
            rows = store._read_csv(TAB_CONFIG)
            keys = {r["항목"] for r in rows}
            for d in CONFIG_DEFAULTS:
                self.assertIn(d["항목"], keys)


class TestUpsertHolding(unittest.TestCase):
    def test_insert_new_holding(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = _make_store(tmp)
            result = store.upsert_holding(_qqq())
            self.assertEqual(result, "inserted")
            holdings = store.load_holdings()
            self.assertEqual(len(holdings), 1)
            self.assertEqual(holdings[0].ticker, "QQQ")

    def test_update_existing_holding(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = _make_store(tmp)
            store.upsert_holding(_qqq())
            updated = Holding(
                category="투자_미국",
                name="QQQ",
                ticker="QQQ",
                quantity=20.0,       # 수량 변경
                avg_buy_price=500.0,  # 매입가 변경
                currency="USD",
                target_invest_weight_pct=35.0,
                stop_loss_pct=-8.0,
                account="토스증권",
            )
            result = store.upsert_holding(updated)
            self.assertEqual(result, "updated")
            holdings = store.load_holdings()
            self.assertEqual(len(holdings), 1)
            self.assertAlmostEqual(holdings[0].quantity, 20.0)
            self.assertAlmostEqual(holdings[0].avg_buy_price, 500.0)

    def test_different_account_inserts_separate_row(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = _make_store(tmp)
            store.upsert_holding(_qqq("토스증권"))
            store.upsert_holding(_qqq("키움증권"))
            self.assertEqual(len(store.load_holdings()), 2)

    def test_ticker_case_sensitive_match(self) -> None:
        """ticker 대소문자 그대로 저장·조회."""
        with tempfile.TemporaryDirectory() as tmp:
            store = _make_store(tmp)
            store.upsert_holding(_qqq())
            # 소문자 티커는 별도 행으로 처리됨
            lower = Holding(
                category="투자_미국", name="qqq", ticker="qqq",
                quantity=1.0, avg_buy_price=480.0,
                currency="USD", account="토스증권",
            )
            result = store.upsert_holding(lower)
            self.assertEqual(result, "inserted")
            self.assertEqual(len(store.load_holdings()), 2)

    def test_cash_holding_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = _make_store(tmp)
            cash = Holding(
                category="현금_안전자산",
                name="원화현금",
                ticker="CASH",
                quantity=1.0,
                avg_buy_price=20_000_000.0,
                currency="KRW",
                account="CMA",
            )
            store.upsert_holding(cash)
            loaded = store.load_holdings()[0]
            self.assertEqual(loaded.ticker, "CASH")
            self.assertAlmostEqual(loaded.avg_buy_price, 20_000_000.0)


class TestDeleteHolding(unittest.TestCase):
    def test_delete_by_ticker_and_account(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = _make_store(tmp)
            store.upsert_holding(_qqq("토스증권"))
            store.upsert_holding(_qqq("키움증권"))
            deleted = store.delete_holding("QQQ", "토스증권")
            self.assertTrue(deleted)
            holdings = store.load_holdings()
            self.assertEqual(len(holdings), 1)
            self.assertEqual(holdings[0].account, "키움증권")

    def test_delete_all_by_ticker(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = _make_store(tmp)
            store.upsert_holding(_qqq("토스증권"))
            store.upsert_holding(_qqq("키움증권"))
            deleted = store.delete_holding("QQQ")  # account 생략
            self.assertTrue(deleted)
            self.assertEqual(len(store.load_holdings()), 0)

    def test_delete_nonexistent_returns_false(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = _make_store(tmp)
            self.assertFalse(store.delete_holding("NONEXISTENT"))

    def test_delete_does_not_affect_other_tickers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = _make_store(tmp)
            store.upsert_holding(_qqq())
            other = Holding(
                category="투자_미국", name="SPY", ticker="SPY",
                quantity=5.0, avg_buy_price=550.0,
                currency="USD", account="토스증권",
            )
            store.upsert_holding(other)
            store.delete_holding("QQQ")
            holdings = store.load_holdings()
            self.assertEqual(len(holdings), 1)
            self.assertEqual(holdings[0].ticker, "SPY")


class TestUpsertWatchItem(unittest.TestCase):
    def test_insert_new_watch_item(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = _make_store(tmp)
            result = store.upsert_watch_item(_schd())
            self.assertEqual(result, "inserted")
            watchlist = store.load_watchlist()
            self.assertEqual(len(watchlist), 1)
            self.assertEqual(watchlist[0].ticker, "SCHD")

    def test_update_existing_watch_item(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = _make_store(tmp)
            store.upsert_watch_item(_schd())
            updated = WatchItem(
                category="투자_미국",
                name="SCHD",
                ticker="SCHD",
                target_entry_weight_pct=15.0,  # 비중 변경
                enabled=False,
            )
            result = store.upsert_watch_item(updated)
            self.assertEqual(result, "updated")
            watchlist = store.load_watchlist()
            self.assertEqual(len(watchlist), 1)
            self.assertAlmostEqual(watchlist[0].target_entry_weight_pct, 15.0)
            self.assertFalse(watchlist[0].enabled)

    def test_different_tickers_are_separate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = _make_store(tmp)
            store.upsert_watch_item(_schd())
            voo = WatchItem(
                category="투자_미국", name="VOO", ticker="VOO",
                target_entry_weight_pct=8.0, enabled=True,
            )
            store.upsert_watch_item(voo)
            self.assertEqual(len(store.load_watchlist()), 2)

    def test_enabled_flag_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = _make_store(tmp)
            item_on = WatchItem(
                category="투자_미국", name="SCHD", ticker="SCHD",
                target_entry_weight_pct=10.0, enabled=True,
            )
            store.upsert_watch_item(item_on)
            self.assertTrue(store.load_watchlist()[0].enabled)

            item_off = WatchItem(
                category="투자_미국", name="SCHD", ticker="SCHD",
                target_entry_weight_pct=10.0, enabled=False,
            )
            store.upsert_watch_item(item_off)
            self.assertFalse(store.load_watchlist()[0].enabled)


if __name__ == "__main__":
    unittest.main()
