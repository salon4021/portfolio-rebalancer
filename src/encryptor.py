# -*- coding: utf-8 -*-
"""HTML 대시보드를 PBKDF2-HMAC-SHA256 + AES-256-GCM으로 암호화해 잠금화면 HTML 생성."""
from __future__ import annotations

import base64
import hashlib
import json
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

PBKDF2_ITERATIONS = 600_000


def encrypt_html_payload(html: str, password: str, iterations: int = PBKDF2_ITERATIONS) -> dict[str, object]:
    """평문 HTML을 PBKDF2-HMAC-SHA256 + AES-256-GCM으로 암호화."""
    if not password:
        raise ValueError("대시보드 암호화 비밀번호가 비어 있습니다.")

    salt = os.urandom(16)
    iv = os.urandom(12)
    key = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations, dklen=32)
    ciphertext = AESGCM(key).encrypt(iv, html.encode("utf-8"), None)

    return {
        "v": 1,
        "iter": iterations,
        "salt": base64.b64encode(salt).decode("ascii"),
        "iv": base64.b64encode(iv).decode("ascii"),
        "ct": base64.b64encode(ciphertext).decode("ascii"),
    }


def decrypt_html_payload(payload: dict[str, object], password: str) -> str:
    """encrypt_html_payload 결과를 복호화 (단위 테스트 및 검증용)."""
    salt = base64.b64decode(str(payload["salt"]))
    iv = base64.b64decode(str(payload["iv"]))
    ct = base64.b64decode(str(payload["ct"]))
    iterations = int(payload["iter"])
    key = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations, dklen=32)
    plain = AESGCM(key).decrypt(iv, ct, None)
    return plain.decode("utf-8")


LOCK_HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>🔒 포트폴리오 콕핏 잠금</title>
<style>
  * { box-sizing: border-box; }
  body {
    margin: 0; min-height: 100vh; display: flex; align-items: center; justify-content: center;
    background: radial-gradient(circle at top right, #172554 0%, #0b1020 55%);
    color: #e2e8f0;
    font-family: 'Pretendard', 'Malgun Gothic', -apple-system, BlinkMacSystemFont, sans-serif;
    padding: 20px;
  }
  .box {
    width: 100%; max-width: 390px; background: rgba(19, 26, 46, 0.96);
    border: 1px solid rgba(148, 163, 184, 0.2); border-radius: 18px;
    padding: 28px 24px; box-shadow: 0 20px 50px rgba(0, 0, 0, 0.45);
  }
  h1 { margin: 0 0 6px; font-size: 20px; font-weight: 800; }
  p { margin: 0 0 20px; font-size: 13px; color: #94a3b8; }
  input[type="password"] {
    width: 100%; padding: 12px 14px; border-radius: 10px;
    border: 1px solid rgba(148, 163, 184, 0.28); background: #0f172a;
    color: #f8fafc; font-size: 15px; outline: none;
  }
  input[type="password"]:focus { border-color: #38bdf8; }
  .row { display: flex; align-items: center; gap: 8px; margin: 12px 0 18px; font-size: 12.5px; color: #cbd5e1; }
  button {
    width: 100%; padding: 12px; border: none; border-radius: 10px;
    background: #38bdf8; color: #082f49; font-size: 15px; font-weight: 800;
    cursor: pointer; transition: opacity 0.15s ease;
  }
  button:disabled { opacity: 0.55; cursor: wait; }
  .err { margin-top: 12px; font-size: 12.5px; color: #f87171; min-height: 18px; }
</style>
</head>
<body>
  <div class="box">
    <h1>🔒 포트폴리오 콕핏</h1>
    <p>AES-256 암호화 보호 중 · 비밀번호를 입력해 열람하세요.</p>
    <form id="unlockForm">
      <input id="pw" type="password" placeholder="비밀번호 입력" autocomplete="current-password" required autofocus />
      <label class="row">
        <input id="remember" type="checkbox" checked />
        <span>이 기기(브라우저)에 비밀번호 기억</span>
      </label>
      <button id="btn" type="submit">잠금 해제</button>
      <div class="err" id="err"></div>
    </form>
  </div>

<script>
const PAYLOAD = __ENCRYPTED_PAYLOAD__;
const STORAGE_KEY = 'portfolio_cockpit_pw_v1';

function b64ToBytes(b64) {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

async function unlock(password) {
  const errEl = document.getElementById('err');
  const btn = document.getElementById('btn');
  errEl.textContent = '';
  btn.disabled = true;
  btn.textContent = '복호화 중...';
  try {
    const enc = new TextEncoder();
    const baseKey = await crypto.subtle.importKey('raw', enc.encode(password), 'PBKDF2', false, ['deriveKey']);
    const aesKey = await crypto.subtle.deriveKey(
      { name: 'PBKDF2', salt: b64ToBytes(PAYLOAD.salt), iterations: PAYLOAD.iter, hash: 'SHA-256' },
      baseKey,
      { name: 'AES-GCM', length: 256 },
      false,
      ['decrypt']
    );
    const plainBuf = await crypto.subtle.decrypt(
      { name: 'AES-GCM', iv: b64ToBytes(PAYLOAD.iv) },
      aesKey,
      b64ToBytes(PAYLOAD.ct)
    );
    const html = new TextDecoder().decode(plainBuf);
    if (document.getElementById('remember').checked) {
      try { localStorage.setItem(STORAGE_KEY, password); } catch (_) {}
    } else {
      try { localStorage.removeItem(STORAGE_KEY); } catch (_) {}
    }
    document.open();
    document.write(html);
    document.close();
  } catch (e) {
    try { localStorage.removeItem(STORAGE_KEY); } catch (_) {}
    errEl.textContent = '비밀번호가 올바르지 않거나 브라우저가 암호화를 지원하지 않습니다.';
    btn.disabled = false;
    btn.textContent = '잠금 해제';
  }
}

document.getElementById('unlockForm').addEventListener('submit', e => {
  e.preventDefault();
  unlock(document.getElementById('pw').value);
});

window.addEventListener('DOMContentLoaded', () => {
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    if (saved) {
      document.getElementById('pw').value = saved;
      unlock(saved);
    }
  } catch (_) {}
});
</script>
</body>
</html>
"""


def build_encrypted_html(plain_html: str, password: str, iterations: int = PBKDF2_ITERATIONS) -> str:
    """평문 HTML을 브라우저 자동 복호화 잠금화면 HTML로 래핑."""
    payload = encrypt_html_payload(plain_html, password, iterations=iterations)
    return LOCK_HTML_TEMPLATE.replace("__ENCRYPTED_PAYLOAD__", json.dumps(payload, separators=(",", ":")))
