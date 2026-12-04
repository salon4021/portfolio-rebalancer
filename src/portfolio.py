# -*- coding: utf-8 -*-
"""포트폴리오 평가·비중·주간 리밸런싱·손절 판정 엔진."""
from __future__ import annotations

import datetime
import math
from typing import Optional

from src.models import (
    EvaluatedHolding,
    Holding,
    PortfolioReport,
    RegimeAssessment,
    StrategyConfig,
)


def _to_krw(amount: float, currency: str, exchange_rate_krw: float) -> float:
    return amount * exchange_rate_krw if currency == "USD" else amount


def _floor_qty(qty: float, category: str) -> float:
    """매수/매도 수량을 예산 초과 방지를 위해 0 방향으로 내림(trunc) 처리."""
    if category == "투자_코인":
        factor = 10000.0
        return math.trunc(qty * factor) / factor
    return float(math.trunc(qty))


def evaluate_portfolio(
    holdings: list[Holding],
    prices_native: dict[str, Optional[float]],
    exchange_rate_krw: float,
    config: StrategyConfig,
    regime: RegimeAssessment,
    as_of_date: Optional[str] = None,
) -> PortfolioReport:
    """전체자산/투자자산 구분, 손익률, 목표비중 대비 리밸런싱 수량, 손절 여부를 계산."""
    date_str = as_of_date or datetime.date.today().isoformat()
    evaluated: list[EvaluatedHolding] = []
    failed_tickers: list[str] = []

    invest_asset_krw = 0.0
    cash_asset_krw = 0.0
    invest_cost_krw = 0.0

    for h in holdings:
        if not h.is_investment:
            # 현금·안전자산: 매입가 × 수량을 그대로 원화 환산
            unit_val = h.avg_buy_price
            unit_krw = _to_krw(unit_val, h.currency, exchange_rate_krw)
            val_krw = unit_krw * h.quantity
            cash_asset_krw += val_krw
            evaluated.append(
                EvaluatedHolding(
                    holding=h,
                    current_price_native=unit_val,
                    current_price_krw=unit_krw,
                    cost_krw=val_krw,
                    value_krw=val_krw,
                    pnl_krw=0.0,
                    pnl_pct=0.0,
                    action="현금",
                )
            )
            continue

        cur_native = prices_native.get(h.ticker)
        cost_krw = _to_krw(h.avg_buy_price, h.currency, exchange_rate_krw) * h.quantity
        if cur_native is None or cur_native <= 0:
            failed_tickers.append(h.ticker)
            evaluated.append(
                EvaluatedHolding(
                    holding=h,
                    current_price_native=None,
                    current_price_krw=None,
                    cost_krw=cost_krw,
                    value_krw=0.0,
                    pnl_krw=0.0,
                    pnl_pct=0.0,
                    action="시세오류",
                )
            )
            continue

        cur_krw = _to_krw(cur_native, h.currency, exchange_rate_krw)
        val_krw = cur_krw * h.quantity
        pnl_krw = val_krw - cost_krw
        # 손익률은 원 통화 매입가 대비 현재가 기준 (환율 변동 왜곡 없이 명확한 손절 판정)
        pnl_pct = ((cur_native - h.avg_buy_price) / h.avg_buy_price * 100.0) if h.avg_buy_price > 0 else 0.0

        eff_sl = h.stop_loss_pct if h.stop_loss_pct is not None else config.default_stop_loss_pct
        sl_triggered = (h.quantity > 0) and (h.avg_buy_price > 0) and (pnl_pct <= eff_sl + 1e-9)

        invest_asset_krw += val_krw
        invest_cost_krw += cost_krw

        evaluated.append(
            EvaluatedHolding(
                holding=h,
                current_price_native=cur_native,
                current_price_krw=cur_krw,
                cost_krw=cost_krw,
                value_krw=val_krw,
                pnl_krw=pnl_krw,
                pnl_pct=pnl_pct,
                effective_stop_loss_pct=eff_sl,
                is_stop_loss_triggered=sl_triggered,
            )
        )

    total_asset_krw = invest_asset_krw + cash_asset_krw
    actual_invest_ratio = (invest_asset_krw / total_asset_krw * 100.0) if total_asset_krw > 0 else 0.0
    actual_cash_ratio = (cash_asset_krw / total_asset_krw * 100.0) if total_asset_krw > 0 else 0.0

    invest_pnl_krw = invest_asset_krw - invest_cost_krw
    invest_pnl_pct = (invest_pnl_krw / invest_cost_krw * 100.0) if invest_cost_krw > 0 else 0.0

    # 적용 투자/현금 비율 결정 (AUTO_TAA vs MANUAL)
    if config.ratio_mode == "MANUAL":
        applied_invest_ratio = max(0.0, min(100.0, config.manual_invest_ratio_pct))
    else:
        applied_invest_ratio = regime.recommended_invest_pct
    applied_cash_ratio = 100.0 - applied_invest_ratio

    # 데이터 무결성 체크: 시세 실패 종목이 있거나 AUTO_TAA 지표가 부족하면 리밸런싱 제안 보류
    suspend_reasons: list[str] = []
    if failed_tickers:
        suspend_reasons.append(f"시세 누락({', '.join(failed_tickers)})")
    if config.ratio_mode == "AUTO_TAA" and not regime.data_sufficient:
        suspend_reasons.append("시장국면 지표 부족")
    rebalance_suspended_reason = " / ".join(suspend_reasons)

    # 투자자산 목표 총액
    target_invest_total_krw = total_asset_krw * (applied_invest_ratio / 100.0)

    # 목표비중 합계 정규화 (시트 목표비중 합이 100이 아니더라도 비례 배분)
    invest_items = [e for e in evaluated if e.holding.is_investment and e.current_price_krw]
    weight_sum = sum(max(0.0, e.holding.target_invest_weight_pct) for e in invest_items)

    for e in evaluated:
        e.weight_of_total_pct = (e.value_krw / total_asset_krw * 100.0) if total_asset_krw > 0 else 0.0
        if not e.holding.is_investment or not e.current_price_krw:
            continue

        e.weight_of_invest_pct = (e.value_krw / invest_asset_krw * 100.0) if invest_asset_krw > 0 else 0.0
        norm_target_pct = (
            (max(0.0, e.holding.target_invest_weight_pct) / weight_sum * 100.0)
            if weight_sum > 0
            else 0.0
        )
        e.target_value_krw = target_invest_total_krw * (norm_target_pct / 100.0)
        e.diff_krw = e.target_value_krw - e.value_krw

        # 1) 손절 최우선: 손절 도달 종목은 목표비중 미달이어도 절대 추가 매수 제안 금지
        if e.is_stop_loss_triggered:
            e.action = "손절검토"
            e.suggested_qty = -e.holding.quantity
            continue

        # 2) 데이터 누락 시 리밸런싱 주문 제안 보류
        if rebalance_suspended_reason:
            e.action = "보류"
            e.suggested_qty = 0.0
            continue

        # 전체자산 대비 비중 편차(%p) 계산 (투자비중 자체의 증감까지 반영)
        target_of_total_pct = applied_invest_ratio * (norm_target_pct / 100.0)
        drift_pct = abs(target_of_total_pct - e.weight_of_total_pct)

        if drift_pct < config.rebalance_min_diff_pct:
            e.action = "유지"
            e.suggested_qty = 0.0
        else:
            raw_qty = e.diff_krw / e.current_price_krw
            floored_qty = _floor_qty(raw_qty, e.holding.category)
            if abs(floored_qty) < 1e-9:
                e.action = "유지"
                e.suggested_qty = 0.0
            else:
                e.suggested_qty = floored_qty
                e.action = "매수" if floored_qty > 0 else "매도"

    # 3) 예산 제약 강제: 총 매수 제안액 <= 가용 현금 + 리밸런싱 매도 예정액
    if not rebalance_suspended_reason:
        buy_items = [e for e in evaluated if e.action == "매수" and e.current_price_krw]
        sell_proceeds = sum(
            abs(e.suggested_qty) * (e.current_price_krw or 0.0)
            for e in evaluated
            if e.action == "매도" and e.current_price_krw
        )
        available_budget = max(0.0, cash_asset_krw + sell_proceeds)
        total_buy_krw = sum(e.suggested_qty * (e.current_price_krw or 0.0) for e in buy_items)
        if total_buy_krw > available_budget + 1e-6 and total_buy_krw > 0:
            scale = available_budget / total_buy_krw
            for e in buy_items:
                scaled_qty = _floor_qty(e.suggested_qty * scale, e.holding.category)
                if scaled_qty <= 0:
                    e.action = "유지"
                    e.suggested_qty = 0.0
                else:
                    e.suggested_qty = scaled_qty
                    e.diff_krw = scaled_qty * (e.current_price_krw or 0.0)

    return PortfolioReport(
        as_of_date=date_str,
        exchange_rate_krw=exchange_rate_krw,
        total_asset_krw=total_asset_krw,
        invest_asset_krw=invest_asset_krw,
        cash_asset_krw=cash_asset_krw,
        invest_cost_krw=invest_cost_krw,
        invest_pnl_krw=invest_pnl_krw,
        invest_pnl_pct=invest_pnl_pct,
        actual_invest_ratio_pct=actual_invest_ratio,
        actual_cash_ratio_pct=actual_cash_ratio,
        applied_invest_ratio_pct=applied_invest_ratio,
        applied_cash_ratio_pct=applied_cash_ratio,
        ratio_mode=config.ratio_mode,
        regime=regime,
        holdings=evaluated,
        failed_tickers=failed_tickers,
        rebalance_suspended_reason=rebalance_suspended_reason,
    )
