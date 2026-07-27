from django.core.cache import cache

STATS_CACHE_KEY = "stats:avg_price_by_category"


def invalidate_stats_cache() -> None:
    cache.delete(STATS_CACHE_KEY)
