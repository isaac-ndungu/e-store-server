"""Backfill ``Product.search_vector`` in batches for existing catalog rows."""

from django.core.management.base import BaseCommand
from django.db import connection

from apps.catalog.models import Product
from apps.catalog.search import update_product_search_vector


class Command(BaseCommand):
    """Populate stored search vectors in batches without touching production signals."""

    help = "Populate Product.search_vector in batches."

    def add_arguments(self, parser):
        """Register CLI options for batch size and dry-run mode."""
        parser.add_argument(
            "--batch-size",
            type=int,
            default=500,
            help="Number of products to process per batch (default: 500).",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report how many products would be indexed without writing.",
        )

    def handle(self, *args, **options):
        """Run the batched search-vector backfill."""
        batch_size = max(1, options["batch_size"])
        dry_run = options["dry_run"]
        queryset = (
            Product.objects.select_related("brand", "category")
            .prefetch_related("collection_memberships__collection")
            .order_by("pk")
        )
        total = queryset.count()
        if dry_run:
            self.stdout.write(f"Dry run: {total} products would be indexed.")
            return
        if connection.vendor != "postgresql":
            self.stdout.write(
                self.style.WARNING(
                    f"Skipping search_vector backfill on backend {connection.vendor!r}."
                )
            )
            return

        processed = 0
        last_pk = 0
        while True:
            batch = list(queryset.filter(pk__gt=last_pk)[:batch_size])
            if not batch:
                break
            for product in batch:
                update_product_search_vector(product)
            processed += len(batch)
            last_pk = batch[-1].pk
            self.stdout.write(f"Indexed {processed}/{total} products...")

        self.stdout.write(
            self.style.SUCCESS(f"Backfilled search_vector for {processed} products.")
        )
