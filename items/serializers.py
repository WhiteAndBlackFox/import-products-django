from rest_framework import serializers

from items.models import Item


class ItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = Item
        fields = ["id", "name", "category", "price", "updated_at"]


class ItemFilterParamsSerializer(serializers.Serializer):
    category = serializers.CharField(required=False, allow_blank=False)
    price_min = serializers.DecimalField(max_digits=12, decimal_places=2, required=False)
    price_max = serializers.DecimalField(max_digits=12, decimal_places=2, required=False)


class CategoryAvgPriceSerializer(serializers.Serializer):
    category = serializers.CharField()
    avg_price = serializers.DecimalField(max_digits=12, decimal_places=2)
