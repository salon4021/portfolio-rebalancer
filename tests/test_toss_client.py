# -*- coding: utf-8 -*-
"""토스증권 OpenAPI 클라이언트 단위 테스트."""
from __future__ import annotations

import json
import os
import sys
import time
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import MagicMock, call, patch

import pandas as pd

# 프로젝트 루트를 sys.path에 추가
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import toss_client as _toss_mod
from src.toss_client import TossClient


def _make_client(client_id: str = "test_id", secret: str = "test_sec") -> TossClient:
    """환경변수를 패치해 설정된 클라이언트를 생성."""
    with patch.dict(os.environ, {"TOSS_CLIENT_ID": client_id, "TOSS_CLIENT_SECRET": secret}):
        return TossClient()


class TestIsConfigured(unittest.TestCase):
    def test_configured_with_env(self) -> None:
        c = _make_client("id1", "sec1")
        self.assertTrue(c.is_configured())

    def test_not_configured_empty(self) -> None:
        with patch.dict(os.environ, {"TOSS_CLIENT_ID": "", "TOSS_CLIENT_SECRET": ""}):
            c = TossClient()
        self.assertFalse(c.is_configured())

    def test_configured_via_config_file(self, tmp_path=None) -> None:
        import tempfile
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump({"client_id": "file_id", "client_secret": "file_sec"}, f)
            fname = f.name
        try:
            with patch.dict(os.environ, {"TOSS_CLIENT_ID": "", "TOSS_CLIENT_SECRET": "", "TOSS_CONFIG_FILE": fname}):
                c = TossClient()
            self.assertTrue(c.is_configured())
            self.assertEqual(c._client_id, "file_id")
        finally:
            os.unlink(fname)


class TestSymbolNormalization(unittest.TestCase):
    """get_prices 호출 시 .KS/.KQ 접미사를 제거하고 결과를 원본 심볼로 매핑."""

    def _mock_token(self, client: TossClient) -> None:
        client._token = "tok"
        client._token_expires_at = time.time() + 9999

    def test_ks_suffix_stripped(self) -> None:
        c = _make_client()
        self._mock_token(c)
        raw_response = {
            "data": [{"symbol": "005930", "lastPrice": 70000.0}]
        }
        with patch("requests.get") as mock_get:
            mock_get.return_value = MagicMock(status_code=200, json=lambda: raw_response)
            mock_get.return_value.raise_for_status = lambda: None
            result = c.get_prices(["005930.KS"])
        self.assertEqual(result.get("005930.KS"), 70000.0)

    def test_kq_suffix_stripped(self) -> None:
        c = _make_client()
        self._mock_token(c)
        raw_response = {
            "data": [{"symbol": "035720", "lastPrice": 50000.0}]
        }
        with patch("requests.get") as mock_get:
            mock_get.return_value = MagicMock(status_code=200, json=lambda: raw_response)
            mock_get.return_value.raise_for_status = lambda: None
            result = c.get_prices(["035720.KQ"])
        self.assertEqual(result.get("035720.KQ"), 50000.0)

    def test_us_symbol_unchanged(self) -> None:
        c = _make_client()
        self._mock_token(c)
        raw_response = {
            "data": [{"symbol": "AAPL", "lastPrice": 220.0}]
        }
        with patch("requests.get") as mock_get:
            mock_get.return_value = MagicMock(status_code=200, json=lambda: raw_response)
            mock_get.return_value.raise_for_status = lambda: None
            result = c.get_prices(["AAPL"])
        self.assertEqual(result.get("AAPL"), 220.0)


