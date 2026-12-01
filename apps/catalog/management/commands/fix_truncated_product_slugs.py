"""Management command to repair product slugs truncated by the legacy generator."""

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.catalog.models import Product
from apps.catalog.services import (
    generate_unique_slug,
    legacy_truncated_slug,
    record_product_slug_redirect,
)


class Command(BaseCommand):
    help = (
        "Find product slugs hard-truncated at the legacy 50-character limit "
        "and regenerate them at a word boundary. Runs as a dry run unless "
        "--apply is passed."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Persist the repaired slugs and store redirects for the old ones.",
        )

    def handle(self, *args, **options):
        apply_changes = options["apply"]
        changes = []

        for product in Product.objects.order_by("pk").only("pk", "name", "slug"):
            old_slug = product.slug
            if old_slug != legacy_truncated_slug(product.name):
                continue
            new_slug = generate_unique_slug(product, product.name)
            if new_slug != old_slug:
                changes.append((product, old_slug, new_slug))

        if not changes:
            self.stdout.write(self.style.SUCCESS("No truncated product slugs found."))
            return

        heading = "Applying" if apply_changes else "Dry run"
        self.stdout.write(f"{heading}: {len(changes)} product slug(s) need repair.")

        applied = 0
        for product, old_slug, new_slug in changes:
            self.stdout.write(f"  {product.pk}: {old_slug} -> {new_slug}")
            if not apply_changes:
                continue
            with transaction.atomic():
                locked = Product.objects.select_for_update().get(pk=product.pk)
                locked.slug = new_slug
                record_product_slug_redirect(locked, old_slug)
                locked.save(update_fields=["slug", "updated_at"])
            applied += 1

        if apply_changes:
            self.stdout.write(
                self.style.SUCCESS(f"Repaired {applied} product slug(s).")
            )
        else:
            self.stdout.write(
                self.style.WARNING(
                    "No changes written. Re-run with --apply to persist."
                )
            )
