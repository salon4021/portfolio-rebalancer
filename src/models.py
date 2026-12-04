# -*- coding: utf-8 -*-
"""포트폴리오 데이터 모델 정의."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Optional

AssetCategory = Literal["투자_국내", "투자_미국", "투자_코인", "현금_안전자산"]
Currency = Literal["KRW", "USD"]
RatioMode = Literal["AUTO_TAA", "MANUAL"]


@dataclass(frozen=True)
class Holding:
    """보유현황 탭 1행."""
    category: AssetCategory
    name: str
    ticker: str
    quantity: float
    avg_buy_price: float          # 통화(currency) 기준 1단위 매입가
    currency: Currency = "KRW"
    target_invest_weight_pct: float = 0.0  # 투자자산 내부 목표비중(%)
    stop_loss_pct: Optional[float] = None  # None이면 설정의 기본 손절선 사용 (예: -7.0)
    account: str = ""

    @property
    def is_investment(self) -> bool:
        return self.category != "현금_안전자산"


@dataclass(frozen=True)
class WatchItem:
    """관심_구름신호 탭 1행."""
    category: AssetCategory
    name: str
    ticker: str
    target_entry_weight_pct: float  # 전체 투자자산 대비 진입 목표비중(%)
    enabled: bool = True


@dataclass(frozen=True)
class StrategyConfig:
    """설정 탭 파라미터."""
    default_stop_loss_pct: float = -7.0      # 기본 손절선 (%)
    ratio_mode: RatioMode = "AUTO_TAA"       # AUTO_TAA | MANUAL
    manual_invest_ratio_pct: float = 60.0    # MANUAL 모드일 때 투자자산 비율 (%)
    rebalance_min_diff_pct: float = 3.0      # 최소 리밸런싱 편차 (%p)
    alert_cooldown_hours: float = 12.0       # 동일 종목·신호 재알림 방지 시간


@dataclass(frozen=True)
class AlertRecord:
    """알림이력 탭 1행."""
    timestamp_iso: str
    ticker: str
    signal_type: str   # STOP_LOSS | CLOUD_BUY
    price: float
    detail: str = ""


@dataclass
class EvaluatedHolding:
    """시세 반영 후 평가된 보유 종목."""
    holding: Holding
    current_price_native: Optional[float]   # 원 통화 기준 현재가
    current_price_krw: Optional[float]      # 원화 환산 현재가
    cost_krw: float                         # 원화 환산 총 매입금액
    value_krw: float                        # 원화 환산 평가금액
    pnl_krw: float                          # 원화 손익
    pnl_pct: float                          # 손익률 (%)
    weight_of_total_pct: float = 0.0        # 전체자산 대비 비중 (%)
    weight_of_invest_pct: float = 0.0       # 투자자산 대비 비중 (%)
    target_value_krw: float = 0.0           # 목표 평가금액 (원)
    diff_krw: float = 0.0                   # 과부족 금액 (+매수 / -매도)
    suggested_qty: float = 0.0              # 권장 매수(+)/매도(-) 수량
    action: str = "유지"                     # 매수 | 매도 | 유지 | 현금
    effective_stop_loss_pct: Optional[float] = None
    is_stop_loss_triggered: bool = False


@dataclass(frozen=True)
class RegimeAssessment:
    """유기적 자산배분(TAA) 시장 국면 평가 결과."""
    score: int                       # 0 ~ 100
    regime_label: str                # 강세·안정 | 중립·혼조 | 약세·방어 | 데이터부족(보류)
    recommended_invest_pct: float    # 권장 투자자산 비율 (%)
    recommended_cash_pct: float      # 권장 현금·안전자산 비율 (%)
    reasons: list[str] = field(default_factory=list)
    data_sufficient: bool = True


@dataclass
class PortfolioReport:
    """주간 리밸런싱 및 평가 종합 리포트."""
    as_of_date: str
    exchange_rate_krw: float
    total_asset_krw: float
    invest_asset_krw: float
    cash_asset_krw: float
    invest_cost_krw: float
    invest_pnl_krw: float
    invest_pnl_pct: float
    actual_invest_ratio_pct: float
    actual_cash_ratio_pct: float
    applied_invest_ratio_pct: float
    applied_cash_ratio_pct: float
    ratio_mode: RatioMode
    regime: RegimeAssessment
    holdings: list[EvaluatedHolding]
    failed_tickers: list[str] = field(default_factory=list)
    rebalance_suspended_reason: str = ""


@dataclass(frozen=True)
class CloudSignalResult:
    """일목균형표 구름신호 판정 결과."""
    ticker: str
    name: str
    category: AssetCategory
    current_price_native: float
    current_price_krw: float
    currency: Currency
    cloud_top: float
    cloud_bottom: float
    signal_kind: str              # CLOUD_BREAKOUT | CLOUD_SUPPORT | NONE
    triggered: bool
    suggested_buy_krw: float = 0.0
    suggested_buy_qty: float = 0.0
    detail: str = ""
