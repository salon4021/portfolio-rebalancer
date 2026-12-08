# -*- coding: utf-8 -*-
"""텔레그램 메시지 포매팅 및 발송 클라이언트."""
from __future__ import annotations

import datetime
import os
from typing import Optional

import requests

from src.models import AlertRecord, CloudSignalResult, EvaluatedHolding, PortfolioReport
from src.signals import FutureCloudScanResult

TELEGRAM_MAX_LEN = 4000


def _fmt_krw(amount: float) -> str:
    return f"{amount:,.0f}원"


def _fmt_qty(qty: float, category: str) -> str:
    if category == "투자_코인":
        return f"{abs(qty):.4f}"
    return f"{int(round(abs(qty))):,}주"


def format_weekly_report(report: PortfolioReport) -> str:
    """주간 리밸런싱 텔레그램 리포트 생성."""
    lines: list[str] = [
        f"📊 [투자 브리핑 │ 주간 리밸런싱] {report.as_of_date}",
        f"환율: {report.exchange_rate_krw:,.1f}원/USD",
        "━━━━━━━━━━━━━━━━━━",
        f"💰 전체자산: {_fmt_krw(report.total_asset_krw)}",
        f"  • 투자자산: {_fmt_krw(report.invest_asset_krw)} ({report.actual_invest_ratio_pct:.1f}%) | 손익 {report.invest_pnl_krw:+,.0f}원 ({report.invest_pnl_pct:+.2f}%)",
        f"  • 현금·안전: {_fmt_krw(report.cash_asset_krw)} ({report.actual_cash_ratio_pct:.1f}%)",
        "",
    ]

    mode_tag = "유기적 자동(TAA)" if report.ratio_mode == "AUTO_TAA" else "수동 고정"
    lines.append(
        f"🧭 시장 국면: {report.regime.regime_label} ({report.regime.score}점) [{mode_tag}]"
    )
    lines.append(
        f"  👉 적용 권장비율: 투자 {report.applied_invest_ratio_pct:.0f}% : 현금 {report.applied_cash_ratio_pct:.0f}%"
    )
    for r in report.regime.reasons:
        lines.append(f"  - {r}")

    invest_gap = report.actual_invest_ratio_pct - report.applied_invest_ratio_pct
    if invest_gap > 2.0:
        lines.append(f"  ⚠️ 현재 투자비중 {invest_gap:+.1f}%p 초과 → 일부 익절/현금확보 권장")
    elif invest_gap < -2.0:
        lines.append(f"  💡 현재 현금여력 {abs(invest_gap):.1f}%p 여유 → 구름신호/목표미달 종목 매수 고려")
    else:
        lines.append("  ✅ 현재 투자/현금 비율이 권장 범위 이내입니다.")

    lines.append("")
    if report.rebalance_suspended_reason:
        lines.append(f"⚠️ 리밸런싱 제안 보류: {report.rebalance_suspended_reason}")
    lines.append("⚖️ 종목별 현황 및 리밸런싱 제안")
    for e in report.holdings:
        if not e.holding.is_investment:
            continue
        if e.current_price_krw is None:
            lines.append(f"  • {e.holding.name} ({e.holding.ticker}): 시세 조회 실패")
            continue
        if e.action == "손절검토":
            act_txt = f"🚨손절검토(매수금지, 기준 {e.effective_stop_loss_pct:+.1f}%)"
        elif e.action in {"매수", "매도"}:
            act_txt = f"{e.action} {_fmt_qty(e.suggested_qty, e.holding.category)} ({e.diff_krw:+,.0f}원)"
        else:
            act_txt = e.action
        lines.append(
            f"  • {e.holding.name}: {e.pnl_pct:+.1f}% | 비중 {e.weight_of_total_pct:.1f}% → {act_txt}"
        )

    if report.failed_tickers:
        lines.append("")
        lines.append(f"⚠️ 시세 미수신: {', '.join(report.failed_tickers)}")

    return "\n".join(lines)


