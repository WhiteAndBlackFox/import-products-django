# Товарная аналитика

Backend-only сервис на Django/DRF: по расписанию импортирует товары из CSV, нормализует и
идемпотентно сохраняет их в PostgreSQL, отдаёт через JSON API с фильтрацией/пагинацией и
кэшируемой в Redis агрегацией. Без фронтенда, без Django Admin, без HTML.

## Стек

Django 6 + DRF, PostgreSQL 15, Redis, Celery (worker + beat), Pandas (chunked read), pytest +
pytest-django, ruff, Docker Compose.

## Запуск

```bash
make up
```

Одна команда поднимает всё: `db` (Postgres) и `redis` стартуют с healthcheck, одноразовый сервис
`migrate` ждёт готовности БД и применяет миграции, после чего стартуют `web` (gunicorn, :8000),
`celery_worker` (concurrency=2, лимит памяти 512m) и `celery_beat` (по умолчанию — импорт раз в
60 минут, `CELERY_BEAT_SCHEDULE_MINUTES` в `.env`). `.env` создаётся из `.env.example`
автоматически, если его ещё нет.

```bash
make down     # остановить и убрать контейнеры
make logs     # логи всех сервисов
make lint     # ruff check
make test     # pytest (в контейнере, на реальном Postgres)
```

## Импорт данных

Источник — `IMPORT_SOURCE_URL` (публичный CSV по HTTP). Переменная **пустая по умолчанию**,
поэтому из коробки импорт всегда берёт `data/mock_data.csv` — реальный URL подставляется в
`.env`, когда он появится. Импорт идемпотентен: повторный запуск на тех же данных не создаёт
дублей и не откатывает более новые записи (см. «Производительность» ниже).

Запустить вручную (использует тот же код, что и Celery-таск — `items/services/importer.py`):

```bash
make run-import
```

Или напрямую через Celery (сработает по расписанию `celery_beat` автоматически):

```python
from items.tasks import import_items_task
import_items_task.delay()
```

Лог импорта пишется в stdout контейнера (`docker compose logs celery_worker` / `web`):

```
INFO items Import finished: {'processed': 9, 'to_insert': 9, 'to_update': 0, 'skipped_stale': 0, 'errors': 0, 'duration_sec': 0.03}
```

## API

### `GET /api/items/`

Фильтры: `category` (exact), `price_min` (gte), `price_max` (lte). Пагинация `page`/`page_size`
(по умолчанию 50, максимум 500).

```bash
curl "http://localhost:8000/api/items/?category=Electronics&price_min=20&price_max=100"
```

```json
{
  "count": 1,
  "next": null,
  "previous": null,
  "results": [
    {"id": 8, "name": "Bluetooth Speaker", "category": "Electronics", "price": "45.00", "updated_at": "2026-07-12T09:00:00Z"}
  ]
}
```

Некорректный `price_min`/`price_max` (не число) → `400`, а не падение на уровне БД.

### `GET /api/stats/avg-price-by-category/`

Средняя цена по категории, агрегация целиком на стороне БД (`values("category").annotate(Avg("price"))`).
Кэшируется в Redis на 5 минут; кэш сбрасывается сразу после каждого импорта, чтобы не ждать TTL.

```bash
curl "http://localhost:8000/api/stats/avg-price-by-category/"
```

```json
[
  {"category": "Electronics", "avg_price": "47.33"},
  {"category": "Furniture", "avg_price": "249.50"}
]
```

## Архитектура и решения по производительности (расчёт на ~10 млн строк)

- **Pandas chunked reading** (`IMPORT_CHUNK_SIZE=50000`, `pd.read_csv(..., chunksize=...)`) —
  весь файл никогда не грузится в память целиком.
- **Апдейт только "если новее"** (`items/services/importer.py:filter_new_or_updated`) — вместо
  точечного `update_or_create` в цикле (часы на 10М строк) на каждый чанк делается **один**
  SQL-запрос (`JOIN unnest(...)`), который достаёт существующие `(name, category) → updated_at`
  сразу по всем ключам чанка, дальше сравнение векторное, в pandas. Итог: 10М/50000 = 200 SELECT
  + 200 batched UPSERT вместо 10М round-trip'ов. `unnest` — Postgres-специфичный SQL, это
  осознанно, т.к. вся инфраструктура целевая — только Postgres (в т.ч. поэтому тесты гоняются на
  реальном Postgres, а не SQLite — тестировать `unnest`-путь на другой СУБД означало бы
  тестировать не тот код, что в проде).
