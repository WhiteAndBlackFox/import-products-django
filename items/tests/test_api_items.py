from decimal import Decimal

import pytest

ITEMS_URL = "/api/items/"


@pytest.mark.django_db
def test_items_filter_by_category_and_price_range(api_client, make_item):
    make_item(name="Cheap Mouse", category="Electronics", price=Decimal("15.00"))
    make_item(name="Pricey Keyboard", category="Electronics", price=Decimal("120.00"))
    make_item(name="Chair", category="Furniture", price=Decimal("50.00"))

    response = api_client.get(
        ITEMS_URL, {"category": "Electronics", "price_min": "10", "price_max": "20"}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 1
    assert body["results"][0]["name"] == "Cheap Mouse"


@pytest.mark.django_db
def test_items_pagination_structure(api_client, make_item):
    for i in range(3):
        make_item(name=f"Item {i}", category="Misc", price=Decimal("1.00"))

    response = api_client.get(ITEMS_URL)

    assert response.status_code == 200
    body = response.json()
    assert set(body.keys()) == {"count", "next", "previous", "results"}
    assert body["count"] == 3


@pytest.mark.django_db
def test_items_invalid_price_min_returns_400(api_client, make_item):
    make_item(name="Mouse", category="Electronics", price=Decimal("10.00"))

    response = api_client.get(ITEMS_URL, {"price_min": "not-a-number"})

    assert response.status_code == 400
