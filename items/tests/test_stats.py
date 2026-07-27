from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

STATS_URL = "/api/stats/avg-price-by-category/"


@pytest.mark.django_db
def test_avg_price_by_category_matches_manual_average(api_client, make_item):
    make_item(name="A", category="Electronics", price=Decimal("10.00"))
    make_item(name="B", category="Electronics", price=Decimal("20.00"))
    make_item(name="C", category="Furniture", price=Decimal("100.00"))

    response = api_client.get(STATS_URL)
    assert response.status_code == 200

    by_category = {row["category"]: Decimal(row["avg_price"]) for row in response.json()}
    assert by_category["Electronics"] == Decimal("15.00")
    assert by_category["Furniture"] == Decimal("100.00")


@pytest.mark.django_db
def test_avg_price_by_category_is_served_from_cache_on_second_call(api_client, make_item):
    make_item(name="A", category="Electronics", price=Decimal("10.00"))

    first = api_client.get(STATS_URL)
    assert first.status_code == 200

    with CaptureQueriesContext(connection) as ctx:
        second = api_client.get(STATS_URL)

    assert second.status_code == 200
    assert second.json() == first.json()
    assert len(ctx.captured_queries) == 0
