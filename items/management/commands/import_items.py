from django.core.management.base import BaseCommand

from items.services.importer import run_import_and_invalidate_cache


class Command(BaseCommand):
    help = "Import items from IMPORT_SOURCE_URL (or the local data/mock_data.csv fallback)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--source",
            default=None,
            help="Override IMPORT_SOURCE_URL for this run.",
        )

    def handle(self, *args, **options):
        summary = run_import_and_invalidate_cache(source=options["source"])
        self.stdout.write(self.style.SUCCESS(f"Import finished: {summary}"))
