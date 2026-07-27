from decimal import Decimal

import pytest
from django.core.cache import cache
from django.utils import timezone
from rest_framework.test import APIClient

from items.models import Item


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def api_client():
    return APIClient()


@pytest.fixture
def make_item(db):
    def _make_item(**kwargs):
        defaults = {
            "name": "Test Item",
            "category": "Test",
            "price": Decimal("10.00"),
            "updated_at": timezone.now(),
        }
        defaults.update(kwargs)
        return Item.objects.create(**defaults)

    return _make_item
