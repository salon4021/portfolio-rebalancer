# -*- coding: utf-8 -*-
"""일목균형표 구름신호(기존 cloud_scan.js 미래구름 -5% + 과매도 공식 포함) 및 쿨다운 필터."""
from __future__ import annotations

import datetime
import math
from dataclasses import dataclass
from typing import Optional

import numpy as np
import pandas as pd

from src.models import AlertRecord, CloudSignalResult, WatchItem

# 기존 cloud_scan.js 종목별 과거 백테스트 등급
BACKTEST_GRADES: dict[str, str] = {
    "TSMC(ADR)": "⚪ 평소 수준 (60일 +4.4%)",
    "인텔": "🟢 잘 통함 (60일 +7.3%)",
    "에이피알": "❓ 표본 부족 (6회)",
    "한화에어로스페이스": "⚠️ 불리 (60일 +2.1%, 최대 1단위)",
    "삼성전자": "⚪ 평소 수준 (60일 +3.0%)",
    "SK하이닉스": "⚠️ 불리 (60일 -1.8%, 최대 1단위)",
    "현대차": "🟢 잘 통함 (60일 +7.9%)",
    "패브리넷": "🟢 잘 통함 (60일 +14.7%)",
    "델": "⚠️ 불리 (60일 +9.5%)",
    "알파벳A": "🟢 잘 통함 (60일 +9.8%)",
    "마이크로소프트": "🟢 잘 통함 (60일 +6.2%)",
    "마벨": "🟢 잘 통함 (60일 +11.3%)",
    "마이크론": "⚠️ 불리 (60일 -0.2%, 최대 1단위)",
    "ASML": "⚪ 평소 수준 (60일 +5.8%)",
    "테라다인": "⚠️ 불리 (60일 +3.3%)",
}


@dataclass(frozen=True)
class FutureCloudScanResult:
    """기존 cloud_scan.js (미래구름 -5% + 과매도) 상세 스캔 결과."""
    ticker: str
    name: str
    category: str
    currency: str
    close: float
    cloud_min: float
    signal_price: float          # cloud_min * 0.95
    gap_to_signal_pct: float     # (close / signal_price - 1) * 100
    gap_to_cloud_pct: float      # (close / cloud_min - 1) * 100
    rsi14: float
    bb_lower: float
    stoch_k: float
    bottom_ok: bool
    above_ma60: bool
    ma60_gap_pct: float
    below_cloud_minus5: bool
    oversold: bool
    triggered: bool
    status: str                  # 🟢 매수 신호 | 🟡 구름-5% 아래(과매도 아님) | 대기
    stage: str                   # 2단위까지 가능 | 1단위 매수 조건 충족 | 바닥 확인 대기 | ""
    grade: str
    as_of_date: str


def compute_ichimoku(
    df: pd.DataFrame,
    tenkan: int = 9,
    kijun: int = 26,
    senkou_b: int = 52,
    displacement: int = 26,
) -> pd.DataFrame:
    """표준 일목균형표(9, 26, 52, 변위 26) 계산."""
    out = df.copy()
    tenkan_sen = (out["High"].rolling(tenkan).max() + out["Low"].rolling(tenkan).min()) / 2.0
    kijun_sen = (out["High"].rolling(kijun).max() + out["Low"].rolling(kijun).min()) / 2.0
    span_a = ((tenkan_sen + kijun_sen) / 2.0).shift(displacement)
    span_b = ((out["High"].rolling(senkou_b).max() + out["Low"].rolling(senkou_b).min()) / 2.0).shift(displacement)

    out["tenkan_sen"] = tenkan_sen
    out["kijun_sen"] = kijun_sen
    out["span_a"] = span_a
    out["span_b"] = span_b
    out["cloud_top"] = out[["span_a", "span_b"]].max(axis=1)
    out["cloud_bottom"] = out[["span_a", "span_b"]].min(axis=1)
    return out