def format_stop_loss_alert(items: list[EvaluatedHolding], as_of_date: str) -> str:
    """손절선 도달 긴급 텔레그램 알림 생성."""
    lines = [
        f"🚨 [투자 브리핑 │ 마감 손절] {as_of_date}",
        "━━━━━━━━━━━━━━━━━━",
    ]
    for e in items:
        cur_txt = (
            f"${e.current_price_native:,.2f}"
            if e.holding.currency == "USD" and e.current_price_native is not None
            else f"{e.current_price_krw:,.0f}원"
        )
        buy_txt = (
            f"${e.holding.avg_buy_price:,.2f}"
            if e.holding.currency == "USD"
            else f"{e.holding.avg_buy_price:,.0f}원"
        )
        lines.append(
            f"• {e.holding.name} ({e.holding.ticker})"
            f"\n  매입가 {buy_txt} → 현재가 {cur_txt}"
            f"\n  손익률 {e.pnl_pct:+.2f}% (기준 {e.effective_stop_loss_pct:+.1f}%) | 평가 {_fmt_krw(e.value_krw)}"
        )
    return "\n".join(lines)


def format_cloud_signal_alert(signals: list[CloudSignalResult], as_of_date: str) -> str:
    """구름신호 매수 알림 메시지 생성."""
    lines = [
        f"☁️ [구름신호 매수 알림] {as_of_date}",
        "━━━━━━━━━━━━━━━━━━",
    ]
    for s in signals:
        price_txt = (
            f"${s.current_price_native:,.2f} ({_fmt_krw(s.current_price_krw)})"
            if s.currency == "USD"
            else _fmt_krw(s.current_price_krw)
        )
        qty_txt = _fmt_qty(s.suggested_buy_qty, s.category) if s.suggested_buy_qty > 0 else "현금부족/소액"
        lines.append(
            f"• {s.name} ({s.ticker})"
            f"\n  현재가: {price_txt}"
            f"\n  신호: {s.detail}"
            f"\n  권장 진입: {_fmt_krw(s.suggested_buy_krw)} ({qty_txt})"
        )
    return "\n".join(lines)


