# -*- coding: utf-8 -*-
"""AES-256-GCM 대시보드 암호화 및 텔레그램 대시보드 링크 첨부 단위 테스트."""
from __future__ import annotations

import json
import re
import unittest

from cryptography.exceptions import InvalidTag

from src.encryptor import build_encrypted_html, decrypt_html_payload, encrypt_html_payload
from src.notifier import append_dashboard_footer


class TestEncryptor(unittest.TestCase):
    def test_encrypt_decrypt_roundtrip_and_wrong_password(self) -> None:
        plain = "<html><body><h1>내 계좌 99,802,550원</h1></body></html>"
        payload = encrypt_html_payload(plain, "my-secret-pw", iterations=10_000)

        self.assertEqual(payload["v"], 1)
        self.assertEqual(payload["iter"], 10_000)
        self.assertNotIn("99,802,550", json.dumps(payload))

        decrypted = decrypt_html_payload(payload, "my-secret-pw")
        self.assertEqual(decrypted, plain)

        with self.assertRaises(InvalidTag):
            decrypt_html_payload(payload, "wrong-password")

    def test_build_encrypted_html_hides_plaintext(self) -> None:
        secret_text = "총자산 99,802,550원 삼성전자"
        plain_html = f"<!DOCTYPE html><html><body>{secret_text}</body></html>"
        wrapped = build_encrypted_html(plain_html, "test1234", iterations=10_000)

        self.assertIn("포트폴리오 콕핏", wrapped)
        self.assertIn("crypto.subtle.decrypt", wrapped)
        self.assertNotIn("99,802,550", wrapped)
        self.assertNotIn("삼성전자", wrapped)

        m = re.search(r"const PAYLOAD = (\{.*?\});", wrapped)
        self.assertIsNotNone(m)
        assert m is not None
        payload = json.loads(m.group(1))
        self.assertEqual(decrypt_html_payload(payload, "test1234"), plain_html)

    def test_empty_password_rejected(self) -> None:
        with self.assertRaises(ValueError):
            encrypt_html_payload("<html></html>", "")


class TestDashboardFooter(unittest.TestCase):
    def test_append_dashboard_footer(self) -> None:
        base = "주간 리포트 본문"
        self.assertEqual(append_dashboard_footer(base, dashboard_url=""), base)
        out = append_dashboard_footer(base, dashboard_url="https://user.github.io/portfolio/")
        self.assertIn("📊 실시간 대시보드: https://user.github.io/portfolio/", out)


if __name__ == "__main__":
    unittest.main()