- **Idempotent UPSERT**: `Item.objects.bulk_create(items, update_conflicts=True,
  unique_fields=["name", "category"], update_fields=["price", "updated_at"], batch_size=5000)` —
  один `INSERT ... ON CONFLICT DO UPDATE` на батч.
- **Intra-chunk dedup**: если один и тот же `(name, category)` встретился в чанке дважды,
  `bulk_create` упадёт на дублирующемся конфликте внутри одного INSERT — поэтому чанк предварительно
  дедуплицируется (`sort_values("updated_at").drop_duplicates(keep="last")`).
- **Индексы**: `unique_together=("name", "category")` (он же обеспечивает `ON CONFLICT` и
  идемпотентность), плюс составной `(category, price)` — ускоряет и фильтрацию `/items/`, и
  группировку в stats-эндпоинте.
- **Кэш**: нативный `django.core.cache.backends.redis.RedisCache` (без доп. зависимости
  `django-redis`), отдельный Redis DB-индекс от Celery, чтобы ключи не пересекались.

## Docker-инфраструктура

- `docker/Dockerfile` — три слоя: `base` (система + `uv`, без зависимостей проекта и без
  entrypoint) → `prod` (только runtime-зависимости, свой `entrypoint.prod.sh`) → `dev`
  (+ pytest/ruff, свой `entrypoint.dev.sh`, используется по умолчанию — это последняя стадия в
  файле). Ни у одной стадии нет `CMD`: конкретную команду для каждого сервиса всегда явно задаёт
  `command:` в `docker-compose.yml`.
- `docker/docker-compose.yml` — build-контекст указывается относительно корня репозитория через
  `docker compose --project-directory .` (сам compose-файл лежит в `docker/`, но `Makefile`
  всегда вызывает его с этим флагом, поэтому `.env`, `env_file: .env` и build-контекст `.`
  резолвятся от корня, а не от `docker/`).
- Отдельный одноразовый сервис `migrate` стартует после healthy `db`, применяет миграции и
  завершается; `web`/`celery_worker`/`celery_beat` стартуют только после его успешного
  завершения (`condition: service_completed_successfully`).
- `celery_worker`: `--concurrency=2`, `mem_limit: 512m` (+ `deploy.resources.limits` — для
  совместимости, если compose когда-нибудь запустят в режиме Swarm).

## Допущения

- `price`: `DecimalField(max_digits=12, decimal_places=2)` — предположение под обычные
  розничные цены.
- Курсорная пагинация / приближённый `COUNT(*)` для `/items/` на по-настоящему больших таблицах
  не реализованы — ТЗ явно требует `PageNumberPagination`; на 10М строк штатный `COUNT(*)` на
  каждой странице не бесплатен, но это осознанно оставлено вне текущего скоупа.
- Sentry: `LOGGING`/`sentry_sdk.init()` подготовлены и включаются одной переменной `SENTRY_DSN`
  в `.env`, но сам пакет `sentry_sdk` не устанавливается — интеграция тихо пропускается с
  предупреждением, если его нет.

## Тесты

`items/tests/`:
- `test_importer.py` — нормализация CSV-чанка (обрезка пробелов, отбрасывание невалидных строк)
  + `filter_new_or_updated` (intra-chunk dedup, апдейт только если новее, идемпотентность).
- `test_stats.py` — db-level `Avg` сверяется с ручным расчётом + повторный запрос идёт из кэша
  (проверено через `CaptureQueriesContext`, БД не трогается).
- `test_api_items.py` — фильтрация `/api/items/` (`category`/`price_min`/`price_max`), структура
  пагинации, `400` на невалидный `price_min`.

Гоняются на реальном Postgres (`make test`, внутри контейнера) — не на SQLite, см. пункт про
`unnest` выше.
