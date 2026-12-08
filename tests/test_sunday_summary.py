# -*- coding: utf-8 -*-
"""주말 무음 정책 및 일요일 20:00 종합 이슈 브리핑 단위 테스트."""
from __future__ import annotations

import datetime
import unittest

from main import filter_recent_alerts, is_kst_weekend
from src.models import AlertRecord, Holding, StrategyConfig
from src.notifier import format_sunday_issues_summary
from src.portfolio import evaluate_portfolio
from src.signals import FutureCloudScanResult
from src.taa_regime import MarketIndicators, score_market_regime


class TestWeekendSilenceAndSundaySummary(unittest.TestCase):
    def test_is_kst_weekend(self) -> None:
        # 2026-12-04 14:59 UTC = 2026-12-04 23:59 KST (금요일) -> 평일
        fri_kst = datetime.datetime(2026, 12, 4, 14, 59, tzinfo=datetime.timezone.utc)
        self.assertFalse(is_kst_weekend(fri_kst))

        # 2026-12-04 15:00 UTC = 2026-12-05 00:00 KST (토요일) -> 주말
        sat_kst = datetime.datetime(2026, 12, 4, 15, 0, tzinfo=datetime.timezone.utc)
        self.assertTrue(is_kst_weekend(sat_kst))

        # 2026-12-06 11:00 UTC = 2026-12-06 20:00 KST (일요일) -> 주말
        sun_kst = datetime.datetime(2026, 12, 6, 11, 0, tzinfo=datetime.timezone.utc)
        self.assertTrue(is_kst_weekend(sun_kst))

        # 2026-12-06 15:00 UTC = 2026-12-07 00:00 KST (월요일) -> 평일
        mon_kst = datetime.datetime(2026, 12, 6, 15, 0, tzinfo=datetime.timezone.utc)
        self.assertFalse(is_kst_weekend(mon_kst))

    def test_filter_recent_alerts(self) -> None:
        now = datetime.datetime(2026, 12, 6, 11, 0, tzinfo=datetime.timezone.utc)
        recs = [
            AlertRecord((now - datetime.timedelta(days=2)).isoformat(), "NVDA", "STOP_LOSS", 140.0),
            AlertRecord((now - datetime.timedelta(days=9)).isoformat(), "INTC", "STOP_LOSS", 50.0),
            AlertRecord((now - datetime.timedelta(hours=10)).isoformat(), "MSFT", "CLOUD_BUY", 460.0),
        ]
        recent = filter_recent_alerts(recs, days=7, now_utc=now)
        self.assertEqual([r.ticker for r in recent], ["NVDA", "MSFT"])

    def test_format_sunday_issues_summary_only_includes_issues(self) -> None:
        holdings = [
            Holding("투자_국내", "삼성전자", "005930.KS", 10, 100000, "KRW", 50.0, -7.0, "ISA"),
            Holding("투자_미국", "TSM", "TSM", 5, 100.0, "USD", 50.0, -7.0, "토스"),
            Holding("현금_안전자산", "현금", "CASH", 1, 5_000_000, "KRW", 0.0, None, "CMA"),
        ]
        # 삼성전자 -15% (손절 이슈), TSM +5% (유지, 이슈 아님)
        prices = {"005930.KS": 85000.0, "TSM": 105.0, "CASH": 5_000_000.0}
        regime = score_market_regime(MarketIndicators(True, True, True, True, 14.0, 0.0, 0.0))
        report = evaluate_portfolio(holdings, prices, 1400.0, StrategyConfig(rebalance_min_diff_pct=3.0), regime)

        clouds = [
            FutureCloudScanResult(
                ticker="MSFT", name="마이크로소프트", category="투자_미국", currency="USD",
                close=460.0, cloud_min=495.0, signal_price=470.25, gap_to_signal_pct=-2.18,
                gap_to_cloud_pct=-7.1, rsi14=29.0, bb_lower=465.0, stoch_k=12.0,
                bottom_ok=True, above_ma60=False, ma60_gap_pct=-5.0,
                below_cloud_minus5=True, oversold=True, triggered=True,
                status="🟢 매수 신호", stage="1단위 매수 조건 충족", grade="🟢 잘 통함",
                as_of_date="2026-12-06",
            ),
            FutureCloudScanResult(
                ticker="SOXX", name="SOXX", category="투자_미국", currency="USD",
                close=200.0, cloud_min=170.0, signal_price=161.5, gap_to_signal_pct=23.8,
                gap_to_cloud_pct=17.6, rsi14=58.0, bb_lower=185.0, stoch_k=70.0,
                bottom_ok=False, above_ma60=True, ma60_gap_pct=6.0,
                below_cloud_minus5=False, oversold=False, triggered=False,
                status="대기", stage="", grade="ETF·미검증",
                as_of_date="2026-12-06",
            ),
        ]

        txt = format_sunday_issues_summary(
            report=report,
            cloud_scans=clouds,
            recent_alerts=[AlertRecord("2026-12-04T04:48:00+00:00", "005930.KS", "STOP_LOSS", 85000.0)],
            as_of_kst="2026-12-06 20:00 KST",
        )
        self.assertIn("투자 브리핑 │ 주간 이슈", txt)
        self.assertIn("삼성전자", txt)
        self.assertIn("마이크로소프트", txt)
        self.assertNotIn("SOXX", txt)  # 23.8% 먼 대기 종목은 생략됨
        self.assertIn("최근 7일 알림 이력: 총 1건", txt)


if __name__ == "__main__":
    unittest.main()
