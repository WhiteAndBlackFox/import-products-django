import logging

from celery import shared_task

from items.services.cache import invalidate_stats_cache
from items.services.importer import run_import

logger = logging.getLogger("items")


@shared_task(bind=True, max_retries=3, default_retry_delay=60)
def import_items_task(self, source: str | None = None):
    try:
        summary = run_import(source=source)
    except Exception as exc:
        logger.exception("Scheduled import task failed")
        raise self.retry(exc=exc) from exc
    invalidate_stats_cache()
    return summary
