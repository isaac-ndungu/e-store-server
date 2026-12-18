"""Selectors for the catalog app.

Optimized read-only query helpers that keep views thin and give a single
reference for how catalog data is fetched. Every queryset uses
``select_related`` / ``prefetch_related`` / ``annotate`` to prevent N+1
queries.
"""

from datetime import timedelta

from django.db.models import Case, Count, IntegerField, Prefetch, Q, Value, When
from django.utils import timezone

from apps.catalog.models import Brand, Category, Product, ProductImage, RelatedProduct

# Popularity is measured over a rolling window so a product that was viewed
# heavily once does not stay pinned to the top forever.
POPULARITY_WINDOW_DAYS = 30

# Related cards stay bounded so a detail page never renders an endless grid.
RELATED_PRODUCTS_LIMIT = 8


def get_active_categories():
    """Return active categories for public browsing.

    Annotates each category with its product count so list serialization
    does not fire a count query per row.

    Returns:
        QuerySet: active ``Category`` rows with a ``product_count``
            annotation.
    """
    return (
        Category.objects.filter(is_active=True)
        .select_related("parent")
        .annotate(
            product_count=Count(
                "products",
                filter=Q(products__is_active=True, products__is_discontinued=False),
            )
        )
        .order_by("sort_order", "name")
    )


def get_active_brands():
    """Return all brands for browsing and management.

    Annotates each brand with its product count to avoid a count query per
    row during list serialization.

    Returns:
        QuerySet: ``Brand`` rows with a ``product_count`` annotation,
            ordered by name.
    """
    return (
        Brand.objects.all()
        .annotate(
            product_count=Count(
                "products",
                filter=Q(products__is_active=True, products__is_discontinued=False),
            )
        )
        .order_by("name")
    )


def get_product_list_queryset():
    """Return the base queryset for the public product list.

    Pre-fetches category, brand, and the primary image to avoid N+1 on list
    serialization. Only returns active, non-discontinued products.

    Returns:
        QuerySet: optimised product queryset.
    """
    return (
        Product.objects.filter(is_active=True, is_discontinued=False)
        .select_related("category", "brand")
        .prefetch_related(
            Prefetch(
                "images",
                queryset=ProductImage.objects.filter(is_primary=True),
                to_attr="primary_images",
            )
        )
        .only(
            "id",
            "name",
            "slug",
            "sku",
            "price",
            "compare_at_price",
            "stock_status",
            "short_description",
            "product_type",
            "category_id",
            "brand_id",
            "is_active",
            "is_featured",
            "tax_class",
            "average_rating",
            "review_count",
            "created_at",
        )
    )


def get_product_by_slug(
    slug,
    include_inactive=False,
    include_faqs=True,
    include_related=True,
):
    """Return a product by slug with all detail prefetches, or ``None``.

    For public endpoints, ``include_inactive`` is ``False`` so inactive or
    discontinued products return ``None`` (triggering a 404). Admin
    endpoints pass ``True`` to see all products.

    Args:
        slug (str): the product slug.
        include_inactive (bool): whether to include inactive products.
        include_faqs (bool): whether to prefetch the product's FAQs. Callers
            that do not serialize FAQs skip that query.
        include_related (bool): whether to prefetch related products. Callers
            that do not serialize related products skip that query.

    Returns:
        Product | None: the matching product with prefetched relations.
    """
    qs = Product.objects.select_related(
        "category",
        "brand",
        "replacement_product",
    ).prefetch_related(
        "pricing_tiers",
        "images",
    )
    if include_related:
        qs = qs.prefetch_related(
            Prefetch(
                "related_from",
                queryset=RelatedProduct.objects.select_related(
                    "related_product__category",
                    "related_product__brand",
                )
                .prefetch_related(
                    Prefetch(
                        "related_product__images",
                        queryset=ProductImage.objects.filter(is_primary=True),
                        to_attr="primary_images",
                    )
                )
                .order_by("sort_order"),
            )
        )
    if include_faqs:
        qs = qs.prefetch_related("faqs")
    if not include_inactive:
        qs = qs.filter(is_active=True, is_discontinued=False)
    return qs.filter(slug=slug).first()


