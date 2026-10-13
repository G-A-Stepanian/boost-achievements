# Boost Achievements

FastAPI-сервис управления достижениями Boost.

## Запуск локально

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload --host 127.0.0.1 --port 8001
```

Укажите адреса интеграций в `.env`. При необходимости для локальной работы с Registry заполните `REGISTRY_BASIC_AUTH_USER` и `REGISTRY_BASIC_AUTH_PASSWORD`. На тестовом стенде Планки они не требуются.

Swagger: `http://127.0.0.1:8001/docs`.

## API

| Метод | Маршрут | Назначение |
|---|---|---|
| GET | `/achievements` | Каталог достижений |
| GET | `/achievements/{achievement_id}` | Карточка достижения |
| POST | `/achievements` | Создание достижения |
| GET | `/achievement-awards` | История выдач |
| POST | `/achievement-awards` | Выдача достижения |

## Проверки

```bash
python -m unittest discover -s tests -q
ruff check --config ruff.toml app tests
```

CI выполняет проверки для веток и публикует Docker-образ из `dev`. Серверный деплой не настроен.

## Конфигурация

Для серверного запуска включите `AUTH_ENABLED=true`, укажите `AUTH_PATH` и настройте JWT. Пример файла прав — `auth.example.yml`. Значения окружения и секреты не должны попадать в Git.
