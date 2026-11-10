"""Изолированные сценарии запуска приложения с авторизацией.

Запускаются отдельным процессом с AUTH_ENABLED=true:
реализация библиотеки auth выбирается при импорте.

Проверяются:
- загрузка корректного YAML;
- отказ запуска при ошибках конфигурации;
- закрытие ресурсов приложения;
- независимый ожидаемый набор правил auth.example.yml.

Сохраняются правила каталога, логического удаления шаблона,
выдачи и просмотра истории.

Отдельные файловые операции и отмена выдачи не поддерживаются.
"""

import importlib
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.config import settings
from app.libs.auth.schema import AccessLevel, DebugMode


# Переключение настройки после импорта библиотеки не меняет
# уже выбранную реализацию декораторов. Поэтому сценарии
# запускаются тестом-обёрткой в отдельном процессе.
if not settings.AUTH_ENABLED:
    raise RuntimeError(
        "Startup-сценарии необходимо запускать с AUTH_ENABLED=true"
    )

main = importlib.import_module("app.main")


class AuthStartupTests(unittest.IsolatedAsyncioTestCase):
    """Проверить жизненный цикл без внешних сервисов."""

    def setUp(self):
        """Подготовить временную политику и подмены ресурсов.

        Файлы проекта и рабочая конфигурация стенда не изменяются.
        Каждый тест получает собственный временный каталог.
        """

        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        self.directory = Path(temporary.name)
        self.auth_path = self.directory / "auth.yml"
        self.lifecycle_events = []

        # Окружение приложения и debug_mode политики —
        # разные настройки. Здесь они заданы только для теста.
        settings_patch = patch.multiple(
            settings,
            AUTH_ENABLED=True,
            ENVIRONMENT="DEV",
            AUTH_PATH=str(self.auth_path),
        )
        settings_patch.start()
        self.addCleanup(settings_patch.stop)

        self.client = SimpleNamespace(
            close=AsyncMock(
                side_effect=self.record_client_close,
            ),
        )
        client_patch = patch.object(
            main,
            "HTTPClient",
            return_value=self.client,
        )
        self.client_factory = client_patch.start()
        self.addCleanup(client_patch.stop)

        self.logger = SimpleNamespace(
            aclose=AsyncMock(
                side_effect=self.record_logger_close,
            ),
        )
        logger_patch = patch.object(
            main,
            "init_logger",
            return_value=self.logger,
        )
        self.logger_factory = logger_patch.start()
        self.addCleanup(logger_patch.stop)

        # Конфигурация предыдущего сценария не должна
        # влиять на загрузку политики текущего теста.
        if hasattr(main.app.state, "auth_config"):
            del main.app.state.auth_config

    async def record_logger_close(self, *, timeout):
        """Запомнить порядок закрытия журналирования."""

        self.lifecycle_events.append("logger_closed")

    async def record_client_close(self):
        """Запомнить порядок закрытия HTTP-клиента."""

        self.lifecycle_events.append("client_closed")

    def write_auth(self, content):
        """Записать только временный YAML текущего теста."""

        self.auth_path.write_text(
            content,
            encoding="utf-8",
        )

    def write_valid_auth(self):
        """Подготовить минимальную корректную тестовую политику.

        GRANTED относится только к временному YAML теста.
        Проверка поддержки этого уровня не меняет политику
        auth.example.yml и не вводит новые требования к frontend.
        """

        self.write_auth(
            "debug_mode: PROD\n"
            "permissions:\n"
            "  get_health: OPEN\n"
            "  create_achievement: GRANTED\n"
            "groups: {}\n"
        )

    def assert_resources_closed(self):
        """Проверить однократное закрытие и порядок ресурсов."""

        self.logger.aclose.assert_awaited_once_with(timeout=5.0)
        self.client.close.assert_awaited_once()

        self.assertEqual(
            self.lifecycle_events,
            ["logger_closed", "client_closed"],
        )

    async def test_valid_yaml_loaded_and_client_closed_on_shutdown(self):
        """Корректная политика загружается, ресурсы закрываются."""

        self.write_valid_auth()

        async with main.app.router.lifespan_context(main.app):
            config = main.app.state.auth_config

            self.assertEqual(
                config.debug_mode,
                DebugMode.PROD,
            )
            self.assertEqual(
                config.permissions["create_achievement"],
                AccessLevel.GRANTED,
            )
            self.assertEqual(
                config.permissions["get_health"],
                AccessLevel.OPEN,
            )
            self.assertIs(
                main.app.requests_client,
                self.client,
            )

            # Ресурсы остаются открытыми, пока приложение работает.
            self.logger.aclose.assert_not_awaited()
            self.client.close.assert_not_awaited()

        self.client_factory.assert_called_once()
        self.logger_factory.assert_called_once_with(
            service_name=settings.SERVICE_NAME,
            settings=settings,
        )
        self.assert_resources_closed()

    async def test_missing_yaml_prevents_start_and_closes_client(self):
        """Отсутствующая политика не должна открывать доступ."""

        with self.assertRaises(FileNotFoundError):
            async with main.app.router.lifespan_context(main.app):
                self.fail(
                    "Приложение запустилось без файла авторизации"
                )

        self.assertFalse(
            hasattr(main.app.state, "auth_config"),
        )
        self.assert_resources_closed()

    async def test_invalid_yaml_prevents_start_and_closes_client(self):
        """Некорректный YAML останавливает запуск."""

        self.write_auth("permissions: [unclosed\n")

        with self.assertRaises(ValueError):
            async with main.app.router.lifespan_context(main.app):
                self.fail(
                    "Приложение запустилось с некорректным YAML"
                )

        self.assertFalse(
            hasattr(main.app.state, "auth_config"),
        )
        self.assert_resources_closed()

    async def test_invalid_mode_prevents_start_and_closes_client(self):
        """Неизвестный режим авторизации останавливает запуск."""

        self.write_auth(
            "debug_mode: INVALID\n"
            "permissions: {}\n"
        )

        with self.assertRaises(ValueError):
            async with main.app.router.lifespan_context(main.app):
                self.fail(
                    "Приложение запустилось с некорректным режимом"
                )

        self.assert_resources_closed()

    async def test_client_closed_when_application_context_fails(self):
        """Ошибка внутри lifespan не мешает закрытию ресурсов."""

        self.write_valid_auth()

        with self.assertRaisesRegex(
            RuntimeError,
            "test failure",
        ):
            async with main.app.router.lifespan_context(main.app):
                raise RuntimeError("test failure")

        self.assert_resources_closed()

    async def test_example_auth_file_loaded_with_expected_rules(self):
        """Проверить независимый ожидаемый набор правил примера.

        Ожидания заданы явно, а не вычисляются из проверяемого YAML.
        Поэтому лишнее правило или изменение уровня доступа
        не останутся незамеченными.
        """

        root = Path(__file__).resolve().parents[1]
        project_auth = root / "auth.example.yml"

        expected = {
            "get_health": AccessLevel.OPEN,
            "get_achievements": AccessLevel.AUTHORIZED,
            "get_achievement": AccessLevel.AUTHORIZED,
            "create_achievement": AccessLevel.AUTHORIZED,
            "update_achievement": AccessLevel.AUTHORIZED,
            "delete_achievement": AccessLevel.AUTHORIZED,
            "view_achievement_awards": AccessLevel.AUTHORIZED,
            "issue_achievement_award": AccessLevel.AUTHORIZED,
        }

        with patch.object(
            settings,
            "AUTH_PATH",
            str(project_auth),
        ):
            async with main.app.router.lifespan_context(main.app):
                config = main.app.state.auth_config

                self.assertEqual(
                    config.debug_mode,
                    DebugMode.PROD,
                )
                self.assertEqual(
                    config.permissions,
                    expected,
                )
                self.assertEqual(
                    config.groups,
                    {},
                )

        self.assert_resources_closed()


if __name__ == "__main__":
    # Сценарии запускаются отдельно через тест-обёртку.
    unittest.main()
