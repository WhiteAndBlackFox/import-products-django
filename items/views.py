from django.core.cache import cache
from django.db.models import Avg
from rest_framework import generics
from rest_framework.response import Response
from rest_framework.views import APIView

from items.models import Item
from items.serializers import (
    CategoryAvgPriceSerializer,
    ItemFilterParamsSerializer,
    ItemSerializer,
)
from items.services.cache import STATS_CACHE_KEY


class ItemListView(generics.ListAPIView):
    serializer_class = ItemSerializer

    def get_queryset(self):
        params = ItemFilterParamsSerializer(data=self.request.query_params)
        params.is_valid(raise_exception=True)
        data = params.validated_data

        qs = Item.objects.only("id", "name", "category", "price", "updated_at").order_by("id")
        if data.get("category"):
            qs = qs.filter(category=data["category"])
        if data.get("price_min") is not None:
            qs = qs.filter(price__gte=data["price_min"])
        if data.get("price_max") is not None:
            qs = qs.filter(price__lte=data["price_max"])
        return qs


class AvgPriceByCategoryView(APIView):
    def get(self, request, *args, **kwargs):
        data = cache.get(STATS_CACHE_KEY)
        if data is None:
            data = list(
                Item.objects.values("category").annotate(avg_price=Avg("price")).order_by("category")
            )
            cache.set(STATS_CACHE_KEY, data, timeout=300)
        serializer = CategoryAvgPriceSerializer(data, many=True)
        return Response(serializer.data)
