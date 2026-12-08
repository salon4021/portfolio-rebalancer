# -*- coding: utf-8 -*-
"""통합 포트폴리오 리밸런싱 · 손절 · 구름신호 텔레그램 알림 CLI 진입점."""
from __future__ import annotations

import argparse
import datetime
import sys
from typing import Optional

from dotenv import load_dotenv

from src.market_data import fetch_daily_ohlcv, fetch_prices_for_holdings, get_usd_krw_rate
from src.models import AlertRecord, CloudSignalResult
from src.notifier import (
    format_cloud_signal_alert,
    format_stop_loss_alert,
    format_sunday_issues_summary,
    format_weekly_report,
    send_telegram_message,
)
from src.portfolio import evaluate_portfolio
from src.sheets_client import create_store_from_env
from src.signals import FutureCloudScanResult, evaluate_cloud_signal, evaluate_future_cloud_dip, is_in_cooldown
from src.taa_regime import assess_current_regime

KST = datetime.timezone(datetime.timedelta(hours=9))


def is_kst_weekend(now_utc: Optional[datetime.datetime] = None) -> bool:
    """KST 기준 토요일(5) 또는 일요일(6) 여부 반환."""
    ref = now_utc or datetime.datetime.now(datetime.timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=datetime.timezone.utc)
    return ref.astimezone(KST).weekday() >= 5


def filter_recent_alerts(
    history: list[AlertRecord],
    days: int = 7,
    now_utc: Optional[datetime.datetime] = None,
) -> list[AlertRecord]:
    """최근 N일 이내 발송된 알림 이력만 필터링."""
    ref = now_utc or datetime.datetime.now(datetime.timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=datetime.timezone.utc)
    cutoff = ref - datetime.timedelta(days=days)
    recent: list[AlertRecord] = []
    for rec in history:
        try:
            ts = datetime.datetime.fromisoformat(rec.timestamp_iso)
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=datetime.timezone.utc)
            if ts >= cutoff:
                recent.append(rec)
        except ValueError:
            continue
    return recent


def run_weekly(dry_run: bool = False) -> None:
    store = create_store_from_env()
    holdings = store.load_holdings()
    config = store.load_config()

    fx_rate = get_usd_krw_rate()
    prices = fetch_prices_for_holdings(holdings)
    regime = assess_current_regime()

    report = evaluate_portfolio(
        holdings=holdings,
        prices_native=prices,
        exchange_rate_krw=fx_rate,
        config=config,
        regime=regime,
    )
    msg = format_weekly_report(report)
    send_telegram_message(msg, dry_run=dry_run)


def run_sunday_summary(dry_run: bool = False) -> None:
    """매주 일요일 20:00 KST 종합 이슈 압축 브리핑 발송."""
    store = create_store_from_env()
    holdings = store.load_holdings()
    watchlist = [w for w in store.load_watchlist() if w.enabled]
    config = store.load_config()
    history = store.load_alert_history()

    now_utc = datetime.datetime.now(datetime.timezone.utc)
    as_of_kst = now_utc.astimezone(KST).strftime("%Y-%m-%d %H:%M KST")

    fx_rate = get_usd_krw_rate()
    prices = fetch_prices_for_holdings(holdings)
    regime = assess_current_regime()

    report = evaluate_portfolio(
        holdings=holdings,
        prices_native=prices,
        exchange_rate_krw=fx_rate,
        config=config,
        regime=regime,
    )

    cloud_scans: list[FutureCloudScanResult] = []
    for item in watchlist:
        ohlcv = fetch_daily_ohlcv(item.ticker, item.category, period_days=160)
        res = evaluate_future_cloud_dip(item, ohlcv)
        if res is not None:
            cloud_scans.append(res)

    recent_alerts = filter_recent_alerts(history, days=7, now_utc=now_utc)
    msg = format_sunday_issues_summary(
        report=report,
        cloud_scans=cloud_scans,
        recent_alerts=recent_alerts,
        as_of_kst=as_of_kst,
    )
    send_telegram_message(msg, dry_run=dry_run)