def compute_atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """14일 ATR(Average True Range) 계산."""
    prev_close = df["Close"].shift(1)
    tr = pd.concat(
        [
            df["High"] - df["Low"],
            (df["High"] - prev_close).abs(),
            (df["Low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.rolling(period).mean()


def evaluate_future_cloud_dip(item: WatchItem, ohlcv: pd.DataFrame) -> Optional[FutureCloudScanResult]:
    """기존 cloud_scan.js 공식: 일목 미래구름 최저값 -5% 이하 + 과매도(RSI≤30 or BB하단 이탈)."""
    if ohlcv.empty or len(ohlcv) < 80:
        return None
    df = ohlcv.dropna(subset=["High", "Low", "Close"]).copy()
    n = len(df)
    if n < 80:
        return None

    highs = df["High"].to_numpy(dtype=float)
    lows = df["Low"].to_numpy(dtype=float)
    closes = df["Close"].to_numpy(dtype=float)

    def _hl_mid(idx: int, period: int) -> float:
        start = idx - period + 1
        return (float(np.max(highs[start : idx + 1])) + float(np.min(lows[start : idx + 1]))) / 2.0

    # 최근 26봉의 미래 선행스팬 A/B 최솟값 (cloud_scan.js 28행과 동일)
    fm = float("inf")
    for k in range(n - 26, n):
        span_a = (_hl_mid(k, 9) + _hl_mid(k, 26)) / 2.0
        span_b = _hl_mid(k, 52)
        fm = min(fm, span_a, span_b)

    # Wilder RSI(14) (cloud_scan.js 29행과 동일)
    ag = 0.0
    al = 0.0
    rsi = 50.0
    for i in range(1, n):
        ch = closes[i] - closes[i - 1]
        g = max(ch, 0.0)
        l = max(-ch, 0.0)
        if i <= 14:
            ag += g / 14.0
            al += l / 14.0
        else:
            ag = (ag * 13.0 + g) / 14.0
            al = (al * 13.0 + l) / 14.0
        if i >= 14:
            rsi = 100.0 - 100.0 / (1.0 + ag / (al if al > 0 else 1e-9))

    # 볼린저밴드 하단(20일, 2σ)
    w20 = closes[n - 20 : n]
    mean20 = float(np.mean(w20))
    std20 = float(np.std(w20, ddof=0))
    bb_lower = mean20 - 2.0 * std20

    c = float(closes[-1])
    signal_price = round(fm * 0.95, 2)
    below = bool(c <= fm * 0.95)
    oversold = bool((rsi <= 30.0) or (c < bb_lower))
    triggered = bool(below and oversold)

    # 스토캐스틱 Slow %K(14, 3) (cloud_scan.js 32-34행과 동일)
    k_raw: list[float] = []
    for i in range(n - 20, n):
        hh = float(np.max(highs[i - 13 : i + 1]))
        ll = float(np.min(lows[i - 13 : i + 1]))
        denom = (hh - ll) if (hh - ll) != 0 else 1.0
        k_raw.append((float(closes[i]) - ll) / denom * 100.0)
    sk = [(k_raw[i] + k_raw[i - 1] + k_raw[i - 2]) / 3.0 for i in range(2, len(k_raw))]
    k0 = sk[-1]
    k1 = sk[-2]
    was_low = any(x < 20.0 for x in sk[-4:])
    bottom_ok = bool(was_low and (k0 > k1))

    ma60 = float(np.mean(closes[n - 60 : n]))
    above_ma60 = bool(c > ma60)
    ma60_gap = (c / ma60 - 1.0) * 100.0 if ma60 > 0 else 0.0

    if triggered:
        status = "🟢 매수 신호"
        stage = ("2단위까지 가능" if above_ma60 else "1단위 매수 조건 충족") if bottom_ok else "바닥 확인 대기"
    elif below:
        status = "🟡 구름-5% 아래(과매도 아님)"
        stage = ""
    else:
        status = "대기"
        stage = ""

    currency = "USD" if item.category == "투자_미국" else "KRW"
    last_idx = df.index[-1]
    date_str = last_idx.strftime("%Y-%m-%d") if hasattr(last_idx, "strftime") else str(last_idx)[:10]

    return FutureCloudScanResult(
        ticker=item.ticker,
        name=item.name,
        category=item.category,
        currency=currency,
        close=c,
        cloud_min=round(fm, 2),
        signal_price=signal_price,
        gap_to_signal_pct=round((c / signal_price - 1.0) * 100.0, 2) if signal_price > 0 else 0.0,
        gap_to_cloud_pct=round((c / fm - 1.0) * 100.0, 1) if fm > 0 else 0.0,
        rsi14=round(rsi, 1),
        bb_lower=round(bb_lower, 2),
        stoch_k=round(k0, 1),
        bottom_ok=bottom_ok,
        above_ma60=above_ma60,
        ma60_gap_pct=round(ma60_gap, 1),
        below_cloud_minus5=below,
        oversold=oversold,
        triggered=triggered,
        status=status,
        stage=stage,
        grade=BACKTEST_GRADES.get(item.name, "ETF·미검증"),
        as_of_date=date_str,
    )


def evaluate_cloud_signal(
    item: WatchItem,
    ohlcv: pd.DataFrame,
    exchange_rate_krw: float,
    target_invest_total_krw: float,
    available_cash_krw: float,
    min_volume_ratio: float = 1.2,
) -> Optional[CloudSignalResult]:
    """일목균형표 구름신호 판정:
    1) 기존 cloud_scan.js 미래구름 -5% + 과매도 매수신호 (`FUTURE_CLOUD_DIP`)
    2) 구름대 상단 돌파 (`CLOUD_BREAKOUT`) / ATR·거래량 검증 지지 반등 (`CLOUD_SUPPORT`)
    """
    if ohlcv.empty or len(ohlcv) < 80:
        return None

    dip = evaluate_future_cloud_dip(item, ohlcv)

    ichi = compute_ichimoku(ohlcv)
    ichi["atr14"] = compute_atr(ichi, period=14)
    if "Volume" in ichi.columns:
        ichi["vol_ma20"] = ichi["Volume"].shift(1).rolling(20).mean()
    else:
        ichi["vol_ma20"] = float("nan")

    ichi = ichi.dropna(subset=["cloud_top", "cloud_bottom", "Close", "Low", "atr14"])
    if len(ichi) < 2:
        return None

    prev = ichi.iloc[-2]
    curr = ichi.iloc[-1]

    prev_close = float(prev["Close"])
    prev_top = float(prev["cloud_top"])
    curr_close = float(curr["Close"])
    curr_low = float(curr["Low"])
    curr_top = float(curr["cloud_top"])
    curr_bottom = float(curr["cloud_bottom"])
    curr_atr = float(curr["atr14"])

    vol_ok = True
    vol_note = ""
    if "Volume" in ichi.columns and pd.notna(curr.get("vol_ma20")):
        vol_ma20 = float(curr["vol_ma20"])
        curr_vol = float(curr["Volume"])
        if vol_ma20 > 0:
            vol_ratio = curr_vol / vol_ma20
            vol_ok = vol_ratio >= min_volume_ratio
            vol_note = f", 거래량 {vol_ratio:.2f}x"

    signal_kind = "NONE"
    detail = ""
    if dip and dip.triggered:
        signal_kind = "FUTURE_CLOUD_DIP"
        detail = (
            f"미래구름 -5% + 과매도 (신호가 {dip.signal_price:,.2f}, RSI {dip.rsi14:.0f}, "
            f"스토캐스틱 {dip.stoch_k:.0f} → {dip.stage})"
        )
    elif vol_ok and prev_close <= prev_top and curr_close > curr_top:
        signal_kind = "CLOUD_BREAKOUT"
        detail = f"구름대 상단 돌파 (종가 {curr_close:,.2f} > 구름상단 {curr_top:,.2f}{vol_note})"
    elif (
        vol_ok
        and prev_close > prev_top
        and (curr_top - 0.5 * curr_atr) <= curr_low <= (curr_top + 0.25 * curr_atr)
        and curr_close > curr_top
    ):
        signal_kind = "CLOUD_SUPPORT"
        detail = (
            f"구름대 상단 지지 반등 (저가 {curr_low:,.2f} / 허용 [{curr_top - 0.5 * curr_atr:,.2f}~{curr_top + 0.25 * curr_atr:,.2f}]"
            f" → 종가 {curr_close:,.2f}{vol_note})"
        )

    triggered = signal_kind != "NONE"
    currency = "USD" if item.category == "투자_미국" else "KRW"
    price_krw = curr_close * exchange_rate_krw if currency == "USD" else curr_close

    suggested_krw = 0.0
    suggested_qty = 0.0
    if triggered and price_krw > 0:
        desired_krw = target_invest_total_krw * (max(0.0, item.target_entry_weight_pct) / 100.0)
        suggested_krw = min(desired_krw, max(0.0, available_cash_krw))
        raw_qty = suggested_krw / price_krw
        suggested_qty = round(raw_qty, 4) if item.category == "투자_코인" else float(math.trunc(raw_qty))

    return CloudSignalResult(
        ticker=item.ticker,
        name=item.name,
        category=item.category,
        current_price_native=curr_close,
        current_price_krw=price_krw,
        currency=currency,  # type: ignore[arg-type]
        cloud_top=curr_top,
        cloud_bottom=curr_bottom,
        signal_kind=signal_kind,
        triggered=triggered,
        suggested_buy_krw=suggested_krw,
        suggested_buy_qty=suggested_qty,
        detail=detail,
    )


def is_in_cooldown(
    ticker: str,
    signal_type: str,
    history: list[AlertRecord],
    cooldown_hours: float,
    now: Optional[datetime.datetime] = None,
) -> bool:
    """최근 cooldown_hours 이내 동일 종목·동일 신호가 발송되었는지 확인."""
    if cooldown_hours <= 0:
        return False
    ref = now or datetime.datetime.now(datetime.timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=datetime.timezone.utc)

    for rec in reversed(history):
        if rec.ticker != ticker or rec.signal_type != signal_type:
            continue
        try:
            ts = datetime.datetime.fromisoformat(rec.timestamp_iso)
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=datetime.timezone.utc)
            elapsed_hours = (ref - ts).total_seconds() / 3600.0
            if elapsed_hours < cooldown_hours:
                return True
        except ValueError:
            continue
    return False
