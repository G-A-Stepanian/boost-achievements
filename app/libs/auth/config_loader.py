"""
Загрузка и парсинг конфигурации аутентификации
"""
import os
from pathlib import Path
from typing import Dict, Set
import yaml

from fastapi import FastAPI

from app.config import settings
from .schema import AuthConfig, DebugMode, AccessLevel


#   Парсинг конфигурационного файла .auth.yaml
def parse_auth() -> AuthConfig:
    file_path = Path(settings.AUTH_PATH)

    if not file_path.is_file():
        raise FileNotFoundError(f"Auth configuration file not found: {settings.AUTH_PATH}")

    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            data = yaml.safe_load(f) or {}
    except yaml.YAMLError as e:
        raise ValueError("Invalid YAML format in auth config") from e

    #   Для безопасности считаем, что дефолтный режим - продуктив
    debug_mode_str = data.get('debug_mode', DebugMode.PROD).upper()
    try:
        debug_mode = DebugMode(debug_mode_str)
    except ValueError as exc:
        raise ValueError(f"Invalid debug mode: {debug_mode_str}") from exc

    #   Запрещаем на продуктивном режиме устанавливать иной режим через конфигурационный файл
    #   Даже не будем стартовать контейнер с сервисом
    if settings.ENVIRONMENT == DebugMode.PROD and debug_mode != DebugMode.PROD:
        raise ValueError(f"WARNING: access mode {debug_mode} is denied in {settings.ENVIRONMENT} environment")

    #   Предупредим, если в продуктивном режиме отключена система аутентификации
    if settings.ENVIRONMENT == DebugMode.PROD and not settings.AUTH_ENABLED:
        print("WARNING: Auth system disabled!")

    permissions = {}
    permissions_data = data.get('permissions') or {}

    #   Собираем настройки прав из конфигурации
    for method_code, access_level_str in permissions_data.items():
        method_code = method_code.lower()
        access_level_str = access_level_str.upper()

        try:
            access_level = AccessLevel(access_level_str)
        except ValueError as exc:
            raise ValueError(
                f"Invalid access level '{access_level_str}' for method '{method_code}'"
            ) from exc

        permissions[method_code] = access_level

    groups = {}
    groups_data = data.get('groups') or {}

    for group_name, method_codes in groups_data.items():
        function_names = set()
        for method_code in method_codes:
            method_code = method_code.lower()
            if method_code in permissions:
                function_names.add(method_code)
            else:
                print(f"WARNING: Unknown method code '{method_code}' in group '{group_name}'")
        groups[group_name] = function_names

    return AuthConfig(
        debug_mode=debug_mode,
        permissions=permissions,
        groups=groups
    )


#   Валидация конфигурации прав при запуске сервиса
def validate_auth_config_on_startup(auth_config: AuthConfig):
    if auth_config.debug_mode == DebugMode.PROD:
        configured_methods_count = len(auth_config.permissions)

        if configured_methods_count == 0:
            print(f"WARNING: No methods configured in {DebugMode.PROD} mode! All methods will be blocked.")
        else:
            print(f"✅ Auth configuration loaded: {configured_methods_count} methods configured")
    else:
        print(f"🔧 DEV mode: {len(auth_config.permissions)} methods configured")


#   Инициализация аутентификации в приложении
def _init_auth(app: FastAPI):
    # Без корректной конфигурации приложение не должно принимать запросы.
    auth_config = parse_auth()
    validate_auth_config_on_startup(auth_config)
    app.state.auth_config = auth_config
    print("✅ Authentication system initialized successfully")
