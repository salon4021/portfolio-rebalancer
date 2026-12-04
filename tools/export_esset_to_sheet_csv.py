# -*- coding: utf-8 -*-
"""기존 Documents/esset/portfolio.json을 구글 시트 '보유현황' 탭 CSV로 변환하는 읽기전용 헬퍼."""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

DEFAULT_ESSET_JSON = Path(r"C:\Users\PC\Documents\esset\portfolio.json")
DEFAULT_OUT_CSV = Path(__file__).resolve().parent.parent / "esset_export_보유현황.csv"


def infer_category(account: str, currency: str, ticker: str) -> str:
    acc = account.strip()
    cur = currency.strip().upper()
    tk = ticker.strip().upper()
    if acc == "업비트" or tk.startswith("KRW-"):
        return "투자_코인"
    if cur == "USD":
        return "투자_미국"
    return "투자_국내"


def convert_esset_json(src_path: Path, out_csv: Path) -> int:
    with src_path.open("r", encoding="utf-8") as f:
        data = json.load(f)

    holdings = data.get("holdings", [])
    n = len(holdings)
    even_weight = round(100.0 / n, 2) if n > 0 else 0.0

    headers = [
        "자산구분", "종목명", "티커", "보유수량", "평균매입가",
        "통화", "투자내_목표비중(%)", "개별손절선(%)", "비고",
    ]
    with out_csv.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        for h in holdings:
            ticker = str(h.get("ticker", "")).strip()
            currency = str(h.get("currency", "KRW")).strip().upper()
            account = str(h.get("account", "")).strip()
            category = infer_category(account, currency, ticker)
            # esset의 cost_krw는 원화 평단 기준이므로 통화가 KRW면 그대로 기록,
            # USD 종목은 사용자가 시트에서 USD 평단으로 수정하거나 KRW 기준 확인 필요
            avg_price = h.get("cost_usd") if (currency == "USD" and h.get("cost_usd")) else h.get("cost_krw", 0)
            out_currency = "USD" if (currency == "USD" and h.get("cost_usd")) else "KRW"
            writer.writerow([
                category,
                h.get("name", ticker),
                ticker,
                h.get("shares", 0),
                avg_price,
                out_currency,
                even_weight,
                "",
                account,
            ])
    return n


if __name__ == "__main__":
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_ESSET_JSON
    dst = Path(sys.argv[2]) if len(sys.argv) > 2 else DEFAULT_OUT_CSV
    if not src.exists():
        print(f"원본 파일을 찾을 수 없습니다: {src}")
        sys.exit(1)
    count = convert_esset_json(src, dst)
    print(f"변환 완료: {count}개 종목 -> {dst}")
    print("※ 현금/안전자산 행과 목표비중(%)을 시트에서 추가·조정해 주세요.")
