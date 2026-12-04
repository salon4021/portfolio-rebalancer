# -*- coding: utf-8 -*-
"""포트폴리오 평가·TAA·리밸런싱·손절·구름신호 단위 테스트 및 수치 교차검증."""
from __future__ import annotations

import datetime
import math
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from src.models import AlertRecord, Holding, StrategyConfig, WatchItem
from src.notifier import format_cloud_signal_alert, format_stop_loss_alert, format_weekly_report
from src.portfolio import evaluate_portfolio
from src.sheets_client import LocalCsvStore
from src.signals import evaluate_cloud_signal, is_in_cooldown
from src.taa_regime import MarketIndicators, score_market_regime


class TestTaaRegime(unittest.TestCase):
    def test_bull_neutral_bear_and_missing_data(self) -> None:
        bull = score_market_regime(
            MarketIndicators(True, True, True, True, 13.5, 0.2, 5.0)
        )
        self.assertTrue(bull.data_sufficient)
        self.assertEqual(bull.score, 100)
        self.assertEqual(bull.recommended_invest_pct, 70.0)

        neutral = score_market_regime(
            MarketIndicators(True, False, True, False, 19.0, 2.0, 25.0)
        )
        self.assertTrue(neutral.data_sufficient)
        self.assertEqual(neutral.recommended_invest_pct, 50.0)

        bear = score_market_regime(
            MarketIndicators(False, False, False, False, 32.0, 4.5, 50.0)
        )
        self.assertTrue(bear.data_sufficient)
        self.assertEqual(bear.score, 0)
        self.assertEqual(bear.recommended_invest_pct, 30.0)

        # 핵심 지표 2개 축 이상 결측 시 판단 보류 (가짜 중립 방지)
        missing = score_market_regime(MarketIndicators())
        self.assertFalse(missing.data_sufficient)
        self.assertEqual(missing.regime_label, "데이터부족(보류)")


