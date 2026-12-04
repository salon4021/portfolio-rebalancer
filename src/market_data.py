# -*- coding: utf-8 -*-
"""국내/미국 주식·ETF, 업비트 가상자산, USD/KRW 환율 통합 시세 수집 모듈."""
from __future__ import annotations

import datetime
import re
from typing import Optional

import pandas as pd
import requests
import yfinance as yf

from src.models import AssetCategory, Holding
from src import toss_client as _toss_mod

UPBIT_TICKER_URL = "https://api.upbit.com/v1/ticker"
UPBIT_CANDLES_DAYS_URL = "https://api.upbit.com/v1/candles/days"
HTTP_TIMEOUT = 10

# 지수·환율 심볼: 토스 현재가 덮어쓰기 제외 목록
_INDEX_SYMBOLS = {"^GSPC", "^VIX", "^KS11", "^TNX", "USDKRW=X"}


def _normalize_kr_yf_candidates(ticker: str) -> list[str]:
    """6자리 한국 종목코드(영숫자 포함, 예: 0046A0)는 .KS/.KQ 후보를 자동 생성."""
    t = ticker.strip().upper()
    if re.fullmatch(r"[0-9A-Z]{6}", t):
        return [f"{t}.KS", f"{t}.KQ"]
    return [ticker.strip()]


def _extract_kr_6digit(ticker: str) -> Optional[str]:
    m = re.match(r"^([0-9A-Z]{6})(?:\.(?:KS|KQ))?$", ticker.strip().upper())
    return m.group(1) if m else None


def get_usd_krw_rate(fallback: float = 1400.0) -> float:
    """USD/KRW 환율 조회 (토스 1순위 → Yahoo 폴백)."""
    toss = _toss_mod.get_client()
    if toss.is_configured():
        rate = toss.get_usd_krw_rate()
        if rate and rate > 0:
            return rate
    try:
        tk = yf.Ticker("USDKRW=X")
        price = getattr(tk.fast_info, "last_price", None)
        if price and price > 0:
            return float(price)
        hist = tk.history(period="5d")
        if not hist.empty:
            return float(hist["Close"].dropna().iloc[-1])
    except Exception:
        pass
    return fallback


def get_upbit_prices(markets: list[str]) -> dict[str, Optional[float]]:
    """업비트 KRW 마켓 현재가 일괄 조회."""
    clean = [m.strip().upper() for m in markets if m.strip()]
    if not clean:
        return {}
    result: dict[str, Optional[float]] = {m: None for m in clean}
    try:
        resp = requests.get(
            UPBIT_TICKER_URL,
            params={"markets": ",".join(clean)},
            timeout=HTTP_TIMEOUT,
        )
        resp.raise_for_status()
        for item in resp.json():
            market = str(item.get("market", "")).upper()
            trade_price = item.get("trade_price")
            if market in result and trade_price is not None:
                result[market] = float(trade_price)
    except Exception:
        pass
    return result


def get_upbit_daily_ohlcv(market: str, count: int = 200) -> pd.DataFrame:
    """업비트 일봉 OHLCV 조회 (오래된 날짜 → 최신 날짜 정렬)."""
    try:
        resp = requests.get(
            UPBIT_CANDLES_DAYS_URL,
            params={"market": market.strip().upper(), "count": min(count, 200)},
            timeout=HTTP_TIMEOUT,
        )
        resp.raise_for_status()
        data = resp.json()
        if not data:
            return pd.DataFrame()
        df = pd.DataFrame(data)
        df = df.rename(
            columns={
                "candle_date_time_kst": "Date",
                "opening_price": "Open",
                "high_price": "High",
                "low_price": "Low",
                "trade_price": "Close",
                "candle_acc_trade_volume": "Volume",
            }
        )
        df["Date"] = pd.to_datetime(df["Date"])
        df = df.sort_values("Date").set_index("Date")
        return df[["Open", "High", "Low", "Close", "Volume"]].astype(float)
    except Exception:
        return pd.DataFrame()


def _get_yf_price(ticker: str) -> Optional[float]:
    try:
        tk = yf.Ticker(ticker)
        price = getattr(tk.fast_info, "last_price", None)
        if price and price > 0:
            return float(price)
        hist = tk.history(period="5d")
        if not hist.empty:
            val = hist["Close"].dropna().iloc[-1]
            if val and val > 0:
                return float(val)
    except Exception:
        pass
    return None


def _get_fdr_kr_price(code6: str) -> Optional[float]:
    """기존 esset/portfolio_tracker.py 호환용 FinanceDataReader fallback."""
    try:
        import FinanceDataReader as fdr

        end = datetime.date.today().strftime("%Y%m%d")
        start = (datetime.date.today() - datetime.timedelta(days=10)).strftime("%Y%m%d")
        df = fdr.DataReader(code6, start, end)
        if not df.empty:
            return float(df["Close"].dropna().iloc[-1])
    except Exception:
        pass
    return None