def get_all_products_admin():
    """Return all products for admin management (includes inactive).

    Returns:
        QuerySet: all products with prefetched relations.
    """
    return (
        Product.objects.select_related("category", "brand")
        .prefetch_related(
            Prefetch(
                "images",
                queryset=ProductImage.objects.filter(is_primary=True),
                to_attr="primary_images",
            )
        )
        .order_by("-created_at")
    )


def order_by_popularity(queryset):
    """Order products by real view counts from the last 30 days.

    Uses the durable ``ProductViewEvent`` history (exposed through the
    ``view_events`` reverse relation) rather than inventing a popularity
    score. Ties fall back to review volume and recency so a catalog with no
    view history still has a stable order.

    Args:
        queryset (QuerySet): the already-filtered product queryset.

    Returns:
        QuerySet: the queryset annotated with ``view_count`` and ordered most
            viewed first.
    """
    since = timezone.now() - timedelta(days=POPULARITY_WINDOW_DAYS)
    return queryset.annotate(
        view_count=Count(
            "view_events",
            filter=Q(view_events__created_at__gte=since),
        )
    ).order_by("-view_count", "-review_count", "-created_at", "-id")


def _related_product_candidates(product):
    """Return active, in-stock products that can fill a related grid.

    Args:
        product (Product): the product whose page is being rendered.

    Returns:
        QuerySet: active, non-discontinued products excluding the current
            product and anything out of stock, with card relations loaded.
    """
    return (
        Product.objects.filter(is_active=True, is_discontinued=False)
        .exclude(pk=product.pk)
        .exclude(stock_status="out_of_stock")
        .select_related("category", "brand")
        .prefetch_related(
            Prefetch(
                "images",
                queryset=ProductImage.objects.filter(is_primary=True),
                to_attr="primary_images",
            )
        )
        .only(
            "id",
            "name",
            "slug",
            "sku",
            "price",
            "compare_at_price",
            "stock_status",
            "short_description",
            "product_type",
            "category_id",
            "brand_id",
            "is_active",
            "is_featured",
            "tax_class",
            "average_rating",
            "review_count",
            "created_at",
        )
    )


def _is_related_candidate(product):
    """Return whether a curated link's target can appear in the related grid."""
    return (
        product.is_active
        and not product.is_discontinued
        and product.stock_status != "out_of_stock"
    )


def get_related_products(product, limit=RELATED_PRODUCTS_LIMIT):
    """Return related products, preferring curated links over generated ones.

    Selection order is curated cross-links, then products in the same
    category, same brand, parent category (including siblings), and finally
    the catalog's best-performing items. Candidates are always active,
    not discontinued, not out of stock, and never include the current product.

    Args:
        product (Product): the product whose detail page is being rendered.
        limit (int): maximum number of cards to return.

    Returns:
        list[Product]: related products in display order.
    """
    if limit <= 0:
        return []

    seen = {product.pk}
    related = []

    links = list(product.related_from.all())
    for link in links:
        candidate = link.related_product
        if candidate.pk in seen or not _is_related_candidate(candidate):
            continue
        seen.add(candidate.pk)
        related.append(candidate)
        if len(related) >= limit:
            return related

    category_id = product.category_id
    brand_id = product.brand_id
    parent_id = product.category.parent_id if product.category_id else None

    conditions = Q()
    priorities = []
    if category_id is not None:
        conditions |= Q(category_id=category_id)
        priorities.append(When(category_id=category_id, then=Value(0)))
    if brand_id is not None:
        conditions |= Q(brand_id=brand_id)
        priorities.append(When(brand_id=brand_id, then=Value(1)))
    if parent_id is not None:
        parent_branch = Q(category_id=parent_id) | Q(category__parent_id=parent_id)
        conditions |= parent_branch
        priorities.append(When(parent_branch, then=Value(2)))

    if conditions:
        remaining = limit - len(related)
        candidates = (
            _related_product_candidates(product)
            .filter(conditions)
            .exclude(pk__in=seen)
            .annotate(
                related_priority=Case(
                    *priorities,
                    default=Value(3),
                    output_field=IntegerField(),
                )
            )
            .order_by("related_priority", "-is_featured", "-created_at", "pk")[
                :remaining
            ]
        )
        for candidate in candidates:
            seen.add(candidate.pk)
            related.append(candidate)

    if len(related) < limit:
        remaining = limit - len(related)
        popular = order_by_popularity(
            _related_product_candidates(product).exclude(pk__in=seen)
        )[:remaining]
        related.extend(popular)

    return related