class TestPortfolioEvaluation(unittest.TestCase):
    def test_stop_loss_blocks_buy_and_budget_enforced(self) -> None:
        fx = 1400.0
        holdings = [
            # 국내: 매입 10,000 * 100 = 1,000,000원, 현재 9,200 (-8% -> 기본손절 -7% 도달, 목표비중 미달이어도 매수 금지!)
            Holding("투자_국내", "국내ETF", "069500.KS", 100, 10000, "KRW", 40.0, None, "ISA"),
            # 미국: 매입 $100 * 10 = $1,000 (1,400,000원), 현재 $120 (+20%, 1,680,000원) -> 목표 2,632,000원(매수)
            Holding("투자_미국", "QQQ", "QQQ", 10, 100, "USD", 40.0, -10.0, "토스"),
            # 코인: 매입 100,000,000 * 0.01 = 1,000,000원, 현재 140,000,000 (+40%, 1,400,000원)
            Holding("투자_코인", "비트코인", "KRW-BTC", 0.01, 100_000_000, "KRW", 20.0, -12.0, "업비트"),
            # 현금: 4,000,000원 + $1,000(1,400,000원) = 5,400,000원
            Holding("현금_안전자산", "원화현금", "CASH", 1, 4_000_000, "KRW", 0.0, None, "CMA"),
            Holding("현금_안전자산", "달러현금", "CASH_USD", 1, 1000, "USD", 0.0, None, "토스"),
        ]
        prices = {
            "069500.KS": 9200.0,
            "QQQ": 120.0,
            "KRW-BTC": 140_000_000.0,
            "CASH": 4_000_000.0,
            "CASH_USD": 1000.0,
        }
        config = StrategyConfig(default_stop_loss_pct=-7.0, ratio_mode="AUTO_TAA", rebalance_min_diff_pct=2.0)
        regime = score_market_regime(MarketIndicators(True, True, True, True, 14.0, 0.0, 0.0))

        report = evaluate_portfolio(holdings, prices, fx, config, regime, as_of_date="2026-12-04")

        self.assertEqual(report.rebalance_suspended_reason, "")
        self.assertAlmostEqual(report.invest_asset_krw, 4_000_000.0, places=4)
        self.assertAlmostEqual(report.cash_asset_krw, 5_400_000.0, places=4)
        self.assertAlmostEqual(report.total_asset_krw, 9_400_000.0, places=4)
        self.assertAlmostEqual(report.actual_invest_ratio_pct + report.actual_cash_ratio_pct, 100.0, places=6)

        # 핵심 검증 1: 손절 도달 종목은 목표비중 미달이어도 '매수'가 아니라 '손절검토'
        kr = next(e for e in report.holdings if e.holding.ticker == "069500.KS")
        self.assertTrue(kr.is_stop_loss_triggered)
        self.assertEqual(kr.action, "손절검토")
        self.assertEqual(kr.suggested_qty, -100.0)

        # 핵심 검증 2: QQQ는 정상 매수 제안, 수량은 내림(floor) 처리
        qqq = next(e for e in report.holdings if e.holding.ticker == "QQQ")
        self.assertEqual(qqq.action, "매수")
        expected_qqq_qty = math.trunc((2_632_000.0 - 1_680_000.0) / (120.0 * fx))
        self.assertEqual(qqq.suggested_qty, float(expected_qqq_qty))

        txt = format_weekly_report(report)
        self.assertIn("손절검토(매수금지", txt)
        sl_txt = format_stop_loss_alert([kr], "2026-12-04")
        self.assertIn("국내ETF", sl_txt)

    def test_missing_price_or_regime_suspends_rebalance(self) -> None:
        holdings = [
            Holding("투자_국내", "국내ETF", "069500.KS", 100, 10000, "KRW", 50.0, None, "ISA"),
            Holding("투자_미국", "QQQ", "QQQ", 10, 100, "USD", 50.0, None, "토스"),
            Holding("현금_안전자산", "원화현금", "CASH", 1, 5_000_000, "KRW", 0.0, None, "CMA"),
        ]
        config = StrategyConfig(ratio_mode="AUTO_TAA", rebalance_min_diff_pct=1.0)
        good_regime = score_market_regime(MarketIndicators(True, True, True, True, 14.0, 0.0, 0.0))

        # 시세 1개 누락 시 리밸런싱 보류
        rep_missing_px = evaluate_portfolio(
            holdings, {"069500.KS": 11000.0, "QQQ": None, "CASH": 5_000_000.0}, 1400.0, config, good_regime
        )
        self.assertIn("시세 누락", rep_missing_px.rebalance_suspended_reason)
        kr = next(e for e in rep_missing_px.holdings if e.holding.ticker == "069500.KS")
        self.assertEqual(kr.action, "보류")

        # 시장 국면 지표 누락 시 리밸런싱 보류
        bad_regime = score_market_regime(MarketIndicators())
        rep_missing_reg = evaluate_portfolio(
            holdings, {"069500.KS": 11000.0, "QQQ": 110.0, "CASH": 5_000_000.0}, 1400.0, config, bad_regime
        )
        self.assertIn("시장국면 지표 부족", rep_missing_reg.rebalance_suspended_reason)


