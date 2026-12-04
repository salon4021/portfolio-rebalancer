# -*- coding: utf-8 -*-
"""통합 포트폴리오 리밸런싱 · 손절 · 구름신호 텔레그램 알림 CLI 진입점."""
from __future__ import annotations

import argparse
import datetime
import sys

from dotenv import load_dotenv

from src.market_data import fetch_daily_ohlcv, fetch_prices_for_holdings, get_usd_krw_rate
from src.models import AlertRecord, CloudSignalResult
from src.notifier import (
    format_cloud_signal_alert,
    format_stop_loss_alert,
    format_weekly_report,
    send_telegram_message,
)
from src.portfolio import evaluate_portfolio
from src.sheets_client import create_store_from_env
from src.signals import evaluate_cloud_signal, is_in_cooldown
from src.taa_regime import assess_current_regime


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


def run_monitor(dry_run: bool = False) -> None:
    store = create_store_from_env()
    holdings = store.load_holdings()
    watchlist = [w for w in store.load_watchlist() if w.enabled]
    config = store.load_config()
    history = store.load_alert_history()

    now_utc = datetime.datetime.now(datetime.timezone.utc)
    today_str = now_utc.astimezone(datetime.timezone(datetime.timedelta(hours=9))).strftime("%Y-%m-%d %H:%M KST")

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

    # 2) 구름신호 매수 감시
    target_invest_total_krw = report.total_asset_krw * (report.applied_invest_ratio_pct / 100.0)
    triggered_clouds: list[CloudSignalResult] = []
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
    parser.add_argument("--mode", choices=["weekly", "monitor"], required=True, help="실행 모드")
    parser.add_argument("--dry-run", action="store_true", help="텔레그램 미발송, 콘솔 출력만 수행")
    args = parser.parse_args()

    if args.mode == "weekly":
        run_weekly(dry_run=args.dry_run)
    else:
        run_monitor(dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