def run_monitor(dry_run: bool = False, force: bool = False, include_cloud: bool = False) -> None:
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    today_str = now_utc.astimezone(KST).strftime("%Y-%m-%d %H:%M KST")

    # KST 기준 토·일 완전 무음 (일요일 20시 sunday-summary만 별도 발송)
    if not force and is_kst_weekend(now_utc):
        print(f"[{today_str}] 주말(토·일) 무음 정책으로 monitor 알림을 건너뜁니다.")
        return

    store = create_store_from_env()
    holdings = store.load_holdings()
    watchlist = [w for w in store.load_watchlist() if w.enabled]
    config = store.load_config()
    history = store.load_alert_history()

    fx_rate = get_usd_krw_rate()
    prices = fetch_prices_for_holdings(holdings)
    regime = assess_current_regime()

    report = evaluate_portfolio(
        holdings=holdings,
        prices_native=prices,
        exchange_rate_krw=fx_rate,
        config=config,
        regime=regime,
    )

    new_records: list[AlertRecord] = []

    # 1) 손절선 감시
    triggered_sl = [
        e
        for e in report.holdings
        if e.is_stop_loss_triggered
        and not is_in_cooldown(e.holding.ticker, "STOP_LOSS", history, config.alert_cooldown_hours, now=now_utc)
    ]
    if triggered_sl:
        msg = format_stop_loss_alert(triggered_sl, today_str)
        send_telegram_message(msg, dry_run=dry_run)
        for e in triggered_sl:
            new_records.append(
                AlertRecord(
                    timestamp_iso=now_utc.isoformat(),
                    ticker=e.holding.ticker,
                    signal_type="STOP_LOSS",
                    price=e.current_price_native or 0.0,
                    detail=f"손익률 {e.pnl_pct:+.2f}% <= 기준 {e.effective_stop_loss_pct:+.1f}%",
                )
            )

    # 2) 구름신호 매수 감시 (기본 Off: Aside B의 cloud_scan.js와 중복 발송 방지, --include-cloud 시에만 발송)
    triggered_clouds: list[CloudSignalResult] = []
    if include_cloud:
        target_invest_total_krw = report.total_asset_krw * (report.applied_invest_ratio_pct / 100.0)
        for item in watchlist:
            if is_in_cooldown(item.ticker, "CLOUD_BUY", history, config.alert_cooldown_hours, now=now_utc):
                continue
            ohlcv = fetch_daily_ohlcv(item.ticker, item.category, period_days=140)
            res = evaluate_cloud_signal(
                item=item,
                ohlcv=ohlcv,
                exchange_rate_krw=fx_rate,
                target_invest_total_krw=target_invest_total_krw,
                available_cash_krw=report.cash_asset_krw,
            )
            if res and res.triggered:
                triggered_clouds.append(res)

        if triggered_clouds:
            msg = format_cloud_signal_alert(triggered_clouds, today_str)
            send_telegram_message(msg, dry_run=dry_run)
            for s in triggered_clouds:
                new_records.append(
                    AlertRecord(
                        timestamp_iso=now_utc.isoformat(),
                        ticker=s.ticker,
                        signal_type="CLOUD_BUY",
                        price=s.current_price_native,
                        detail=s.detail,
                    )
                )

    if new_records and not dry_run:
        store.append_alerts(new_records)
    elif not triggered_sl and not triggered_clouds:
        print(f"[{today_str}] 신규 손절·구름신호 없음")


def main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="포트폴리오 리밸런싱·손절·구름신호 알림기")
    parser.add_argument(
        "--mode",
        choices=["weekly", "monitor", "sunday-summary"],
        required=True,
        help="실행 모드",
    )
    parser.add_argument("--dry-run", action="store_true", help="텔레그램 미발송, 콘솔 출력만 수행")
    parser.add_argument("--force", action="store_true", help="주말 무음 정책을 무시하고 monitor 강제 실행")
    parser.add_argument("--include-cloud", action="store_true", help="monitor 모드에서 구름신호 텔레그램 발송 포함 (기본 Off)")
    args = parser.parse_args()

    if args.mode == "weekly":
        run_weekly(dry_run=args.dry_run)
    elif args.mode == "sunday-summary":
        run_sunday_summary(dry_run=args.dry_run)
    else:
        run_monitor(dry_run=args.dry_run, force=args.force, include_cloud=args.include_cloud)
    return 0


if __name__ == "__main__":
    sys.exit(main())