class TestCloudSignalAndCooldown(unittest.TestCase):
    def _make_base_df(self, n: int = 100) -> pd.DataFrame:
        dates = pd.date_range("2026-01-01", periods=n, freq="D")
        close = np.full(n, 100.0)
        return pd.DataFrame(
            {
                "Open": close.copy(),
                "High": close + 2.0,
                "Low": close - 2.0,
                "Close": close.copy(),
                "Volume": np.full(n, 1000.0),
            },
            index=dates,
        )

    def test_cloud_breakout_requires_volume(self) -> None:
        df = self._make_base_df()
        df.iloc[-2, df.columns.get_loc("Close")] = 99.0
        df.iloc[-1, df.columns.get_loc("Close")] = 120.0
        df.iloc[-1, df.columns.get_loc("High")] = 122.0
        df.iloc[-1, df.columns.get_loc("Low")] = 118.0
        item = WatchItem("투자_미국", "SCHD", "SCHD", 10.0, True)

        # 거래량 미달(1.0x < 1.2x) -> 신호 차단
        res_low_vol = evaluate_cloud_signal(item, df, 1400.0, 50_000_000.0, 10_000_000.0)
        assert res_low_vol is not None
        self.assertFalse(res_low_vol.triggered)

        # 거래량 충족(1.5x >= 1.2x) -> 구름 돌파 인정
        df.iloc[-1, df.columns.get_loc("Volume")] = 1500.0
        res_ok = evaluate_cloud_signal(item, df, 1400.0, 50_000_000.0, 10_000_000.0)
        assert res_ok is not None
        self.assertTrue(res_ok.triggered)
        self.assertEqual(res_ok.signal_kind, "CLOUD_BREAKOUT")
        self.assertEqual(res_ok.suggested_buy_qty, 29.0)
        self.assertIn("SCHD", format_cloud_signal_alert([res_ok], "2026-12-04"))

    def test_cloud_support_atr_bounds(self) -> None:
        # 구름 상단 = 100.0, ATR14 = 4.0 -> 지지 허용 저가 범위 [98.0, 101.0]
        df = self._make_base_df()
        df.iloc[-2, df.columns.get_loc("Close")] = 103.0
        df.iloc[-1, df.columns.get_loc("Close")] = 104.0
        df.iloc[-1, df.columns.get_loc("High")] = 105.0
        df.iloc[-1, df.columns.get_loc("Volume")] = 1500.0
        item = WatchItem("투자_국내", "KODEX 200", "069500.KS", 10.0, True)

        # 급락 이탈(저가 85.0 < 98.0) -> 지지 반등 차단
        df.iloc[-1, df.columns.get_loc("Low")] = 85.0
        res_crash = evaluate_cloud_signal(item, df, 1400.0, 50_000_000.0, 10_000_000.0)
        assert res_crash is not None
        self.assertFalse(res_crash.triggered)

        # 정상 지지 터치(저가 99.5 ∈ [98.0, 101.0]) -> 지지 반등 인정
        df.iloc[-1, df.columns.get_loc("Low")] = 99.5
        res_sup = evaluate_cloud_signal(item, df, 1400.0, 50_000_000.0, 10_000_000.0)
        assert res_sup is not None
        self.assertTrue(res_sup.triggered)
        self.assertEqual(res_sup.signal_kind, "CLOUD_SUPPORT")

    def test_cooldown(self) -> None:
        now = datetime.datetime(2026, 12, 4, 12, 0, tzinfo=datetime.timezone.utc)
        hist = [
            AlertRecord(
                timestamp_iso=(now - datetime.timedelta(hours=5)).isoformat(),
                ticker="SCHD",
                signal_type="CLOUD_BUY",
                price=120.0,
            )
        ]
        self.assertTrue(is_in_cooldown("SCHD", "CLOUD_BUY", hist, cooldown_hours=12.0, now=now))
        self.assertFalse(is_in_cooldown("SCHD", "CLOUD_BUY", hist, cooldown_hours=4.0, now=now))


class TestLocalCsvTemplates(unittest.TestCase):
    def test_templates_load(self) -> None:
        tpl_dir = Path(__file__).resolve().parent.parent / "templates"
        store = LocalCsvStore(tpl_dir)
        self.assertGreaterEqual(len(store.load_holdings()), 5)
        self.assertGreaterEqual(len(store.load_watchlist()), 2)
        cfg = store.load_config()
        self.assertEqual(cfg.default_stop_loss_pct, -7.0)
        self.assertEqual(cfg.ratio_mode, "AUTO_TAA")


if __name__ == "__main__":
    unittest.main()