def get_single_price(ticker: str, category: AssetCategory) -> Optional[float]:
    """단일 종목의 원 통화 기준 현재가 조회."""
    if category == "현금_안전자산":
        return 1.0
    t_strip = ticker.strip()
    if t_strip.upper().startswith("FIXED:"):
        try:
            return float(t_strip.split(":", 1)[1].replace(",", "").strip())
        except ValueError:
            return None
    if category == "투자_코인":
        return get_upbit_prices([ticker]).get(ticker.strip().upper())
    if category == "투자_국내":
        for cand in _normalize_kr_yf_candidates(ticker):
            p = _get_yf_price(cand)
            if p is not None:
                return p
        code6 = _extract_kr_6digit(ticker)
        if code6:
            return _get_fdr_kr_price(code6)
        return None
    # 투자_미국
    return _get_yf_price(ticker.strip())


def fetch_prices_for_holdings(holdings: list[Holding]) -> dict[str, Optional[float]]:
    """보유 종목 전체의 원 통화 기준 현재가를 일괄 조회."""
    prices: dict[str, Optional[float]] = {}

    coin_tickers = sorted({h.ticker.strip().upper() for h in holdings if h.category == "투자_코인"})
    if coin_tickers:
        upbit_map = get_upbit_prices(coin_tickers)
        for h in holdings:
            if h.category == "투자_코인":
                prices[h.ticker] = upbit_map.get(h.ticker.strip().upper())

    # 토스 OpenAPI 배치 조회 (국내·미국 종목, FIXED: 제외)
    toss = _toss_mod.get_client()
    if toss.is_configured():
        toss_candidates = [
            h.ticker
            for h in holdings
            if h.category in ("투자_국내", "투자_미국")
            and not h.ticker.strip().upper().startswith("FIXED:")
            and h.ticker not in prices
        ]
        if toss_candidates:
            toss_prices = toss.get_prices(toss_candidates)
            for ticker, price in toss_prices.items():
                if price is not None:
                    prices[ticker] = price

    for h in holdings:
        if h.ticker in prices:
            continue
        if h.category == "현금_안전자산":
            # 현금은 avg_buy_price가 보유 금액(수량=1) 또는 단가(수량=금액) 모두 지원
            prices[h.ticker] = h.avg_buy_price
        else:
            prices[h.ticker] = get_single_price(h.ticker, h.category)

    return prices


def fetch_daily_ohlcv(ticker: str, category: AssetCategory, period_days: int = 260) -> pd.DataFrame:
    """일목균형표 및 추세(200일선) 분석용 일봉 OHLCV DataFrame 조회."""
    if category == "투자_코인":
        return get_upbit_daily_ohlcv(ticker, count=min(period_days, 200))

    candidates = _normalize_kr_yf_candidates(ticker) if category == "투자_국내" else [ticker.strip()]
    period = "1y" if period_days <= 260 else "2y"
    df_result = pd.DataFrame()
    for cand in candidates:
        try:
            df = yf.Ticker(cand).history(period=period)
            if not df.empty and {"High", "Low", "Close"}.issubset(df.columns):
                df_result = df[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["High", "Low", "Close"])
                break
        except Exception:
            continue

    if df_result.empty and category == "투자_국내":
        code6 = _extract_kr_6digit(ticker)
        if code6:
            try:
                import FinanceDataReader as fdr

                end = datetime.date.today().strftime("%Y-%m-%d")
                start = (datetime.date.today() - datetime.timedelta(days=int(period_days * 1.5))).strftime("%Y-%m-%d")
                df = fdr.DataReader(code6, start, end)
                if not df.empty and {"High", "Low", "Close"}.issubset(df.columns):
                    df_result = df[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["High", "Low", "Close"])
            except Exception:
                pass

    # 지수 심볼 제외하고, 토스 현재가가 있으면 마지막 봉 Close/High/Low 덮어쓰기
    t_upper = ticker.strip().upper()
    if not df_result.empty and t_upper not in _INDEX_SYMBOLS:
        toss = _toss_mod.get_client()
        if toss.is_configured():
            toss_px = toss.get_prices([ticker])
            live = toss_px.get(ticker)
            if live is not None and live > 0:
                idx = df_result.index[-1]
                df_result.loc[idx, "Close"] = live
                if df_result.loc[idx, "High"] < live:
                    df_result.loc[idx, "High"] = live
                if df_result.loc[idx, "Low"] > live:
                    df_result.loc[idx, "Low"] = live

    return df_result
