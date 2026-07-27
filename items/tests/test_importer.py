import io
from datetime import UTC, datetime

import pandas as pd
import pytest

from items.models import Item
from items.services.importer import filter_new_or_updated, normalize_chunk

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
