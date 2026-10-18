# Развёртывание

Тестовый стенд: `https://boost.planka.skroy.ru`.

Ветка `dev` запускает инициализацию CI/CD-переменных через `planka/cicd/env-init`, проверки, сборку и развёртывание.

| Переменная | Тип | Назначение |
| --- | --- | --- |
| `SERVICE_DOMAIN` | Variable | Домен сервиса |
| `SERVICE_IP` | Dotenv artifact | Адрес сервиса, рассчитывается в `init_pipeline` |
| `ENV_FILE` | File | Настройки приложения и интеграций |
| `auth.example.yml` | Файл репозитория | Правила доступа тестового Boost; `deploy-test` всегда устанавливает его как `/config/auth.yml` |
| `GATE_KEY`, `HOST_KEY` | Variable | SSH-ключи, base64 |
| `SSH_CONF` | File | SSH-конфигурация для `deploy.host` |

Секреты не хранятся в репозитории. После развёртывания проверьте `GET /health`.
