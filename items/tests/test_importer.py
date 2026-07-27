import io
from datetime import UTC, datetime

import pandas as pd
import psycopg
import pytest
from django.db import connection

from items.models import Item
from items.services.importer import (
    IMPORT_LOCK_KEY,
    filter_new_or_updated,
    normalize_chunk,
    run_import,
)

CSV_TEXT = """name,category,price,updated_at
 Wireless Mouse ,Electronics,19.99,2026-07-01T10:00:00Z
Wireless Mouse,Electronics,17.49,2026-07-15T12:00:00Z
Bad Row,Electronics,not-a-number,2026-07-01T10:00:00Z
Bluetooth Speaker,Electronics,45.00,2026-07-12T09:00:00Z
"""


def _read(csv_text):
    return pd.read_csv(io.StringIO(csv_text))


def test_normalize_chunk_strips_fields_and_drops_invalid_rows():
    normalized = normalize_chunk(_read(CSV_TEXT))

    # "Bad Row" has a non-numeric price and must be dropped.
    assert len(normalized) == 3
    assert "Bad Row" not in normalized["name"].values
    # Whitespace around name/category is stripped.
    assert normalized.iloc[0]["name"] == "Wireless Mouse"


@pytest.mark.django_db
def test_filter_new_or_updated_dedups_within_chunk_and_detects_updates():
    Item.objects.create(
        name="Wireless Mouse",
        category="Electronics",
        price="20.00",
        updated_at=datetime(2026, 7, 10, tzinfo=UTC),
    )

    normalized = normalize_chunk(_read(CSV_TEXT))
    to_write, stats = filter_new_or_updated(normalized)

    # The duplicate (name, category) pair within the chunk collapses to the
    # row with the latest updated_at (17.49), not both.
    mouse_rows = to_write[to_write["name"] == "Wireless Mouse"]
    assert len(mouse_rows) == 1
    assert float(mouse_rows.iloc[0]["price"]) == 17.49

    assert stats["processed"] == 2  # 3 valid rows, deduped to 2 keys
    assert stats["to_insert"] == 1  # Bluetooth Speaker
    assert stats["to_update"] == 1  # Wireless Mouse, newer than DB
    assert stats["skipped_stale"] == 0


@pytest.mark.django_db
def test_filter_new_or_updated_skips_rows_not_newer_than_db():
    Item.objects.create(
        name="Wireless Mouse",
        category="Electronics",
        price="99.00",
        updated_at=datetime(2026, 12, 1, tzinfo=UTC),
    )

    normalized = normalize_chunk(_read(CSV_TEXT))
    to_write, stats = filter_new_or_updated(normalized)

    assert "Wireless Mouse" not in to_write["name"].values
    assert stats["skipped_stale"] == 1
    assert stats["to_insert"] == 1


@pytest.mark.django_db
def test_run_import_skips_when_another_run_holds_the_lock():
    # Postgres advisory locks are reentrant within the *same* session, so
    # holding the lock via Django's own connection wouldn't block run_import
    # (it would just re-acquire it). A genuinely separate connection is
    # needed to simulate a concurrent import from another process.
    # Use the live test-database name from connection.settings_dict (Django
    # swaps NAME to the test DB at test time), not the static settings.DATABASES.
    db = connection.settings_dict
    other_conn = psycopg.connect(
        dbname=db["NAME"], user=db["USER"], password=db["PASSWORD"],
        host=db["HOST"], port=db["PORT"],
    )
    try:
        with other_conn.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_lock(%s)", [IMPORT_LOCK_KEY])
            assert cursor.fetchone()[0] is True  # sanity: we hold the lock now
        other_conn.commit()

        totals = run_import()
        assert totals["skipped_concurrent_run"] is True
        assert Item.objects.count() == 0
    finally:
        with other_conn.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_unlock(%s)", [IMPORT_LOCK_KEY])
        other_conn.commit()
        other_conn.close()


@pytest.mark.django_db
def test_run_import_falls_back_to_mock_data_when_source_unreachable():
    totals = run_import(source="/nonexistent/does-not-exist.csv")

    assert totals["used_fallback"] is True
    # data/mock_data.csv has 10 rows, one duplicate (name, category) pair
    # collapses to a single row, so 9 unique items are created.
    assert Item.objects.count() == 9
