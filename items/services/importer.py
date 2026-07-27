import logging
import time
from pathlib import Path

import pandas as pd
from django.conf import settings
from django.db import connection

from items.models import Item
from items.services.cache import invalidate_stats_cache

logger = logging.getLogger("items")

REQUIRED_COLUMNS = {"name", "category", "price", "updated_at"}

# Arbitrary but stable key identifying the "items import" Postgres advisory
# lock, so overlapping runs (a slow scheduled import overrun by the next
# beat tick, or a manual `make run-import` racing a scheduled one) don't
# both write at once — see _acquire_import_lock.
IMPORT_LOCK_KEY = 872_364_912


class ImportSourceError(Exception):
    """Raised when IMPORT_SOURCE_URL can't be read, initially or mid-stream."""

    def __init__(self, source_url: str):
        super().__init__(f"Import source unreachable: {source_url}")
        self.source_url = source_url


def _acquire_import_lock() -> bool:
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s)", [IMPORT_LOCK_KEY])
        return cursor.fetchone()[0]


def _release_import_lock() -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_unlock(%s)", [IMPORT_LOCK_KEY])


def _iter_mock_chunks(chunksize: int):
    mock_path = Path(settings.IMPORT_DATA_DIR) / "mock_data.csv"
    yield from pd.read_csv(mock_path, chunksize=chunksize)


def iter_source_chunks(source: str | None = None, chunksize: int | None = None):
    """Yield CSV chunks from IMPORT_SOURCE_URL, or data/mock_data.csv if unset.

    pd.read_csv(..., chunksize=...) is lazy: the HTTP request for a remote
    source only fires on the first next(reader). Any failure reading the
    source — up front or mid-stream — raises ImportSourceError instead of
    an arbitrary pandas/network exception, so callers can catch exactly
    that and decide how to fall back.
    """
    chunksize = chunksize or settings.IMPORT_CHUNK_SIZE
    url = source or settings.IMPORT_SOURCE_URL

    if not url:
        yield from _iter_mock_chunks(chunksize)
        return

    try:
        reader = pd.read_csv(url, chunksize=chunksize)
    except Exception as exc:
        raise ImportSourceError(url) from exc

    while True:
        try:
            chunk = next(reader)
        except StopIteration:
            return
        except Exception as exc:
            raise ImportSourceError(url) from exc
        yield chunk


def normalize_chunk(df: pd.DataFrame) -> pd.DataFrame:
    df = df.rename(columns=lambda c: c.strip().lower())
    missing = REQUIRED_COLUMNS - set(df.columns)
    if missing:
        raise ValueError(f"CSV chunk missing required columns: {sorted(missing)}")

    df = df.copy()
    df["name"] = df["name"].astype(str).str.strip()
    df["category"] = df["category"].astype(str).str.strip()
    df["price"] = pd.to_numeric(df["price"], errors="coerce")
    df["updated_at"] = pd.to_datetime(df["updated_at"], errors="coerce", utc=True)

    before = len(df)
    df = df.dropna(subset=["name", "category", "price", "updated_at"])
    df = df[(df["name"] != "") & (df["category"] != "")]
    dropped = before - len(df)
    if dropped:
        logger.warning("Dropped %s invalid row(s) during normalization", dropped)
    return df


def filter_new_or_updated(df: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Keep only rows that are new or strictly newer than what's in the DB.

    Does one lookup query per chunk (not per row), via a Postgres
    ``unnest`` join on the chunk's (name, category) keys, then compares
    timestamps in pandas. This keeps a 10M-row import at ~200 SELECTs +
    200 batched upserts instead of one query per row.

    This check happens at the application level; the write itself
    (bulk_upsert) is an unconditional ON CONFLICT DO UPDATE. That's a
    known race if two imports run concurrently — see the advisory lock
    in run_import, which serializes whole import runs precisely to
    avoid two processes racing this read-then-write.
    """
    if df.empty:
        return df, {"processed": 0, "to_insert": 0, "to_update": 0, "skipped_stale": 0}

    # Intra-chunk dedup: bulk_create(update_conflicts=True) fails if the same
    # (name, category) appears twice within one INSERT.
    df = df.sort_values("updated_at").drop_duplicates(subset=["name", "category"], keep="last")

    names = df["name"].tolist()
    categories = df["category"].tolist()
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT i.name, i.category, i.updated_at
            FROM items_item i
            JOIN unnest(%s::text[], %s::text[]) AS incoming(name, category)
              ON i.name = incoming.name AND i.category = incoming.category
            """,
            [names, categories],
        )
        existing = {(name, cat): ts for name, cat, ts in cursor.fetchall()}

    keys = list(zip(df["name"], df["category"], strict=True))
    existing_ts = pd.to_datetime(
        pd.Series([existing.get(key) for key in keys], index=df.index), utc=True
    )
    is_new = existing_ts.isna()
    is_fresher = (~is_new) & (df["updated_at"] > existing_ts)
    mask = is_new | is_fresher

    stats = {
        "processed": len(df),
        "to_insert": int(is_new.sum()),
        "to_update": int((mask & ~is_new).sum()),
        "skipped_stale": int((~mask).sum()),
    }
    return df[mask], stats


def bulk_upsert(df: pd.DataFrame) -> None:
    if df.empty:
        return
    items = [
        Item(name=row.name, category=row.category, price=row.price, updated_at=row.updated_at)
        for row in df.itertuples(index=False)
    ]
    Item.objects.bulk_create(
        items,
        update_conflicts=True,
        unique_fields=["name", "category"],
        update_fields=["price", "updated_at"],
        batch_size=5000,
    )


def run_import(source: str | None = None) -> dict:
    totals = {
        "processed": 0,
        "to_insert": 0,
        "to_update": 0,
        "skipped_stale": 0,
        "errors": 0,
        "used_fallback": False,
        "skipped_concurrent_run": False,
    }
    started = time.monotonic()

    if not _acquire_import_lock():
        logger.warning("Another import is already running, skipping this run")
        totals["skipped_concurrent_run"] = True
        totals["duration_sec"] = round(time.monotonic() - started, 2)
        return totals

    try:
        chunks = iter_source_chunks(source)
        while True:
            try:
                raw_chunk = next(chunks)
            except StopIteration:
                break
            except ImportSourceError as exc:
                # Covers both an unreachable source detected up front and one
                # that drops mid-stream: either way we log loud enough for
                # Sentry (ERROR, matching settings.py's event_level) instead
                # of a WARNING that would silently mask a broken production
                # source, then finish the run against the local mock data.
                logger.error(
                    "%s — falling back to mock data for the rest of this run",
                    exc,
                    exc_info=True,
                )
                totals["used_fallback"] = True
                chunks = _iter_mock_chunks(settings.IMPORT_CHUNK_SIZE)
                continue

            try:
                chunk = normalize_chunk(raw_chunk)
                to_write, stats = filter_new_or_updated(chunk)
                bulk_upsert(to_write)
                for key in ("processed", "to_insert", "to_update", "skipped_stale"):
                    totals[key] += stats[key]
            except Exception:
                totals["errors"] += 1
                logger.exception("Import chunk failed")
    finally:
        _release_import_lock()

    totals["duration_sec"] = round(time.monotonic() - started, 2)
    logger.info("Import finished: %s", totals)
    return totals


def run_import_and_invalidate_cache(source: str | None = None) -> dict:
    """Single entry point shared by the Celery task and the management
    command, so the run_import -> invalidate_stats_cache sequence lives in
    exactly one place."""
    summary = run_import(source=source)
    invalidate_stats_cache()
    return summary
