# Boost Achievements

FastAPI-сервис достижений Boost. Данные хранятся в Registry Планки, отдельная база данных не используется.

## Локальный запуск

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload --host 127.0.0.1 --port 8001
```

Настройте интеграции в `.env`. API: `http://127.0.0.1:8001/docs`.

## API

| Метод | Путь | Назначение |
| --- | --- | --- |
| GET | `/achievements` | Каталог достижений |
| GET | `/achievements/{achievement_id}` | Карточка достижения |
| POST | `/achievements` | Создание |
| PATCH | `/achievements/{achievement_id}` | Редактирование |
| GET | `/achievement-awards` | История выдач |
| POST | `/achievement-awards` | Выдача |

## Проверки

```bash
AUTH_ENABLED=false python -m unittest discover -s tests -q
ruff check --config ruff.toml app tests
```

## Развёртывание

CI/CD: `init → test → build → deploy`. Сборка и развёртывание на тестовый стенд запускаются из ветки `dev`.

Тестовый адрес: `https://boost.planka.skroy.ru`. Подробнее — [deploy/README.md](deploy/README.md).
