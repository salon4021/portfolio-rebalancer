#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""포트폴리오 시트 관리 CLI.

사용 예:
    python tools/manage_sheet.py init
    python tools/manage_sheet.py add-holding --category 투자_미국 --name QQQ --ticker QQQ --qty 10 --price 480 --currency USD --weight 30 --stop-loss -7 --account 토스증권
    python tools/manage_sheet.py add-cash --name 원화현금 --amount 20000000 --currency KRW --account CMA
    python tools/manage_sheet.py add-watch --category 투자_미국 --name SCHD --ticker SCHD --weight 10
    python tools/manage_sheet.py list
    python tools/manage_sheet.py delete-holding --ticker QQQ [--account 토스증권]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from src.models import Holding, WatchItem
from src.sheets_client import create_store_from_env


def cmd_init(store) -> None:
    store.init_sheet_tabs()
    print("탭 초기화 완료: 보유현황, 관심_구름신호, 설정, 알림이력")


def cmd_add_holding(store, args) -> None:
    stop_loss = None
    if args.stop_loss is not None:
        stop_loss = -abs(args.stop_loss)
    holding = Holding(
        category=args.category,
        name=args.name,
        ticker=args.ticker,
        quantity=args.qty,
        avg_buy_price=args.price,
        currency=args.currency.upper(),
        target_invest_weight_pct=args.weight,
        stop_loss_pct=stop_loss,
        account=args.account or "",
    )
    result = store.upsert_holding(holding)
    print(f"[{result}] {holding.ticker} ({holding.name}) — 계좌: {holding.account or '없음'}")


def cmd_add_cash(store, args) -> None:
    currency = args.currency.upper()
    ticker = "CASH" if currency == "KRW" else f"CASH_{currency}"
    holding = Holding(
        category="현금_안전자산",
        name=args.name,
        ticker=ticker,
        quantity=1,
        avg_buy_price=args.amount,
        currency=currency,
        target_invest_weight_pct=0.0,
        stop_loss_pct=None,
        account=args.account or "",
    )
    result = store.upsert_holding(holding)
    print(f"[{result}] 현금 {holding.name} ({currency} {args.amount:,.0f}) — 계좌: {holding.account or '없음'}")


def cmd_add_watch(store, args) -> None:
    item = WatchItem(
        category=args.category,
        name=args.name,
        ticker=args.ticker,
        target_entry_weight_pct=args.weight,
        enabled=True,
    )
    result = store.upsert_watch_item(item)
    print(f"[{result}] 관심종목 {item.ticker} ({item.name}) — 진입목표: {item.target_entry_weight_pct:.1f}%")


def cmd_list(store) -> None:
    holdings = store.load_holdings()
    print("\n=== 보유현황 ===")
    if holdings:
        fmt = "{:<16} {:<20} {:<14} {:>8} {:>14} {:<4} {:>7} {:>7}  {}"
        print(fmt.format("자산구분", "종목명", "티커", "수량", "매입가", "통화", "목표%", "손절%", "계좌"))
        print("-" * 105)
        for h in holdings:
            sl = f"{h.stop_loss_pct:.1f}" if h.stop_loss_pct is not None else "-"
            print(fmt.format(
                h.category, h.name[:19], h.ticker[:13],
                f"{h.quantity:g}", f"{h.avg_buy_price:,.2f}",
                h.currency,
                f"{h.target_invest_weight_pct:.1f}",
                sl, h.account,
            ))
    else:
        print("(없음)")

    watchlist = store.load_watchlist()
    print("\n=== 관심종목 ===")
    if watchlist:
        fmt = "{:<16} {:<20} {:<14} {:>10}  {}"
        print(fmt.format("자산구분", "종목명", "티커", "진입목표%", "활성화"))
        print("-" * 70)
        for w in watchlist:
            print(fmt.format(
                w.category, w.name[:19], w.ticker[:13],
                f"{w.target_entry_weight_pct:.1f}",
                "Y" if w.enabled else "N",
            ))
    else:
        print("(없음)")


def cmd_delete_holding(store, args) -> None:
    deleted = store.delete_holding(args.ticker, args.account or "")
    if deleted:
        acct_label = args.account or "전체"
        print(f"삭제 완료: {args.ticker} (계좌: {acct_label})")
    else:
        print(f"미발견: {args.ticker} (계좌: {args.account or '전체'})")
        sys.exit(1)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="manage_sheet",
        description="포트폴리오 시트(Google Sheets 또는 로컬 CSV) 관리 CLI",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="4개 탭 헤더 및 기본 설정 초기화")

    p_add = sub.add_parser("add-holding", help="보유종목 추가 또는 수정 (ticker+account 기준 upsert)")
    p_add.add_argument("--category", required=True,
                       choices=["투자_국내", "투자_미국", "투자_코인", "현금_안전자산"],
                       help="자산구분")
    p_add.add_argument("--name", required=True, help="종목명")
    p_add.add_argument("--ticker", required=True, help="티커 심볼")
    p_add.add_argument("--qty", type=float, required=True, help="보유수량")
    p_add.add_argument("--price", type=float, required=True, help="평균매입가")
    p_add.add_argument("--currency", default="KRW", choices=["KRW", "USD"], help="통화 (기본: KRW)")
    p_add.add_argument("--weight", type=float, default=0.0, help="투자자산 내 목표비중 %% (기본: 0)")
    p_add.add_argument("--stop-loss", type=float, default=None, dest="stop_loss",
                       help="개별손절선 %% (예: -7 또는 7, 생략 시 설정 기본값 사용)")
    p_add.add_argument("--account", default="", help="계좌/비고 (기본: 빈 문자열)")

    p_cash = sub.add_parser("add-cash", help="현금·안전자산 추가 또는 수정")
    p_cash.add_argument("--name", required=True, help="종목명 (예: 원화현금)")
    p_cash.add_argument("--amount", type=float, required=True, help="보유 금액 (1단위 기준)")
    p_cash.add_argument("--currency", default="KRW", choices=["KRW", "USD"], help="통화 (기본: KRW)")
    p_cash.add_argument("--account", default="", help="계좌명")

    p_watch = sub.add_parser("add-watch", help="관심종목 추가 또는 수정 (ticker 기준 upsert)")
    p_watch.add_argument("--category", required=True,
                         choices=["투자_국내", "투자_미국", "투자_코인"],
                         help="자산구분")
    p_watch.add_argument("--name", required=True, help="종목명")
    p_watch.add_argument("--ticker", required=True, help="티커 심볼")
    p_watch.add_argument("--weight", type=float, default=5.0, help="목표 진입비중 %% (기본: 5.0)")

    sub.add_parser("list", help="보유현황 및 관심종목 테이블 출력")

    p_del = sub.add_parser("delete-holding", help="보유종목 삭제")
    p_del.add_argument("--ticker", required=True, help="티커 심볼")
    p_del.add_argument("--account", default="",
                       help="계좌 (생략 시 ticker 일치하는 모든 행 삭제)")

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    store = create_store_from_env()

    dispatch = {
        "init": lambda: cmd_init(store),
        "add-holding": lambda: cmd_add_holding(store, args),
        "add-cash": lambda: cmd_add_cash(store, args),
        "add-watch": lambda: cmd_add_watch(store, args),
        "list": lambda: cmd_list(store),
        "delete-holding": lambda: cmd_delete_holding(store, args),
    }
    dispatch[args.command]()


if __name__ == "__main__":
    main()
