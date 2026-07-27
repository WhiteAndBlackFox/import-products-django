import logging
import time
from pathlib import Path

import pandas as pd
from django.conf import settings
from django.db import connection

from items.models import Item

logger = logging.getLogger("items")

REQUIRED_COLUMNS = {"name", "category", "price", "updated_at"}


def iter_source_chunks(source: str | None = None, chunksize: int | None = None):
    """Yield CSV chunks from IMPORT_SOURCE_URL, falling back to data/mock_data.csv.

    pd.read_csv(..., chunksize=...) is lazy: the HTTP request for a remote
    source only fires on the first next(reader), so a source that is
    unreachable is detected there and we fall back without having read
    anything from it yet.
    """
    chunksize = chunksize or settings.IMPORT_CHUNK_SIZE
    url = source or settings.IMPORT_SOURCE_URL

    if url:
        try:
            reader = pd.read_csv(url, chunksize=chunksize)
            first_chunk = next(reader)
        except Exception:
            logger.warning(
                "Import source %s unavailable, falling back to mock data", url, exc_info=True
            )
        else:
            yield first_chunk
            yield from reader
            return

    mock_path = Path(settings.IMPORT_DATA_DIR) / "mock_data.csv"
    yield from pd.read_csv(mock_path, chunksize=chunksize)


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
    totals = {"processed": 0, "to_insert": 0, "to_update": 0, "skipped_stale": 0, "errors": 0}
    started = time.monotonic()

    for raw_chunk in iter_source_chunks(source):
        try:
            chunk = normalize_chunk(raw_chunk)
            to_write, stats = filter_new_or_updated(chunk)
            bulk_upsert(to_write)
            for key in ("processed", "to_insert", "to_update", "skipped_stale"):
                totals[key] += stats[key]
        except Exception:
            totals["errors"] += 1
            logger.exception("Import chunk failed")

    totals["duration_sec"] = round(time.monotonic() - started, 2)
    logger.info("Import finished: %s", totals)
    return totals
