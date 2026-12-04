# -*- coding: utf-8 -*-
"""가시성 높은 통합 포트폴리오 · 리밸런싱 · 구름신호 HTML 대시보드 생성기."""
from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
import webbrowser
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

from src.encryptor import build_encrypted_html
from src.market_data import fetch_daily_ohlcv, fetch_prices_for_holdings, get_usd_krw_rate
from src.models import Holding, PortfolioReport, StrategyConfig, WatchItem
from src.portfolio import evaluate_portfolio
from src.sheets_client import create_store_from_env
from src.signals import FutureCloudScanResult, evaluate_future_cloud_dip
from src.taa_regime import assess_current_regime


def build_dashboard_payload(
    report: PortfolioReport,
    cloud_results: list[FutureCloudScanResult],
) -> dict:
    """HTML/JS 렌더링용 직렬화 페이로드 생성."""
    cat_totals = {"투자_국내": 0.0, "투자_미국": 0.0, "투자_코인": 0.0, "현금_안전자산": 0.0}
    acc_totals: dict[str, float] = {}
    holdings_data = []

    for e in report.holdings:
        cat_totals[e.holding.category] = cat_totals.get(e.holding.category, 0.0) + e.value_krw
        acc = e.holding.account or "기타"
        acc_totals[acc] = acc_totals.get(acc, 0.0) + e.value_krw
        holdings_data.append(
            {
                "category": e.holding.category,
                "name": e.holding.name,
                "ticker": e.holding.ticker,
                "account": acc,
                "currency": e.holding.currency,
                "quantity": e.holding.quantity,
                "avg_buy_price": e.holding.avg_buy_price,
                "current_price_native": e.current_price_native,
                "current_price_krw": e.current_price_krw,
                "cost_krw": round(e.cost_krw),
                "value_krw": round(e.value_krw),
                "pnl_krw": round(e.pnl_krw),
                "pnl_pct": round(e.pnl_pct, 2),
                "weight_total": round(e.weight_of_total_pct, 2),
                "weight_invest": round(e.weight_of_invest_pct, 2),
                "target_weight_invest": round(e.holding.target_invest_weight_pct, 2),
                "diff_krw": round(e.diff_krw),
                "suggested_qty": e.suggested_qty,
                "action": e.action,
                "stop_loss_pct": e.effective_stop_loss_pct,
                "is_stop_loss": e.is_stop_loss_triggered,
                "is_investment": e.holding.is_investment,
            }
        )

    # 구름신호: 신호 발생 최우선, 그다음 신호가까지 거리(gap_to_signal_pct) 오름차순
    sorted_clouds = sorted(
        cloud_results,
        key=lambda x: (0 if x.triggered else (1 if x.below_cloud_minus5 else 2), x.gap_to_signal_pct),
    )
    clouds_data = [
        {
            "ticker": c.ticker,
            "name": c.name,
            "category": c.category,
            "currency": c.currency,
            "close": c.close,
            "cloud_min": c.cloud_min,
            "signal_price": c.signal_price,
            "gap_to_signal_pct": c.gap_to_signal_pct,
            "gap_to_cloud_pct": c.gap_to_cloud_pct,
            "rsi14": c.rsi14,
            "bb_lower": c.bb_lower,
            "stoch_k": c.stoch_k,
            "bottom_ok": c.bottom_ok,
            "above_ma60": c.above_ma60,
            "ma60_gap_pct": c.ma60_gap_pct,
            "below_cloud_minus5": c.below_cloud_minus5,
            "oversold": c.oversold,
            "triggered": c.triggered,
            "status": c.status,
            "stage": c.stage,
            "grade": c.grade,
            "as_of_date": c.as_of_date,
        }
        for c in sorted_clouds
    ]

    acc_sorted = sorted(acc_totals.items(), key=lambda kv: kv[1], reverse=True)
    return {
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "as_of_date": report.as_of_date,
        "exchange_rate": round(report.exchange_rate_krw, 2),
        "summary": {
            "total_asset_krw": round(report.total_asset_krw),
            "invest_asset_krw": round(report.invest_asset_krw),
            "cash_asset_krw": round(report.cash_asset_krw),
            "invest_cost_krw": round(report.invest_cost_krw),
            "invest_pnl_krw": round(report.invest_pnl_krw),
            "invest_pnl_pct": round(report.invest_pnl_pct, 2),
            "actual_invest_pct": round(report.actual_invest_ratio_pct, 1),
            "actual_cash_pct": round(report.actual_cash_ratio_pct, 1),
            "applied_invest_pct": round(report.applied_invest_ratio_pct, 1),
            "applied_cash_pct": round(report.applied_cash_ratio_pct, 1),
            "ratio_mode": report.ratio_mode,
            "rebalance_suspended_reason": report.rebalance_suspended_reason,
            "stop_loss_count": sum(1 for h in holdings_data if h["is_stop_loss"]),
            "cloud_buy_count": sum(1 for c in clouds_data if c["triggered"]),
            "cloud_near_count": sum(1 for c in clouds_data if (not c["triggered"]) and c["gap_to_signal_pct"] <= 10.0),
        },
        "regime": {
            "score": report.regime.score,
            "label": report.regime.regime_label,
            "recommended_invest_pct": report.regime.recommended_invest_pct,
            "recommended_cash_pct": report.regime.recommended_cash_pct,
            "reasons": report.regime.reasons,
            "data_sufficient": report.regime.data_sufficient,
        },
        "category_totals": {k: round(v) for k, v in cat_totals.items()},
        "account_totals": [{"account": k, "value": round(v)} for k, v in acc_sorted],
        "holdings": holdings_data,
        "clouds": clouds_data,
    }


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>포트폴리오 · 리밸런싱 · 구름신호 콕핏</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.4/dist/chart.umd.min.js"></script>
<style>
  :root {
    --bg: #0b1020;
    --panel: #131a2e;
    --panel-2: #1a233d;
    --border: rgba(148, 163, 184, 0.16);
    --text: #e2e8f0;
    --muted: #94a3b8;
    --accent: #38bdf8;
    --green: #22c55e;
    --red: #ef4444;
    --amber: #f59e0b;
    --purple: #a78bfa;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: 'Pretendard', 'Malgun Gothic', -apple-system, BlinkMacSystemFont, sans-serif;
    background: radial-gradient(circle at top right, #172554 0%, var(--bg) 45%);
    color: var(--text);
    line-height: 1.5;
  }
  .wrap { max-width: 1420px; margin: 0 auto; padding: 24px 20px 64px; }
  header {
    display: flex; flex-wrap: wrap; justify-content: space-between; align-items: flex-end;
    gap: 12px; margin-bottom: 22px; border-bottom: 1px solid var(--border); padding-bottom: 16px;
  }
  header h1 { margin: 0; font-size: 24px; font-weight: 800; letter-spacing: -0.3px; }
  header .meta { color: var(--muted); font-size: 13px; display: flex; gap: 14px; flex-wrap: wrap; }
  .pill {
    display: inline-flex; align-items: center; gap: 6px; padding: 4px 10px;
    border-radius: 999px; font-size: 12px; font-weight: 600; background: var(--panel-2);
    border: 1px solid var(--border);
  }
  .kpi-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 14px; margin-bottom: 18px; }
  @media (max-width: 1024px) { .kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
  @media (max-width: 600px) { .kpi-grid { grid-template-columns: 1fr; } }
  .card {
    background: linear-gradient(180deg, rgba(26,35,61,0.92), rgba(19,26,46,0.95));
    border: 1px solid var(--border); border-radius: 16px; padding: 18px 20px;
    box-shadow: 0 10px 30px rgba(0,0,0,0.22);
  }
  .kpi-label { font-size: 12px; color: var(--muted); font-weight: 600; text-transform: uppercase; letter-spacing: 0.4px; }
  .kpi-value { font-size: 26px; font-weight: 800; margin-top: 6px; letter-spacing: -0.5px; }
  .kpi-sub { font-size: 13px; color: var(--muted); margin-top: 6px; }
  .pos { color: #4ade80; }
  .neg { color: #f87171; }
  .warn { color: #fbbf24; }
  .accent { color: var(--accent); }

  .regime-bar {
    height: 10px; border-radius: 999px; background: #1e293b; overflow: hidden; margin: 10px 0 8px;
  }
  .regime-fill { height: 100%; border-radius: 999px; transition: width 0.5s ease; }

  .charts-grid { display: grid; grid-template-columns: 1.05fr 1.35fr; gap: 16px; margin-bottom: 20px; }
  @media (max-width: 960px) { .charts-grid { grid-template-columns: 1fr; } }
  .chart-box { position: relative; height: 270px; margin-top: 10px; }

  .section-head {
    display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center;
    gap: 10px; margin-bottom: 14px;
  }
  .section-head h2 { margin: 0; font-size: 18px; font-weight: 700; display: flex; align-items: center; gap: 8px; }
  .filters { display: flex; flex-wrap: wrap; gap: 6px; }
  .btn {
    border: 1px solid var(--border); background: var(--panel-2); color: var(--text);
    padding: 6px 12px; border-radius: 999px; font-size: 12px; font-weight: 600; cursor: pointer;
    transition: all 0.15s ease;
  }
  .btn:hover { border-color: var(--accent); }
  .btn.active { background: var(--accent); color: #082f49; border-color: var(--accent); }

  .table-wrap { overflow-x: auto; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th {
    text-align: left; padding: 10px 10px; color: var(--muted); font-weight: 600;
    border-bottom: 1px solid var(--border); white-space: nowrap; font-size: 12px;
  }
  td { padding: 11px 10px; border-bottom: 1px solid rgba(148,163,184,0.08); white-space: nowrap; }
  tr:hover td { background: rgba(56, 189, 248, 0.05); }
  .num { text-align: right; font-variant-numeric: tabular-nums; }
  .badge {
    display: inline-flex; align-items: center; gap: 4px; padding: 3px 9px;
    border-radius: 999px; font-size: 11.5px; font-weight: 700;
  }
  .b-buy { background: rgba(34, 197, 94, 0.16); color: #4ade80; border: 1px solid rgba(34,197,94,0.35); }
  .b-sell { background: rgba(239, 68, 68, 0.16); color: #f87171; border: 1px solid rgba(239,68,68,0.35); }
  .b-warn { background: rgba(245, 158, 11, 0.16); color: #fbbf24; border: 1px solid rgba(245,158,11,0.35); }
  .b-muted { background: rgba(148, 163, 184, 0.12); color: #cbd5e1; border: 1px solid rgba(148,163,184,0.22); }
  .b-cash { background: rgba(56, 189, 248, 0.14); color: #7dd3fc; border: 1px solid rgba(56,189,248,0.3); }

  .gauge-wrap { display: flex; align-items: center; gap: 8px; min-width: 155px; }
  .gauge-track { flex: 1; height: 7px; border-radius: 999px; background: #1e293b; overflow: hidden; }
  .gauge-bar { height: 100%; border-radius: 999px; }

  .reasons { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
  .reason-tag {
    font-size: 11.5px; padding: 3px 8px; border-radius: 8px;
    background: rgba(15, 23, 42, 0.7); border: 1px solid var(--border); color: #cbd5e1;
  }
  .banner-warn {
    background: rgba(245, 158, 11, 0.14); border: 1px solid rgba(245, 158, 11, 0.4);
    color: #fde68a; border-radius: 12px; padding: 12px 16px; margin-bottom: 16px; font-size: 13px;
  }
  .sub-note { font-size: 11.5px; color: var(--muted); }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>📊 포트폴리오 · 리밸런싱 · 구름신호 콕핏</h1>
      <div class="meta" id="headerMeta"></div>
    </div>
    <div style="display:flex; gap:8px; flex-wrap:wrap;" id="headerBadges"></div>
  </header>

  <div id="suspendBanner"></div>

  <section class="kpi-grid" id="kpiGrid"></section>

  <section class="charts-grid">
    <div class="card">
      <div class="section-head">
        <h2>🥧 전체자산 구성 &amp; 권장 비율</h2>
        <span class="sub-note" id="ratioGapNote"></span>
      </div>
      <div class="chart-box"><canvas id="catChart"></canvas></div>
    </div>
    <div class="card">
      <div class="section-head">
        <h2>🏦 계좌별 자산 현황</h2>
        <span class="sub-note">원화 환산 기준</span>
      </div>
      <div class="chart-box"><canvas id="accChart"></canvas></div>
    </div>
  </section>

  <section class="card" style="margin-bottom: 20px;">
    <div class="section-head">
      <h2>☁️ 구름신호 추적 보드 <span class="sub-note" id="cloudCountNote"></span></h2>
      <div class="filters" id="cloudFilters"></div>
    </div>
    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>종목</th>
            <th class="num">현재가</th>
            <th class="num">미래구름 최저</th>
            <th class="num">신호가(-5%)</th>
            <th>신호가까지 거리</th>
            <th class="num">RSI(14)</th>
            <th>스토캐스틱</th>
            <th>60일선</th>
            <th>과거 백테스트</th>
            <th>상태 / 단계</th>
          </tr>
        </thead>
        <tbody id="cloudTbody"></tbody>
      </table>
    </div>
  </section>

  <section class="card">
    <div class="section-head">
      <h2>⚖️ 보유현황 · 손절 · 리밸런싱</h2>
      <div class="filters" id="holdingFilters"></div>
    </div>
    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>계좌</th>
            <th>종목명</th>
            <th>구분</th>
            <th class="num">수량</th>
            <th class="num">평균매입가</th>
            <th class="num">현재가</th>
            <th class="num">평가금액(원)</th>
            <th class="num">손익률</th>
            <th class="num">전체비중</th>
            <th class="num">목표(투자내)</th>
            <th>리밸런싱 / 손절 상태</th>
          </tr>
        </thead>
        <tbody id="holdingTbody"></tbody>
      </table>
    </div>
  </section>
</div>

<script>
const DATA = __PAYLOAD_JSON__;

const fmtKRW = v => Number(v || 0).toLocaleString('ko-KR') + '원';
const fmtNum = (v, cur) => {
  if (v === null || v === undefined) return '-';
  return cur === 'USD' ? '$' + Number(v).toLocaleString('en-US', {minimumFractionDigits:2, maximumFractionDigits:2})
                       : Number(v).toLocaleString('ko-KR', {maximumFractionDigits:0}) + '원';
};

// Header
document.getElementById('headerMeta').innerHTML =
  `<span>기준일: <b>${DATA.as_of_date}</b></span>
   <span>생성시각: ${DATA.generated_at}</span>
   <span>적용 환율: <b>${DATA.exchange_rate.toLocaleString('ko-KR')}원/USD</b></span>`;

document.getElementById('headerBadges').innerHTML = `
  <span class="pill">☁️ 구름 매수신호 <b class="${DATA.summary.cloud_buy_count > 0 ? 'pos' : ''}">${DATA.summary.cloud_buy_count}건</b></span>
  <span class="pill">🟡 신호가 10%내 근접 <b class="warn">${DATA.summary.cloud_near_count}건</b></span>
  <span class="pill">🚨 손절선 도달 <b class="${DATA.summary.stop_loss_count > 0 ? 'neg' : ''}">${DATA.summary.stop_loss_count}건</b></span>
`;

if (DATA.summary.rebalance_suspended_reason) {
  document.getElementById('suspendBanner').innerHTML =
    `<div class="banner-warn">⚠️ <b>리밸런싱 제안 보류 중:</b> ${DATA.summary.rebalance_suspended_reason}</div>`;
}

// KPI Cards
const s = DATA.summary;
const reg = DATA.regime;
const regColor = reg.score >= 75 ? '#22c55e' : (reg.score >= 45 ? '#f59e0b' : '#ef4444');
const investGap = (s.actual_invest_pct - s.applied_invest_pct).toFixed(1);
const gapTxt = Number(investGap) > 2
  ? `<span class="warn">투자 ${investGap}%p 초과 (현금확보 권장)</span>`
  : (Number(investGap) < -2
    ? `<span class="accent">현금 ${Math.abs(Number(investGap)).toFixed(1)}%p 여유 (매수 여력)</span>`
    : `<span class="pos">권장 비율 범위 이내</span>`);

document.getElementById('kpiGrid').innerHTML = `
  <div class="card">
    <div class="kpi-label">전체 순자산 (청약 제외)</div>
    <div class="kpi-value">${fmtKRW(s.total_asset_krw)}</div>
    <div class="kpi-sub">투자 ${s.actual_invest_pct}% · 현금/안전 ${s.actual_cash_pct}%</div>
  </div>
  <div class="card">
    <div class="kpi-label">투자자산 평가액</div>
    <div class="kpi-value">${fmtKRW(s.invest_asset_krw)}</div>
    <div class="kpi-sub ${s.invest_pnl_krw >= 0 ? 'pos' : 'neg'}">
      ${s.invest_pnl_krw >= 0 ? '+' : ''}${fmtKRW(s.invest_pnl_krw)} (${s.invest_pnl_pct >= 0 ? '+' : ''}${s.invest_pnl_pct}%)
    </div>
  </div>
  <div class="card">
    <div class="kpi-label">현금 · 안전자산</div>
    <div class="kpi-value accent">${fmtKRW(s.cash_asset_krw)}</div>
    <div class="kpi-sub">${gapTxt}</div>
  </div>
  <div class="card">
    <div class="kpi-label">유기적 시장 국면 (TAA)</div>
    <div class="kpi-value" style="color:${regColor}">${reg.label} <span style="font-size:18px">(${reg.score}점)</span></div>
    <div class="regime-bar"><div class="regime-fill" style="width:${reg.score}%; background:${regColor};"></div></div>
    <div class="kpi-sub">권장 투자 <b>${s.applied_invest_pct}%</b> : 현금 <b>${s.applied_cash_pct}%</b></div>
    <div class="reasons">${reg.reasons.map(r => `<span class="reason-tag">${r}</span>`).join('')}</div>
  </div>
`;

document.getElementById('ratioGapNote').innerHTML = `실제 ${s.actual_invest_pct}:${s.actual_cash_pct} vs 권장 ${s.applied_invest_pct}:${s.applied_cash_pct}`;

// Charts
const catLabels = ['국내 주식/ETF', '미국 주식/채권', '가상자산', '현금·안전자산'];
const catVals = [
  DATA.category_totals['투자_국내'] || 0,
  DATA.category_totals['투자_미국'] || 0,
  DATA.category_totals['투자_코인'] || 0,
  DATA.category_totals['현금_안전자산'] || 0
];
new Chart(document.getElementById('catChart'), {
  type: 'doughnut',
  data: {
    labels: catLabels,
    datasets: [{ data: catVals, backgroundColor: ['#38bdf8', '#a78bfa', '#f59e0b', '#22c55e'], borderWidth: 0 }]
  },
  options: {
    responsive: true, maintainAspectRatio: false, cutout: '62%',
    plugins: {
      legend: { position: 'right', labels: { color: '#cbd5e1', font: { size: 12 }, padding: 14 } },
      tooltip: { callbacks: { label: ctx => `${ctx.label}: ${fmtKRW(ctx.raw)} (${(ctx.raw / Math.max(1, s.total_asset_krw) * 100).toFixed(1)}%)` } }
    }
  }
});

new Chart(document.getElementById('accChart'), {
  type: 'bar',
  data: {
    labels: DATA.account_totals.map(a => a.account),
    datasets: [{
      label: '평가금액(원)',
      data: DATA.account_totals.map(a => a.value),
      backgroundColor: '#38bdf8', borderRadius: 8, maxBarThickness: 30
    }]
  },
  options: {
    indexAxis: 'y', responsive: true, maintainAspectRatio: false,
    plugins: { legend: { display: false }, tooltip: { callbacks: { label: ctx => fmtKRW(ctx.raw) } } },
    scales: {
      x: { ticks: { color: '#94a3b8', callback: v => (v/10000).toLocaleString() + '만' }, grid: { color: 'rgba(148,163,184,0.08)' } },
      y: { ticks: { color: '#e2e8f0', font: { weight: 'bold' } }, grid: { display: false } }
    }
  }
});

// Cloud Watchlist Table
let cloudFilter = 'ALL';
const cloudFilterDefs = [
  { id: 'ALL', label: `전체 (${DATA.clouds.length})` },
  { id: 'BUY', label: `🟢 매수신호 (${DATA.summary.cloud_buy_count})` },
  { id: 'NEAR', label: `🟡 10%내 근접 (${DATA.summary.cloud_near_count})` },
  { id: 'KR', label: '국내' },
  { id: 'US', label: '미국' },
];
function renderCloudFilters() {
  document.getElementById('cloudFilters').innerHTML = cloudFilterDefs.map(f =>
    `<button class="btn ${cloudFilter === f.id ? 'active' : ''}" onclick="setCloudFilter('${f.id}')">${f.label}</button>`
  ).join('');
}
function setCloudFilter(f) { cloudFilter = f; renderCloudFilters(); renderClouds(); }
document.getElementById('cloudCountNote').textContent = `(${DATA.clouds.length}종목 · 미래구름 -5% + 과매도)`;

function renderClouds() {
  const rows = DATA.clouds.filter(c => {
    if (cloudFilter === 'BUY') return c.triggered;
    if (cloudFilter === 'NEAR') return c.gap_to_signal_pct <= 10.0;
    if (cloudFilter === 'KR') return c.category === '투자_국내';
    if (cloudFilter === 'US') return c.category === '투자_미국';
    return true;
  });
  document.getElementById('cloudTbody').innerHTML = rows.map(c => {
    // 0% 이하(도달) -> 100%, +40% 이상 -> 5%
    const proximity = Math.max(5, Math.min(100, 100 - Math.max(0, c.gap_to_signal_pct) * 2.5));
    const barColor = c.triggered ? '#22c55e' : (c.gap_to_signal_pct <= 5 ? '#f59e0b' : (c.gap_to_signal_pct <= 15 ? '#38bdf8' : '#475569'));
    const statusBadge = c.triggered
      ? `<span class="badge b-buy">${c.status}${c.stage ? ' · ' + c.stage : ''}</span>`
      : (c.below_cloud_minus5
        ? `<span class="badge b-warn">${c.status}</span>`
        : `<span class="badge b-muted">대기</span>`);
    const stochTxt = c.bottom_ok
      ? `<span class="pos">${c.stoch_k} 바닥확인✅</span>`
      : (c.stoch_k < 20 ? `<span class="warn">${c.stoch_k} 바닥권</span>` : `<span class="sub-note">${c.stoch_k}</span>`);
    const ma60Txt = c.above_ma60
      ? `<span class="pos">위 (+${c.ma60_gap_pct}%)</span>`
      : `<span class="neg">아래 (${c.ma60_gap_pct}%)</span>`;
    return `<tr>
      <td><b>${c.name}</b> <span class="sub-note">${c.ticker}</span></td>
      <td class="num">${fmtNum(c.close, c.currency)}</td>
      <td class="num">${fmtNum(c.cloud_min, c.currency)}</td>
      <td class="num accent"><b>${fmtNum(c.signal_price, c.currency)}</b></td>
      <td>
        <div class="gauge-wrap">
          <div class="gauge-track"><div class="gauge-bar" style="width:${proximity}%; background:${barColor};"></div></div>
          <span style="min-width:52px; text-align:right; font-weight:700; color:${barColor}">${c.gap_to_signal_pct >= 0 ? '+' : ''}${c.gap_to_signal_pct}%</span>
        </div>
      </td>
      <td class="num ${c.rsi14 <= 30 ? 'pos' : ''}">${c.rsi14}</td>
      <td>${stochTxt}</td>
      <td>${ma60Txt}</td>
      <td class="sub-note">${c.grade}</td>
      <td>${statusBadge}</td>
    </tr>`;
  }).join('') || `<tr><td colspan="10" style="text-align:center; color:var(--muted); padding:24px;">조건에 해당하는 관심종목이 없습니다.</td></tr>`;
}

// Holdings Table
let holdFilter = 'ALL';
const accounts = [...new Set(DATA.holdings.map(h => h.account))];
function renderHoldFilters() {
  const defs = [
    { id: 'ALL', label: `전체 (${DATA.holdings.length})` },
    { id: 'SL', label: `🚨 손절검토 (${DATA.summary.stop_loss_count})` },
    { id: 'INVEST', label: '투자자산만' },
    { id: 'CASH', label: '현금·안전만' },
    ...accounts.map(a => ({ id: 'ACC:' + a, label: a }))
  ];
  document.getElementById('holdingFilters').innerHTML = defs.map(f =>
    `<button class="btn ${holdFilter === f.id ? 'active' : ''}" onclick="setHoldFilter('${f.id}')">${f.label}</button>`
  ).join('');
}
function setHoldFilter(f) { holdFilter = f; renderHoldFilters(); renderHoldings(); }

function renderHoldings() {
  const rows = DATA.holdings.filter(h => {
    if (holdFilter === 'SL') return h.is_stop_loss;
    if (holdFilter === 'INVEST') return h.is_investment;
    if (holdFilter === 'CASH') return !h.is_investment;
    if (holdFilter.startsWith('ACC:')) return h.account === holdFilter.slice(4);
    return true;
  });
  document.getElementById('holdingTbody').innerHTML = rows.map(h => {
    let badge = `<span class="badge b-muted">${h.action}</span>`;
    if (h.action === '손절검토') badge = `<span class="badge b-sell">🚨 손절검토 (매수금지 · 기준 ${h.stop_loss_pct}%)</span>`;
    else if (h.action === '매수') badge = `<span class="badge b-buy">매수 ${h.suggested_qty} (+${fmtKRW(h.diff_krw)})</span>`;
    else if (h.action === '매도') badge = `<span class="badge b-warn">매도 ${Math.abs(h.suggested_qty)} (${fmtKRW(h.diff_krw)})</span>`;
    else if (h.action === '현금') badge = `<span class="badge b-cash">현금·안전</span>`;

    const pnlCls = !h.is_investment ? 'sub-note' : (h.pnl_pct >= 0 ? 'pos' : 'neg');
    const pnlTxt = !h.is_investment ? '-' : `${h.pnl_pct >= 0 ? '+' : ''}${h.pnl_pct}%`;
    return `<tr>
      <td><span class="pill">${h.account}</span></td>
      <td><b>${h.name}</b> <span class="sub-note">${h.ticker}</span></td>
      <td class="sub-note">${h.category}</td>
      <td class="num">${Number(h.quantity).toLocaleString()}</td>
      <td class="num">${fmtNum(h.avg_buy_price, h.currency)}</td>
      <td class="num">${fmtNum(h.current_price_native, h.currency)}</td>
      <td class="num"><b>${fmtKRW(h.value_krw)}</b></td>
      <td class="num ${pnlCls}"><b>${pnlTxt}</b></td>
      <td class="num">${h.weight_total}%</td>
      <td class="num">${h.is_investment ? h.target_weight_invest + '%' : '-'}</td>
      <td>${badge}</td>
    </tr>`;
  }).join('');
}

renderCloudFilters();
renderClouds();
renderHoldFilters();
renderHoldings();
</script>
</body>
</html>
"""


def generate_dashboard(
    holdings: list[Holding],
    watchlist: list[WatchItem],
    config: StrategyConfig,
    output_path: Path,
    open_browser: bool = False,
    encrypt_password: Optional[str] = None,
) -> Path:
    fx = get_usd_krw_rate()
    prices = fetch_prices_for_holdings(holdings)
    regime = assess_current_regime()
    report = evaluate_portfolio(holdings, prices, fx, config, regime)

    cloud_results: list[FutureCloudScanResult] = []
    for item in watchlist:
        if not item.enabled:
            continue
        ohlcv = fetch_daily_ohlcv(item.ticker, item.category, period_days=160)
        res = evaluate_future_cloud_dip(item, ohlcv)
        if res is not None:
            cloud_results.append(res)

    payload = build_dashboard_payload(report, cloud_results)
    html = HTML_TEMPLATE.replace("__PAYLOAD_JSON__", json.dumps(payload, ensure_ascii=False))
    if encrypt_password:
        html = build_encrypted_html(html, encrypt_password)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(html, encoding="utf-8")

    if open_browser:
        webbrowser.open(output_path.resolve().as_uri())
    return output_path


def main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="포트폴리오·리밸런싱·구름신호 대시보드 생성기")
    parser.add_argument("--out", default="dashboard.html", help="출력 HTML 파일 경로")
    parser.add_argument("--open", action="store_true", help="생성 후 브라우저 자동 열기")
    parser.add_argument(
        "--encrypt",
        action="store_true",
        help="DASHBOARD_PASSWORD 환경변수로 AES-256 암호화된 잠금화면 HTML 출력 (GitHub Pages용)",
    )
    parser.add_argument("--password", default="", help="--encrypt 시 직접 비밀번호 지정 (생략 시 DASHBOARD_PASSWORD 사용)")
    args = parser.parse_args()

    pw: Optional[str] = None
    if args.encrypt:
        pw = (args.password or os.getenv("DASHBOARD_PASSWORD", "")).strip()
        if not pw:
            raise ValueError("--encrypt 사용 시 DASHBOARD_PASSWORD 환경변수 또는 --password가 필요합니다.")

    store = create_store_from_env()
    out = generate_dashboard(
        holdings=store.load_holdings(),
        watchlist=store.load_watchlist(),
        config=store.load_config(),
        output_path=Path(args.out),
        open_browser=args.open,
        encrypt_password=pw,
    )
    mode_lbl = "암호화(AES-256)" if pw else "평문"
    print(f"대시보드 생성 완료 [{mode_lbl}]: {out.resolve()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