class TestTokenRefreshOn401(unittest.TestCase):
    """401 응답 시 토큰 캐시를 비우고 1회 재발급 후 재시도."""

    def test_401_triggers_reissue_and_retry(self) -> None:
        c = _make_client()
        c._token = "old_token"
        c._token_expires_at = time.time() + 9999

        success_data = {"data": [{"symbol": "AAPL", "lastPrice": 100.0}]}

        resp_401 = MagicMock(status_code=401)
        resp_401.raise_for_status.side_effect = None

        resp_ok = MagicMock(status_code=200)
        resp_ok.raise_for_status = lambda: None
        resp_ok.json.return_value = success_data

        token_resp = MagicMock(status_code=200)
        token_resp.raise_for_status = lambda: None
        token_resp.json.return_value = {"access_token": "new_token", "expires_in": 3600}

        with patch("requests.get", side_effect=[resp_401, resp_ok]) as mock_get, \
             patch("requests.post", return_value=token_resp):
            result = c.get_prices(["AAPL"])

        self.assertEqual(result.get("AAPL"), 100.0)
        # 401 후 재발급 완료 → 새 토큰이 채워져 있어야 함
        self.assertEqual(c._token, "new_token")

    def test_401_invalidates_old_token(self) -> None:
        c = _make_client()
        c._token = "old_token"
        c._token_expires_at = time.time() + 9999

        resp_401 = MagicMock(status_code=401)
        resp_401.raise_for_status.side_effect = None

        resp_ok = MagicMock(status_code=200)
        resp_ok.raise_for_status = lambda: None
        resp_ok.json.return_value = {"data": []}

        token_resp = MagicMock(status_code=200)
        token_resp.raise_for_status = lambda: None
        token_resp.json.return_value = {"access_token": "new_tok", "expires_in": 3600}

        with patch("requests.get", side_effect=[resp_401, resp_ok]), \
             patch("requests.post", return_value=token_resp):
            c.get_prices(["AAPL"])

        self.assertEqual(c._token, "new_tok")


class TestGetPricesResponseParsing(unittest.TestCase):
    """다양한 응답 구조에서 가격을 올바르게 파싱."""

    def _mock_token(self, client: TossClient) -> None:
        client._token = "tok"
        client._token_expires_at = time.time() + 9999

    def test_last_price_field(self) -> None:
        c = _make_client(); self._mock_token(c)
        body = {"result": [{"symbol": "X", "lastPrice": 1.5}]}
        with patch("requests.get") as mg:
            mg.return_value = MagicMock(status_code=200, json=lambda: body)
            mg.return_value.raise_for_status = lambda: None
            r = c.get_prices(["X"])
        self.assertEqual(r["X"], 1.5)

    def test_price_field(self) -> None:
        c = _make_client(); self._mock_token(c)
        body = {"data": [{"symbol": "Y", "price": 2.0}]}
        with patch("requests.get") as mg:
            mg.return_value = MagicMock(status_code=200, json=lambda: body)
            mg.return_value.raise_for_status = lambda: None
            r = c.get_prices(["Y"])
        self.assertEqual(r["Y"], 2.0)

    def test_close_field(self) -> None:
        c = _make_client(); self._mock_token(c)
        body = {"data": [{"symbol": "Z", "close": 3.0}]}
        with patch("requests.get") as mg:
            mg.return_value = MagicMock(status_code=200, json=lambda: body)
            mg.return_value.raise_for_status = lambda: None
            r = c.get_prices(["Z"])
        self.assertEqual(r["Z"], 3.0)

    def test_missing_symbol_returns_none(self) -> None:
        c = _make_client(); self._mock_token(c)
        body = {"data": []}
        with patch("requests.get") as mg:
            mg.return_value = MagicMock(status_code=200, json=lambda: body)
            mg.return_value.raise_for_status = lambda: None
            r = c.get_prices(["MISSING"])
        self.assertIsNone(r["MISSING"])

    def test_batch_splits_at_20(self) -> None:
        """21개 심볼이면 2번 호출."""
        c = _make_client(); self._mock_token(c)
        symbols = [f"S{i:02d}" for i in range(21)]
        empty_body = {"data": []}
        with patch("requests.get") as mg:
            mg.return_value = MagicMock(status_code=200, json=lambda: empty_body)
            mg.return_value.raise_for_status = lambda: None
            c.get_prices(symbols)
        self.assertEqual(mg.call_count, 2)


