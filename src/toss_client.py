# -*- coding: utf-8 -*-
"""토스증권 OpenAPI 조회 전용 클라이언트 (GET only)."""
from __future__ import annotations

import datetime
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Optional

import requests

_BASE_URL = "https://openapi.tossinvest.com"
_ALLOWED_GET_PATHS = {"/api/v1/prices", "/api/v1/exchange-rate"}
_TOKEN_URL = f"{_BASE_URL}/oauth2/token"
_RATE_LIMIT_INTERVAL = 1.0  # seconds between calls
_TOKEN_BUFFER_SECS = 120


class TossClient:
    def __init__(self) -> None:
        self._client_id: Optional[str] = None
        self._client_secret: Optional[str] = None
        self._token: Optional[str] = None
        self._token_expires_at: float = 0.0
        self._token_cache_file: Optional[Path] = None
        self._last_call_time: float = 0.0
        self._load_credentials()

    def _load_credentials(self) -> None:
        cache_env = os.environ.get("TOSS_TOKEN_CACHE_FILE", "").strip()
        if cache_env:
            self._token_cache_file = Path(cache_env)

        cid = os.environ.get("TOSS_CLIENT_ID", "").strip()
        csec = os.environ.get("TOSS_CLIENT_SECRET", "").strip()
        if cid and csec:
            self._client_id = cid
            self._client_secret = csec
            return
        cfg_file = os.environ.get("TOSS_CONFIG_FILE", "").strip()
        if cfg_file:
            cfg_path = Path(cfg_file)
            if self._token_cache_file is None:
                # Aside toss_readonly.ps1과 동일한 디렉터리의 toss_token.json 공유
                self._token_cache_file = cfg_path.parent / "toss_token.json"
            try:
                with open(cfg_path, encoding="utf-8") as f:
                    data = json.load(f)
                self._client_id = data.get("client_id", "").strip() or None
                self._client_secret = data.get("client_secret", "").strip() or None
            except Exception:
                pass

    def _read_shared_token_cache(self) -> Optional[tuple[str, float]]:
        """Aside toss_readonly.ps1과 공유하는 toss_token.json에서 유효한 토큰 읽기."""
        if not self._token_cache_file or not self._token_cache_file.exists():
            return None
        try:
            data = json.loads(self._token_cache_file.read_text(encoding="utf-8-sig"))
            tok = str(data.get("access_token", "")).strip()
            exp_raw = str(data.get("expires", "")).strip()
            if not tok or not exp_raw:
                return None
            exp_dt = datetime.datetime.fromisoformat(exp_raw.replace("Z", "+00:00"))
            exp_ts = exp_dt.timestamp()
            if time.time() < exp_ts - _TOKEN_BUFFER_SECS:
                return tok, exp_ts - _TOKEN_BUFFER_SECS
        except Exception:
            pass
        return None

    def _write_shared_token_cache(self, token: str, expires_in: int) -> None:
        """공유 toss_token.json에 원자적으로 저장 (Aside와 동일 스키마)."""
        if not self._token_cache_file:
            return
        try:
            exp_dt = datetime.datetime.now().astimezone() + datetime.timedelta(seconds=expires_in)
            payload = {"access_token": token, "expires": exp_dt.isoformat()}
            parent = self._token_cache_file.parent
            parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(dir=str(parent), prefix=".toss_tok_", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(payload, f)
                os.replace(tmp_name, self._token_cache_file)
            except Exception:
                try:
                    os.remove(tmp_name)
                except OSError:
                    pass
        except Exception:
            pass

    def is_configured(self) -> bool:
        return bool(self._client_id and self._client_secret)

    def _fetch_token(self) -> bool:
        if not self.is_configured():
            return False
        try:
            resp = requests.post(
                _TOKEN_URL,
                data={
                    "grant_type": "client_credentials",
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                },
                timeout=10,
            )
            resp.raise_for_status()
            body = resp.json()
            token = body.get("access_token")
            expires_in = int(body.get("expires_in", 3600))
            if not token:
                return False
            self._token = token
            self._token_expires_at = time.time() + expires_in - _TOKEN_BUFFER_SECS
            self._write_shared_token_cache(token, expires_in)
            return True
        except Exception:
            return False

    def _ensure_token(self) -> bool:
        if self._token and time.time() < self._token_expires_at:
            return True
        cached = self._read_shared_token_cache()
        if cached:
            self._token, self._token_expires_at = cached
            return True
        self._token = None
        return self._fetch_token()

    def _invalidate_token(self) -> None:
        self._token = None
        self._token_expires_at = 0.0

    def _rate_limit_wait(self) -> None:
        elapsed = time.time() - self._last_call_time
        if elapsed < _RATE_LIMIT_INTERVAL:
            time.sleep(_RATE_LIMIT_INTERVAL - elapsed)
        self._last_call_time = time.time()

    def _get(self, path: str, params: dict) -> Optional[dict]:
        if path not in _ALLOWED_GET_PATHS:
            raise ValueError(f"허용되지 않는 경로: {path}")
        if not self._ensure_token():
            return None
        self._rate_limit_wait()
        try:
            resp = requests.get(
                f"{_BASE_URL}{path}",
                headers={"Authorization": f"Bearer {self._token}"},
                params=params,
                timeout=10,
            )
            if resp.status_code == 401:
                old_tok = self._token
                self._invalidate_token()
                # 다른 프로세스(Aside)가 이미 새 토큰을 캐시에 썼는지 먼저 확인
                cached = self._read_shared_token_cache()
                if cached and cached[0] != old_tok:
                    self._token, self._token_expires_at = cached
                elif not self._fetch_token():
                    return None
                self._rate_limit_wait()
                resp = requests.get(
                    f"{_BASE_URL}{path}",
                    headers={"Authorization": f"Bearer {self._token}"},
                    params=params,
                    timeout=10,
                )
            resp.raise_for_status()
            return resp.json()
        except requests.HTTPError as exc:
            code = exc.response.status_code if exc.response is not None else "HTTP"
            print(f"[TossClient] {path} 호출 실패 (status={code})", file=sys.stderr)
            return None
        except Exception as exc:
            print(f"[TossClient] {path} 호출 오류 ({type(exc).__name__})", file=sys.stderr)
            return None

    def get_usd_krw_rate(self) -> Optional[float]:
        """USD/KRW 환율 조회."""
        body = self._get("/api/v1/exchange-rate", {"baseCurrency": "USD", "quoteCurrency": "KRW"})
        if not body:
            return None
        # 응답 구조 유연 파싱: result.data.rate / data.rate / rate / result.rate
        for path in [
            lambda b: b["result"]["data"]["rate"],
            lambda b: b["data"]["rate"],
            lambda b: b["result"]["rate"],
            lambda b: b["rate"],
        ]:
            try:
                val = path(body)
                if val is not None:
                    return float(val)
            except (KeyError, TypeError):
                continue
        return None

    def get_prices(self, symbols: list[str]) -> dict[str, Optional[float]]:
        """심볼 목록의 현재가 일괄 조회 (20개씩 배치)."""
        if not symbols:
            return {}

        # .KS/.KQ 제거 후 원본 심볼 → API 심볼 매핑
        def _strip_suffix(s: str) -> str:
            return re.sub(r"\.(KS|KQ)$", "", s.strip().upper())

        orig_to_api: dict[str, str] = {s: _strip_suffix(s) for s in symbols}
        api_to_orig: dict[str, list[str]] = {}
        for orig, api_sym in orig_to_api.items():
            api_to_orig.setdefault(api_sym, []).append(orig)

        result: dict[str, Optional[float]] = {s: None for s in symbols}
        api_symbols = list(api_to_orig.keys())
        batch_size = 20

        for i in range(0, len(api_symbols), batch_size):
            batch = api_symbols[i : i + batch_size]
            body = self._get("/api/v1/prices", {"symbols": ",".join(batch)})
            if not body:
                continue
            # 응답 구조 유연 파싱
            items: list = []
            for key in ("result", "data"):
                val = body.get(key)
                if isinstance(val, list):
                    items = val
                    break
                if isinstance(val, dict):
                    inner = val.get("data") or val.get("result")
                    if isinstance(inner, list):
                        items = inner
                        break
            if not items and isinstance(body, list):
                items = body

            for item in items:
                if not isinstance(item, dict):
                    continue
                sym = str(item.get("symbol", "")).upper()
                price_val: Optional[float] = None
                for field in ("lastPrice", "last_price", "price", "close", "Close"):
                    raw = item.get(field)
                    if raw is not None:
                        try:
                            price_val = float(raw)
                            break
                        except (ValueError, TypeError):
                            continue
                if sym in api_to_orig and price_val is not None:
                    for orig_sym in api_to_orig[sym]:
                        result[orig_sym] = price_val

        return result


# 모듈 레벨 싱글턴
_client: Optional[TossClient] = None


def get_client() -> TossClient:
    global _client
    if _client is None:
        _client = TossClient()
    return _client
