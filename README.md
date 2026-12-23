# Almaty Offline IT & Startup Events Telegram Bot

Автономный облачный Telegram-бот для мониторинга офлайн-хакатонов, стартап-баттлов, питч-сессий и IT-митапов в Алматы. Работает **24/7 бесплатно через GitHub Actions** (без VPS и постоянно включённого ПК), хранит состояние прямо в репозитории и поддерживает команды пользователей без polling.

## О проекте (для резюме / CV)
- Разработал автономного serverless Telegram-бота на Python 3.11 для мониторинга офлайн IT- и стартап-событий Алматы из 4 источников (Astana Hub API, Hackathon.kz API, Lu.ma Discover API, RAEM.KZ).
- Реализовал работу 24/7 с нулевой стоимостью инфраструктуры через GitHub Actions (cron + автокоммит состояния в JSON + алерты при падении или поломке селекторов).
- Внедрил двойную дедупликацию событий (SHA-1 + fuzzy-сравнение `rapidfuzz` ≥90%), авто-прунинг истории >60 дней, rate-limiting и проверку `robots.txt`.
- Реализовал интерактивные команды бота (`/start`, `/subscribe`, `/find`, `/stats`, `/mute`) через `getUpdates` offset без постоянного polling-сервера.
- Настроил CI-пайплайн (`ruff`, `mypy`, `pytest` на офлайн-фикстурах) и генерацию отчёта `GITHUB_STEP_SUMMARY` после каждого запуска.

## Запуск за 5 шагов

1. В **@BotFather** создай нового бота (`/newbot`) и скопируй `BOT_TOKEN`.
2. В **@userinfobot** узнай свой `ADMIN_CHAT_ID`.
3. Загрузи этот проект в свой GitHub-репозиторий.
4. Открой **Settings → Secrets and variables → Actions** и добавь секреты `BOT_TOKEN` и `ADMIN_CHAT_ID`. Затем в **Settings → Actions → General → Workflow permissions** включи **Read and write permissions**.
5. Перейди в **Actions → check_events → Run workflow** (первый раз поставь галочку `dry_run` для проверки, затем запусти без неё).

## Локальный запуск и тесты

```bash
pip install -r requirements.txt
DRY_RUN=1 python main.py
pytest
```

## Команды бота
- `/start` — регистрация и справка
- `/subscribe [теги]` — подписка на все события или фильтр по тегам (например `/subscribe ai hackathon`)
- `/unsubscribe` — отписаться
- `/tags` — показать текущие теги и приоритет
- `/find <слово>` — поиск по отправленным событиям за 30 дней
- `/stats` — статистика за месяц и топ-тег
- `/mute <YYYY-MM-DD>` — пауза уведомлений до указанной даты