class TestGetUsdKrwRate(unittest.TestCase):
    def test_rate_parsed_from_result_data(self) -> None:
        c = _make_client()
        c._token = "tok"; c._token_expires_at = time.time() + 9999
        body = {"result": {"data": {"rate": 1350.5}}}
        with patch("requests.get") as mg:
            mg.return_value = MagicMock(status_code=200, json=lambda: body)
            mg.return_value.raise_for_status = lambda: None
            rate = c.get_usd_krw_rate()
        self.assertEqual(rate, 1350.5)

    def test_rate_parsed_from_data(self) -> None:
        c = _make_client()
        c._token = "tok"; c._token_expires_at = time.time() + 9999
        body = {"data": {"rate": 1380.0}}
        with patch("requests.get") as mg:
            mg.return_value = MagicMock(status_code=200, json=lambda: body)
            mg.return_value.raise_for_status = lambda: None
            rate = c.get_usd_krw_rate()
        self.assertEqual(rate, 1380.0)

    def test_unconfigured_returns_none(self) -> None:
        with patch.dict(os.environ, {"TOSS_CLIENT_ID": "", "TOSS_CLIENT_SECRET": ""}):
            c = TossClient()
        self.assertIsNone(c.get_usd_krw_rate())


class TestFetchDailyOhlcvOverwrite(unittest.TestCase):
    """토스 현재가가 있으면 마지막 봉 Close/High/Low를 덮어쓴다."""

    def test_last_candle_overwritten(self) -> None:
        from src import market_data

        dates = pd.date_range("2024-01-01", periods=5, freq="D")
        df_hist = pd.DataFrame(
            {"Open": [100]*5, "High": [105]*5, "Low": [95]*5, "Close": [100]*5, "Volume": [1000]*5},
            index=dates,
        )

        toss_mock = MagicMock()
        toss_mock.is_configured.return_value = True
        toss_mock.get_prices.return_value = {"AAPL": 150.0}

        with patch.object(market_data._toss_mod, "get_client", return_value=toss_mock), \
             patch("yfinance.Ticker") as mock_yf:
            mock_ticker = MagicMock()
            mock_ticker.history.return_value = df_hist
            mock_yf.return_value = mock_ticker

            result = market_data.fetch_daily_ohlcv("AAPL", "투자_미국")

        last = result.iloc[-1]
        self.assertEqual(last["Close"], 150.0)
        self.assertEqual(last["High"], 150.0)  # 기존 High(105) < 150이므로 덮어씀
        self.assertEqual(last["Low"], 95.0)    # Low(95) < 150이므로 유지

    def test_index_symbol_not_overwritten(self) -> None:
        from src import market_data

        dates = pd.date_range("2024-01-01", periods=3, freq="D")
        df_hist = pd.DataFrame(
            {"Open": [100]*3, "High": [105]*3, "Low": [95]*3, "Close": [100]*3, "Volume": [1000]*3},
            index=dates,
        )

        toss_mock = MagicMock()
        toss_mock.is_configured.return_value = True

        with patch.object(market_data._toss_mod, "get_client", return_value=toss_mock), \
             patch("yfinance.Ticker") as mock_yf:
            mock_ticker = MagicMock()
            mock_ticker.history.return_value = df_hist
            mock_yf.return_value = mock_ticker

            result = market_data.fetch_daily_ohlcv("^GSPC", "투자_미국")

        # get_prices는 호출되지 않아야 함
        toss_mock.get_prices.assert_not_called()
        self.assertEqual(result.iloc[-1]["Close"], 100.0)


class TestAllowedPathEnforcement(unittest.TestCase):
    """주문 경로 등 허용되지 않는 경로 호출 시 ValueError."""

    def test_order_path_raises(self) -> None:
        c = _make_client()
        c._token = "tok"; c._token_expires_at = time.time() + 9999
        with self.assertRaises(ValueError):
            c._get("/api/v1/orders", {})


    def test_shared_token_cache_reuse_avoids_refetch(self):
        import datetime, tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "toss_token.json"
            exp = (datetime.datetime.now().astimezone() + datetime.timedelta(minutes=30)).isoformat()
            cache_path.write_text(json.dumps({"access_token": "shared-tok", "expires": exp}), encoding="utf-8")

            env = {
                "TOSS_CLIENT_ID": "cid",
                "TOSS_CLIENT_SECRET": "csec",
                "TOSS_TOKEN_CACHE_FILE": str(cache_path),
            }
            with patch.dict(os.environ, env, clear=True):
                c = TossClient()
                with patch("src.toss_client.requests.post") as mock_post:
                    self.assertTrue(c._ensure_token())
                    self.assertEqual(c._token, "shared-tok")
                    mock_post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