def format_sunday_issues_summary(
    report: PortfolioReport,
    cloud_scans: list[FutureCloudScanResult],
    recent_alerts: list[AlertRecord],
    as_of_kst: str,
    near_threshold_pct: float = 5.0,
) -> str:
    """매주 일요일 20:00 KST 종합 이슈 압축 브리핑 생성 (이슈 없는 종목은 생략)."""
    invest_gap = report.actual_invest_ratio_pct - report.applied_invest_ratio_pct
    if invest_gap > 2.0:
        gap_txt = f"투자 {invest_gap:+.1f}%p 초과(현금확보 권장)"
    elif invest_gap < -2.0:
        gap_txt = f"현금 {abs(invest_gap):.1f}%p 여유(매수 여력)"
    else:
        gap_txt = "권장 비율 범위 이내"

    lines: list[str] = [
        f"📌 [투자 브리핑 │ 주간 이슈] {as_of_kst}",
        "━━━━━━━━━━━━━━━━━━",
        f"💰 전체자산: {_fmt_krw(report.total_asset_krw)} (환율 {report.exchange_rate_krw:,.1f}원)",
        f"  • 투자 {report.actual_invest_ratio_pct:.1f}% ({report.invest_pnl_pct:+.1f}%) / 현금 {report.actual_cash_ratio_pct:.1f}%",
        f"  • TAA 국면: {report.regime.regime_label} ({report.regime.score}점) → 권장 {report.applied_invest_ratio_pct:.0f}:{report.applied_cash_ratio_pct:.0f} | {gap_txt}",
    ]

    if report.rebalance_suspended_reason:
        lines.append(f"  ⚠️ 리밸런싱 보류: {report.rebalance_suspended_reason}")

    # 1) 🚨 손절선 이탈 이슈
    sl_items = sorted(
        [e for e in report.holdings if e.is_stop_loss_triggered],
        key=lambda x: x.pnl_pct,
    )
    lines.append("")
    if sl_items:
        lines.append(f"🚨 손절선 도달 이슈 ({len(sl_items)}건)")
        for e in sl_items:
            lines.append(
                f"  • {e.holding.name}({e.holding.account or e.holding.ticker}): "
                f"{e.pnl_pct:+.1f}% (기준 {e.effective_stop_loss_pct:+.1f}%)"
            )
    else:
        lines.append("✅ 손절선 도달 종목 없음")

    # 2) ⚖️ 리밸런싱 필요 종목 (매수/매도만)
    rebal_items = [e for e in report.holdings if e.action in {"매수", "매도"}]
    lines.append("")
    if rebal_items:
        lines.append(f"⚖️ 리밸런싱 필요 ({len(rebal_items)}건)")
        for e in rebal_items:
            lines.append(
                f"  • {e.holding.name}: {e.action} {_fmt_qty(e.suggested_qty, e.holding.category)} ({e.diff_krw:+,.0f}원)"
            )
    else:
        lines.append("✅ 리밸런싱 매매 필요 종목 없음")

    # 3) ☁️ 구름신호 이슈 (매수신호 / 구름-5% 아래 / 신호가 5% 이내 초근접만)
    cloud_issues = sorted(
        [c for c in cloud_scans if c.triggered or c.below_cloud_minus5 or c.gap_to_signal_pct <= near_threshold_pct],
        key=lambda x: (0 if x.triggered else (1 if x.below_cloud_minus5 else 2), x.gap_to_signal_pct),
    )
    lines.append("")
    if cloud_issues:
        lines.append(f"☁️ 구름신호 도달·초근접 ({len(cloud_issues)}건)")
        for c in cloud_issues:
            px_txt = f"${c.close:,.2f}" if c.currency == "USD" else f"{c.close:,.0f}원"
            sig_txt = f"${c.signal_price:,.2f}" if c.currency == "USD" else f"{c.signal_price:,.0f}원"
            stage_txt = f" · {c.stage}" if c.stage else ""
            lines.append(
                f"  • {c.name}: {px_txt} / 신호가 {sig_txt} ({c.gap_to_signal_pct:+.1f}%, RSI {c.rsi14:.0f}) — {c.status}{stage_txt}"
            )
    else:
        lines.append("☁️ 구름신호 도달·초근접(5%내) 종목 없음")

    # 4) 최근 7일 주간 알림 발생 요약
    lines.append("")
    if recent_alerts:
        sl_cnt = sum(1 for a in recent_alerts if a.signal_type == "STOP_LOSS")
        cl_cnt = sum(1 for a in recent_alerts if a.signal_type == "CLOUD_BUY")
        lines.append(f"🗓️ 최근 7일 알림 이력: 총 {len(recent_alerts)}건 (손절 {sl_cnt}건 / 구름신호 {cl_cnt}건)")
    else:
        lines.append("🗓️ 최근 7일 신규 알림 이력 없음")

    return "\n".join(lines)


def append_dashboard_footer(text: str, dashboard_url: Optional[str] = None) -> str:
    """DASHBOARD_URL이 설정되어 있으면 텔레그램 메시지 하단에 대시보드 링크 첨부."""
    url = (dashboard_url if dashboard_url is not None else os.getenv("DASHBOARD_URL", "")).strip()
    if not url:
        return text
    return f"{text}\n\n📊 실시간 대시보드: {url}"


def send_telegram_message(
    text: str,
    bot_token: Optional[str] = None,
    chat_id: Optional[str] = None,
    dry_run: bool = False,
    dashboard_url: Optional[str] = None,
) -> bool:
    """텔레그램 봇 API로 메시지 발송 (4000자 초과 시 자동 분할)."""
    final_text = append_dashboard_footer(text, dashboard_url=dashboard_url)
    if dry_run:
        print("\n[DRY-RUN TELEGRAM MESSAGE]\n" + final_text + "\n")
        return True

    token = (bot_token or os.getenv("TELEGRAM_BOT_TOKEN", "")).strip()
    cid = (chat_id or os.getenv("TELEGRAM_CHAT_ID", "")).strip()
    if not token or not cid:
        raise ValueError("TELEGRAM_BOT_TOKEN 및 TELEGRAM_CHAT_ID 환경변수가 필요합니다.")

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    chunks = [final_text[i : i + TELEGRAM_MAX_LEN] for i in range(0, len(final_text), TELEGRAM_MAX_LEN)]
    for chunk in chunks:
        resp = requests.post(
            url,
            json={"chat_id": cid, "text": chunk, "disable_web_page_preview": True},
            timeout=15,
        )
        resp.raise_for_status()
    return True
