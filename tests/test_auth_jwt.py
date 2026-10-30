"""Проверки JWT на временных RSA-ключах, без внешних сервисов."""

import io
import time
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.exceptions.main_exceptions import ForbiddenException
from app.libs.auth.jwt_helpers import (
    get_all_info,
    get_service_values,
    get_token_from_request,
    normalize_public_key,
    validate_token,
)
from app.libs.auth.token import token_get
from app.libs.auth.utils import get_user_auth_info


class AuthJwtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Ключи создаются только в памяти и не относятся к DEV или PROD.
        cls.private_key = rsa.generate_private_key(
            public_exponent=65537,
            key_size=2048,
        )
        cls.public_key = cls.private_key.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )

    def setUp(self):
        # Все настройки подменяем локально для каждого теста.
        self.project_id = str(uuid4())
        self.sub = {
            "project_id": self.project_id,
            "user_id": str(uuid4()),
            "profile_id": str(uuid4()),
            "permissions": {
                "boost-achievements": ["issue_achievement_award"],
            },
        }
        self.settings_patch = patch.multiple(
            "app.config.settings",
            SERVICE_NAME="boost-achievements",
            JWT_ALGORITHM="RS256",
            ACCESS_TOKEN_PUBLIC_KEY=self.public_key.decode("utf-8"),
        )
        self.settings_patch.start()
        self.addCleanup(self.settings_patch.stop)

    def make_token(self, payload=None, key=None, algorithm="RS256"):
        # Используем настоящую подпись, а не подмену jwt.decode.
        if payload is None:
            payload = {
                "sub": self.sub,
                "exp": int(time.time()) + 300,
            }

        return jwt.encode(
            payload,
            key=key if key is not None else self.private_key,
            algorithm=algorithm,
        )

    def assert_denied(self, token):
        with self.assertRaises(ForbiddenException) as context:
            get_all_info(token)
        self.assertEqual(context.exception.status_code, 403)

    def test_valid_object_sub_and_both_application_paths(self):
        token = self.make_token()

        self.assertEqual(get_all_info(token), self.sub)
        self.assertGreater(validate_token(token), 0)

        # Проверяем оба существующих пути потребления JWT в приложении.
        auth_info = get_user_auth_info(token)
        token_info = token_get(token)

        expected = {"issue_achievement_award"}
        self.assertEqual(auth_info.user_permissions, expected)
        self.assertEqual(token_info.permissions, expected)
        self.assertEqual(str(token_info.project_id), self.project_id)
        self.assertEqual(str(token_info.user_id), self.sub["user_id"])
        self.assertEqual(str(token_info.profile_id), self.sub["profile_id"])

    def test_expired_token_is_denied(self):
        self.assert_denied(self.make_token({
            "sub": self.sub,
            "exp": int(time.time()) - 60,
        }))

    def test_missing_exp_is_denied(self):
        self.assert_denied(self.make_token({"sub": self.sub}))

    def test_invalid_exp_types_are_denied(self):
        for expiration in (None, True, "9999999999", 9999999999.5):
            with self.subTest(expiration=expiration):
                self.assert_denied(self.make_token({
                    "sub": self.sub,
                    "exp": expiration,
                }))

    def test_missing_sub_is_denied(self):
        self.assert_denied(self.make_token({
            "exp": int(time.time()) + 300,
        }))

    def test_non_object_sub_is_denied(self):
        for subject in (None, "user", [], 123):
            with self.subTest(subject=subject):
                self.assert_denied(self.make_token({
                    "sub": subject,
                    "exp": int(time.time()) + 300,
                }))

    def test_wrong_signature_is_denied(self):
        other_key = rsa.generate_private_key(
            public_exponent=65537,
            key_size=2048,
        )
        self.assert_denied(self.make_token(key=other_key))

    def test_unexpected_algorithm_is_denied(self):
        # Настройка остаётся RS256: заголовок токена не может её заменить.
        token = self.make_token(
            key=b"temporary-test-secret-not-used-outside-this-test",
            algorithm="HS256",
        )
        self.assert_denied(token)

    def test_bearer_header_is_required_without_secret_output(self):
        for header in (
            None,
            "",
            "Bearer",
            "Basic secret-value",
            "Bearer token extra",
        ):
            with self.subTest(header=header):
                output = io.StringIO()
                request = SimpleNamespace(
                    headers={"Authorization": header},
                )
                with redirect_stdout(output):
                    with self.assertRaises(ForbiddenException):
                        get_token_from_request(request)
                self.assertEqual(output.getvalue(), "")

        request = SimpleNamespace(
            headers={"Authorization": "Bearer test-token"},
        )
        self.assertEqual(get_token_from_request(request), "test-token")

    def test_permissions_are_selected_by_exact_service_name(self):
        self.assertEqual(
            get_service_values({
                "boost-achievements": ["issue_achievement_award"],
                "other-service": ["other_permission"],
            }),
            {"issue_achievement_award"},
        )
        self.assertEqual(
            get_service_values({
                "Boost-Achievements": ["issue_achievement_award"],
            }),
            set(),
        )

    def test_missing_permissions_mean_no_rights(self):
        self.assertEqual(get_service_values(None), set())
        self.assertEqual(get_service_values({}), set())
        self.assertEqual(
            get_service_values({"boost-achievements": []}),
            set(),
        )

    def test_malformed_permissions_are_denied(self):
        for data in (
            [],
            "permissions",
            {"boost-achievements": None},
            {"boost-achievements": {"issue_achievement_award": False}},
            {"boost-achievements": "issue_achievement_award"},
            {"boost-achievements": [123]},
            {"boost-achievements": [""]},
            {"boost-achievements": ["   "]},
        ):
            with self.subTest(data=data):
                with self.assertRaises(ForbiddenException):
                    get_service_values(data)

    def test_public_key_normalization_accepts_bytes_and_escaped_lines(self):
        escaped = self.public_key.decode("utf-8").replace("\n", "\\n")

        self.assertEqual(
            normalize_public_key(self.public_key),
            normalize_public_key(escaped),
        )


if __name__ == "__main__":
    unittest.main()
