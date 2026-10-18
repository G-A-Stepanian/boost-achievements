import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.libs.auth.config_loader import _init_auth, parse_auth
from app.libs.auth.schema import AccessLevel


class AuthConfigStartupTests(unittest.TestCase):
    def test_missing_auth_file_fails_in_dev(self):
        with tempfile.TemporaryDirectory() as directory:
            with (patch('app.libs.auth.config_loader.settings.AUTH_PATH', str(Path(directory) / 'missing.yml')),
                  patch('app.libs.auth.config_loader.settings.ENVIRONMENT', 'DEV')):
                with self.assertRaises(FileNotFoundError):
                    _init_auth(SimpleNamespace(state=SimpleNamespace()))

    def test_valid_auth_file_allows_authorized_rule(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'auth.yml'
            path.write_text('debug_mode: DEV\npermissions:\n  get_achievements: AUTHORIZED\ngroups: {}\n')
            with (patch('app.libs.auth.config_loader.settings.AUTH_PATH', str(path)),
                  patch('app.libs.auth.config_loader.settings.ENVIRONMENT', 'DEV')):
                app = SimpleNamespace(state=SimpleNamespace())
                _init_auth(app)
                self.assertEqual(app.state.auth_config.permissions['get_achievements'], AccessLevel.AUTHORIZED)

    def test_invalid_yaml_fails_in_dev(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'auth.yml'
            path.write_text('permissions: [unclosed\n')
            with (patch('app.libs.auth.config_loader.settings.AUTH_PATH', str(path)),
                  patch('app.libs.auth.config_loader.settings.ENVIRONMENT', 'DEV')):
                with self.assertRaises(ValueError):
                    parse_auth()

    def test_invalid_mode_fails_in_dev(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'auth.yml'
            path.write_text('debug_mode: INVALID\npermissions: {}\n')
            with (patch('app.libs.auth.config_loader.settings.AUTH_PATH', str(path)),
                  patch('app.libs.auth.config_loader.settings.ENVIRONMENT', 'DEV')):
                with self.assertRaises(ValueError):
                    parse_auth()

    def test_deploy_permissions_keep_secrets_private(self):
        ci = Path(__file__).resolve().parents[1].joinpath('.gitlab-ci.yml').read_text()
        self.assertIn('chmod 644 .deploy-tmp/auth.yml', ci)
        self.assertIn('chmod 600 .deploy-tmp/.env .deploy-tmp/.service.env', ci)
