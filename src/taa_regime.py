# -*- coding: utf-8 -*-
"""유기적 동적 자산배분(TAA) 시장 국면 평가 엔진."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import pandas as pd

from src.market_data import fetch_daily_ohlcv
from src.models import RegimeAssessment


@dataclass(frozen=True)
class MarketIndicators:
    """시장 국면 평가용 원시 지표 스냅샷."""
    sp500_above_ma200: Optional[bool] = None
    sp500_above_ma50: Optional[bool] = None
    kospi_above_ma120: Optional[bool] = None
    btc_above_ma120: Optional[bool] = None
    vix_level: Optional[float] = None
    usdkrw_change_20d_pct: Optional[float] = None
    us10y_change_20d_bp: Optional[float] = None


def score_market_regime(ind: MarketIndicators) -> RegimeAssessment:
    """4개 시장 지표(총 100점)로 유기적 투자:현금 권장 비율 산출.

    - 75~100점: 강세·안정 → 투자 70% : 현금 30%
    - 45~74점:  중립·혼조 → 투자 50% : 현금 50%
    - 0~44점:   약세·방어 → 투자 30% : 현금 70%
    """
    score = 0
    reasons: list[str] = []

    # 1) 글로벌 추세: S&P500 (30점)
    if ind.sp500_above_ma200 is True and ind.sp500_above_ma50 is True:
        score += 30
        reasons.append("S&P500: 50·200일선 상회 (+30)")
    elif ind.sp500_above_ma200 is True:
        score += 20
        reasons.append("S&P500: 200일선 상회·단기 조정 (+20)")
    elif ind.sp500_above_ma50 is True:
        score += 12
        reasons.append("S&P500: 200일선 하회·단기 반등 (+12)")
    elif ind.sp500_above_ma200 is False:
        score += 0
        reasons.append("S&P500: 200일선 하회 약세 (+0)")
    else:
        score += 15
        reasons.append("S&P500: 데이터 부족 중립 (+15)")

    # 2) 국내·코인 추세: KOSPI & BTC (25점)
    kospi_pts = 12 if ind.kospi_above_ma120 is True else (6 if ind.kospi_above_ma120 is None else 0)
    btc_pts = 13 if ind.btc_above_ma120 is True else (6 if ind.btc_above_ma120 is None else 0)
    score += kospi_pts + btc_pts
    k_txt = "상승" if ind.kospi_above_ma120 else ("중립" if ind.kospi_above_ma120 is None else "약세")
    b_txt = "상승" if ind.btc_above_ma120 else ("중립" if ind.btc_above_ma120 is None else "약세")
    reasons.append(f"KOSPI({k_txt})/BTC({b_txt}) 120일선 (+{kospi_pts + btc_pts})")

    # 3) 변동성 공포: VIX (25점)
    if ind.vix_level is None:
        score += 12
        reasons.append("VIX: 데이터 부족 중립 (+12)")
    elif ind.vix_level < 16.0:
        score += 25
        reasons.append(f"VIX {ind.vix_level:.1f} 안정 (+25)")
    elif ind.vix_level <= 24.0:
        score += 14
        reasons.append(f"VIX {ind.vix_level:.1f} 경계 (+14)")
    else:
        score += 0
        reasons.append(f"VIX {ind.vix_level:.1f} 공포·고변동 (+0)")

    # 4) 환율·금리 스트레스: USD/KRW & US10Y 20거래일 변화 (20점)
    fx_pts = 10
    if ind.usdkrw_change_20d_pct is not None:
        if ind.usdkrw_change_20d_pct >= 3.0:
            fx_pts = 0
        elif ind.usdkrw_change_20d_pct >= 1.5:
            fx_pts = 5
        else:
            fx_pts = 10

    rate_pts = 10
    if ind.us10y_change_20d_bp is not None:
        if ind.us10y_change_20d_bp >= 40.0:
            rate_pts = 0
        elif ind.us10y_change_20d_bp >= 20.0:
            rate_pts = 5
        else:
            rate_pts = 10

    score += fx_pts + rate_pts
    fx_str = f"{ind.usdkrw_change_20d_pct:+.1f}%" if ind.usdkrw_change_20d_pct is not None else "N/A"
    rt_str = f"{ind.us10y_change_20d_bp:+.0f}bp" if ind.us10y_change_20d_bp is not None else "N/A"
    reasons.append(f"환율({fx_str})·미10년물({rt_str}) (+{fx_pts + rate_pts})")

    score = max(0, min(100, int(score)))

    # 핵심 4축(S&P500, KOSPI/BTC, VIX, 환율/금리) 중 2개 이상 결측 시 판단 보류
    missing_axes = sum([
        ind.sp500_above_ma200 is None,
        (ind.kospi_above_ma120 is None and ind.btc_above_ma120 is None),
        ind.vix_level is None,
        (ind.usdkrw_change_20d_pct is None and ind.us10y_change_20d_bp is None),
    ])
    if missing_axes >= 2:
        reasons.append(f"⚠️ 핵심 시장 지표 {missing_axes}개 축 누락 → 자동 비율 판단 보류")
        return RegimeAssessment(
            score=score,
            regime_label="데이터부족(보류)",
            recommended_invest_pct=50.0,
            recommended_cash_pct=50.0,
            reasons=reasons,
            data_sufficient=False,
        )

    if score >= 75:
        return RegimeAssessment(
            score=score,
            regime_label="강세·안정",
            recommended_invest_pct=70.0,
            recommended_cash_pct=30.0,
            reasons=reasons,
            data_sufficient=True,
        )
    if score >= 45:
        return RegimeAssessment(
            score=score,
            regime_label="중립·혼조",
            recommended_invest_pct=50.0,
            recommended_cash_pct=50.0,
            reasons=reasons,
            data_sufficient=True,
        )
    return RegimeAssessment(
        score=score,
        regime_label="약세·방어",
        recommended_invest_pct=30.0,
        recommended_cash_pct=70.0,
        reasons=reasons,
        data_sufficient=True,
    )


def _above_ma(df: pd.DataFrame, window: int) -> Optional[bool]:
    if df.empty or len(df) < window:
        return None
    close = df["Close"].dropna()
    if len(close) < window:
        return None
    return bool(float(close.iloc[-1]) > float(close.rolling(window).mean().iloc[-1]))


def assess_current_regime() -> RegimeAssessment:
    """실제 시장 데이터를 조회해 현재 시장 국면 평가."""
    sp500 = fetch_daily_ohlcv("^GSPC", "투자_미국", period_days=260)
    kospi = fetch_daily_ohlcv("^KS11", "투자_미국", period_days=200)
    btc = fetch_daily_ohlcv("KRW-BTC", "투자_코인", period_days=160)
    vix = fetch_daily_ohlcv("^VIX", "투자_미국", period_days=30)
    fx = fetch_daily_ohlcv("USDKRW=X", "투자_미국", period_days=60)
    tnx = fetch_daily_ohlcv("^TNX", "투자_미국", period_days=60)

    vix_level: Optional[float] = None
    if not vix.empty:
        vix_level = float(vix["Close"].dropna().iloc[-1])

    fx_chg: Optional[float] = None
    if not fx.empty and len(fx) >= 21:
        c = fx["Close"].dropna()
        if len(c) >= 21 and float(c.iloc[-21]) > 0:
            fx_chg = (float(c.iloc[-1]) / float(c.iloc[-21]) - 1.0) * 100.0

    # Yahoo ^TNX는 금리×10 (예: 42.5 = 4.25%) → 1.0 변화 = 10bp
    us10y_bp: Optional[float] = None
    if not tnx.empty and len(tnx) >= 21:
        c = tnx["Close"].dropna()
        if len(c) >= 21:
            us10y_bp = (float(c.iloc[-1]) - float(c.iloc[-21])) * 10.0

    ind = MarketIndicators(
        sp500_above_ma200=_above_ma(sp500, 200),
        sp500_above_ma50=_above_ma(sp500, 50),
        kospi_above_ma120=_above_ma(kospi, 120),
        btc_above_ma120=_above_ma(btc, 120),
        vix_level=vix_level,
        usdkrw_change_20d_pct=fx_chg,
        us10y_change_20d_bp=us10y_bp,
    )
    return score_market_regime(ind)
