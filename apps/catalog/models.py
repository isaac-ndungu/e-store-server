"""Data models for the catalog app.

Defines the product catalog: hierarchical ``Category`` tree, ``Brand`` registry,
``Product`` sellable unit with pricing and stock status, ``ProductImage``
gallery, ``RelatedProduct`` cross-links, volume-based ``PricingTier``, and
``FacetDefinition`` metadata that drives the faceted search endpoint.

Money fields are ``DecimalField`` throughout  -  never ``float``  -  to avoid
rounding errors in price and discount calculations.
"""

from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVectorField
from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.db import models
from django.db.models.functions import Lower

from apps.catalog.constants import SLUG_MAX_LENGTH
from apps.catalog.validators import validate_image_upload, validate_pdf_upload


class Category(models.Model):
    """A hierarchical product category.

    Categories form a tree via the self-referential ``parent`` FK. Leaf
    categories contain products; parent categories group sub-categories for
    navigation. ``slug`` is unique and used in storefront URLs. ``sort_order``
    controls manual display sequence, with ``name`` breaking ties.
    """

    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.CASCADE, related_name="children"
    )
    name = models.CharField(max_length=255)
    slug = models.SlugField(max_length=SLUG_MAX_LENGTH, unique=True)
    description = models.TextField(blank=True)
    image = models.ImageField(
        upload_to="categories/", blank=True, validators=[validate_image_upload]
    )
    meta_title = models.CharField(max_length=255, blank=True)
    meta_description = models.TextField(blank=True)
    sort_order = models.PositiveIntegerField(default=0, db_index=True)
    is_active = models.BooleanField(default=True)
    hidden_trust_badges = models.JSONField(
        default=list,
        blank=True,
        help_text="Trust badges hidden for products in this category.",
    )

    class Meta:
        verbose_name_plural = "categories"
        ordering = ["sort_order", "name"]
        indexes = [
            models.Index(fields=["slug"], name="cat_slug_idx"),
            models.Index(fields=["is_active"], name="cat_active_idx"),
            GinIndex(
                name="cat_name_trgm_idx",
                fields=["name"],
                opclasses=["gin_trgm_ops"],
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(parent=models.F("pk")),
                name="category_no_self_parent",
            ),
        ]

    def __str__(self):
        return self.name


class Brand(models.Model):
    """A product brand or manufacturer.

    ``is_authorized_dealer`` flags whether the business is an authorized
    dealer for this brand  -  displayed as a trust signal on the storefront.
    """

    name = models.CharField(max_length=255)
    slug = models.SlugField(max_length=SLUG_MAX_LENGTH, unique=True)
    logo = models.ImageField(
        upload_to="brands/", blank=True, validators=[validate_image_upload]
    )
    description = models.TextField(blank=True)
    is_authorized_dealer = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        indexes = [
            models.Index(fields=["slug"], name="brand_slug_idx"),
            GinIndex(
                name="brand_name_trgm_idx",
                fields=["name"],
                opclasses=["gin_trgm_ops"],
            ),
        ]

    def __str__(self):
        return self.name


class Product(models.Model):
    """A sellable product in the catalog.

    Each product is a single sellable unit carrying its own ``sku``,
    ``price``, and optional ``compare_at_price`` / ``cost_price``.
    ``package_weight`` and ``package_dimensions`` are staff reference data
    for quoting delivery, not inputs to any fee formula. ``stock_status``
    is set manually by staff  -  there is no quantity tracking behind it.

    Products also carry structured ``specs`` (JSON) and ``features`` (JSON)
    for display and faceted search. The ``tax_class`` field determines VAT
    treatment at checkout  -  a cart can mix standard/zero-rated/exempt products,
    so tax is always computed per line item, never from a single flat rate.

    ``last_restocked_at`` drives the ``restocked`` smart-collection rule.
    """

    PRODUCT_TYPE_CHOICES = (
        ("physical", "Physical"),
        ("digital", "Digital"),
        ("service", "Service"),
    )
    CONDITION_CHOICES = (
        ("new", "New"),
        ("open_box", "Open Box"),
        ("refurbished", "Refurbished"),
        ("floor_model", "Floor Model"),
    )
    TAX_CLASS_CHOICES = (
        ("standard", "Standard VAT"),
        ("zero_rated", "Zero-rated"),
        ("exempt", "Exempt"),
    )
    WARRANTY_TYPE_CHOICES = (
        ("manufacturer", "Manufacturer"),
        ("dealer", "Dealer/Local"),
    )
    STOCK_STATUS_CHOICES = (
        ("in_stock", "In Stock"),
        ("low_stock", "Low Stock"),
        ("out_of_stock", "Out of Stock"),
    )

    product_type = models.CharField(
        max_length=20, choices=PRODUCT_TYPE_CHOICES, default="physical"
    )
    category = models.ForeignKey(
        Category,
        on_delete=models.SET_NULL,
        null=True,
        related_name="products",
    )
    brand = models.ForeignKey(
        Brand,
        on_delete=models.SET_NULL,
        null=True,
        related_name="products",
    )
    name = models.CharField(max_length=255)
    slug = models.SlugField(max_length=SLUG_MAX_LENGTH, unique=True)
    sku = models.CharField(max_length=100, unique=True)
    supplier_sku = models.CharField(max_length=100, blank=True)
    price = models.DecimalField(max_digits=12, decimal_places=2)
    compare_at_price = models.DecimalField(
        max_digits=12, decimal_places=2, blank=True, null=True
    )
    cost_price = models.DecimalField(
        max_digits=12, decimal_places=2, blank=True, null=True
    )
    barcode = models.CharField(max_length=100, blank=True)
    weight = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True)
    dimensions = models.JSONField(default=dict, blank=True)
    package_weight = models.DecimalField(
        max_digits=10, decimal_places=2, blank=True, null=True
    )
    package_dimensions = models.JSONField(default=dict, blank=True)
    pieces_per_unit = models.PositiveIntegerField(default=1)
    stock_status = models.CharField(
        max_length=20,
        choices=STOCK_STATUS_CHOICES,
        default="in_stock",
        help_text="Staff-set availability. No quantity is tracked behind it.",
    )
    expected_restock_date = models.DateField(null=True, blank=True)
    short_description = models.CharField(max_length=500, blank=True)
    description = models.TextField()
    specs = models.JSONField(default=dict, blank=True)
    features = models.JSONField(default=list, blank=True)
    is_active = models.BooleanField(default=True)
    is_featured = models.BooleanField(default=False)
    kebs_certification_number = models.CharField(max_length=100, blank=True)
    country_of_origin = models.CharField(max_length=100, blank=True)
    hs_code = models.CharField(max_length=20, blank=True)
    voltage_rating = models.CharField(max_length=50, blank=True)
    frequency_rating = models.CharField(max_length=20, blank=True)
    wattage = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True
    )
    manufacturer_model_number = models.CharField(max_length=100, blank=True)
    manual_pdf = models.FileField(
        upload_to="products/manuals/", blank=True, validators=[validate_pdf_upload]
    )
    installation_guide_pdf = models.FileField(
        upload_to="products/guides/", blank=True, validators=[validate_pdf_upload]
    )
    datasheet_pdf = models.FileField(
        upload_to="products/datasheets/", blank=True, validators=[validate_pdf_upload]
    )
    warranty_duration_months = models.PositiveIntegerField(null=True, blank=True)
    warranty_type = models.CharField(
        max_length=20, choices=WARRANTY_TYPE_CHOICES, blank=True
    )
    warranty_provider = models.CharField(max_length=255, blank=True)
    warranty_terms = models.TextField(blank=True)
    requires_professional_installation = models.BooleanField(default=False)
    requires_two_person_delivery = models.BooleanField(default=False)
    is_fragile = models.BooleanField(default=False)
    condition = models.CharField(
        max_length=20, choices=CONDITION_CHOICES, default="new"
    )
    is_discontinued = models.BooleanField(default=False)
    replacement_product = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="superseded_by",
    )
    last_restocked_at = models.DateTimeField(null=True, blank=True)
    is_returnable = models.BooleanField(default=True)
    restocking_fee_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=0
    )
    tax_class = models.CharField(
        max_length=20, choices=TAX_CLASS_CHOICES, default="standard"
    )
    average_rating = models.DecimalField(max_digits=3, decimal_places=2, default=0)
    review_count = models.PositiveIntegerField(default=0)
    meta_title = models.CharField(max_length=255, blank=True)
    meta_description = models.TextField(blank=True)
    gtin = models.CharField(max_length=20, blank=True)
    hidden_trust_badges = models.JSONField(
        default=list,
        blank=True,
        help_text="Trust badges hidden on this product's detail page.",
    )
    search_vector = SearchVectorField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["slug"], name="prod_slug_idx"),
            models.Index(fields=["sku"], name="prod_sku_idx"),
            models.Index(fields=["name"], name="prod_name_idx"),
            models.Index(fields=["is_active"], name="prod_active_idx"),
            models.Index(
                fields=["is_active", "is_discontinued"],
                name="prod_active_discont_idx",
            ),
            models.Index(fields=["is_discontinued"], name="prod_discont_idx"),
            models.Index(fields=["price"], name="prod_price_idx"),
            models.Index(fields=["last_restocked_at"], name="prod_restocked_idx"),
            models.Index(fields=["stock_status"], name="prod_stock_status_idx"),
            models.Index(fields=["is_featured"], name="prod_featured_idx"),
            models.Index(fields=["category"], name="prod_category_idx"),
            models.Index(fields=["brand"], name="prod_brand_idx"),
            models.Index(fields=["product_type"], name="prod_ptype_idx"),
            models.Index(fields=["tax_class"], name="prod_taxclass_idx"),
            models.Index(fields=["average_rating"], name="prod_rating_idx"),
            models.Index(fields=["review_count"], name="prod_review_idx"),
            models.Index(fields=["-created_at"], name="prod_created_idx"),
            GinIndex(
                name="prod_specs_gin_idx",
                fields=["specs"],
                opclasses=["jsonb_path_ops"],
            ),
            GinIndex(
                name="prod_name_trgm_idx",
                fields=["name"],
                opclasses=["gin_trgm_ops"],
            ),
            GinIndex(
                name="prod_sku_trgm_idx",
                fields=["sku"],
                opclasses=["gin_trgm_ops"],
            ),
            GinIndex(
                name="prod_short_desc_trgm_idx",
                fields=["short_description"],
                opclasses=["gin_trgm_ops"],
            ),
            GinIndex(
                name="prod_desc_trgm_idx",
                fields=["description"],
                opclasses=["gin_trgm_ops"],
            ),
            GinIndex(
                name="prod_search_vec_gin_idx",
                fields=["search_vector"],
            ),
            GinIndex(
                name="prod_model_num_trgm_idx",
                fields=["manufacturer_model_number"],
                opclasses=["gin_trgm_ops"],
            ),
            models.Index(fields=["supplier_sku"], name="prod_supplier_sku_idx"),
            models.Index(fields=["barcode"], name="prod_barcode_idx"),
            models.Index(fields=["gtin"], name="prod_gtin_idx"),
            models.Index(
                fields=["manufacturer_model_number"], name="prod_model_num_idx"
            ),
        ]

    def __str__(self):
        return self.name


class ProductSlugRedirect(models.Model):
    """A retired product slug that permanently redirects to the live one.

    Stores every old slug before a rename so existing links, search results,
    and printed QR codes keep resolving. Deleting a product removes its
    redirect rows with it.
    """

    product = models.ForeignKey(
        Product, related_name="slug_redirects", on_delete=models.CASCADE
    )
    old_slug = models.SlugField(max_length=SLUG_MAX_LENGTH, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name_plural = "product slug redirects"

    def __str__(self):
        return f"{self.old_slug} -> {self.product.slug}"


class ProductImage(models.Model):
    """An image in a product's gallery.

    ``is_primary`` marks the hero/thumbnail image. ``sort_order`` controls
    display sequence. Images are validated on upload for format (JPEG, PNG,
    WebP, AVIF) and size (max 10 MB), then resized/re-encoded into the
    responsive variant set recorded in ``image_sources`` (AVIF/WebP at fixed
    widths). Storefront URLs come from ``image_sources``; the original byte
    stream in ``image`` is not served to browsers.
    """

    product = models.ForeignKey(
        Product, related_name="images", on_delete=models.CASCADE
    )
    image = models.ImageField(
        upload_to="products/images/",
        validators=[validate_image_upload],
    )
    alt_text = models.CharField(max_length=255, blank=True)
    is_primary = models.BooleanField(default=False)
    sort_order = models.PositiveIntegerField(default=0)
    image_sources = models.JSONField(
        default=list,
        blank=True,
        help_text="Processed variant metadata: width, format, and URL per image.",
    )

    class Meta:
        ordering = ["sort_order"]
        verbose_name_plural = "product images"
        indexes = [
            models.Index(fields=["product", "sort_order"], name="img_prod_sort_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["product"],
                condition=models.Q(is_primary=True),
                name="unique_primary_image_per_product",
            )
        ]

    def __str__(self):
        return f"Image for {self.product_id} ({self.sort_order})"


class ProductFAQ(models.Model):
    """A product-specific question and answer shown on the detail page.

    FAQs are ordered by ``position`` and belong entirely to one product.
    Deleting a product removes its FAQs. Questions are unique per product
    ignoring case so staff cannot save the same question twice.
    """

    product = models.ForeignKey(Product, related_name="faqs", on_delete=models.CASCADE)
    question = models.CharField(max_length=200)
    answer = models.TextField(max_length=1500)
    position = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["position", "id"]
        indexes = [
            models.Index(fields=["product", "position"], name="faq_prod_pos_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["product", "position"],
                name="unique_faq_position_per_product",
            ),
            models.UniqueConstraint(
                "product",
                Lower("question"),
                name="unique_faq_question_per_product",
            ),
        ]

    def __str__(self):
        return self.question[:80]

    def clean(self):
        """Normalize FAQ text and enforce the API's content rules."""
        super().clean()

        from apps.catalog.services import (
            FAQ_ANSWER_MIN_LENGTH,
            FAQ_MAX_ITEMS,
            FAQ_QUESTION_MIN_LENGTH,
            normalize_faq_answer,
            normalize_faq_question,
        )

        self.question = normalize_faq_question(self.question)
        self.answer = normalize_faq_answer(self.answer)
        errors = {}

        if self.question:
            if len(self.question) < FAQ_QUESTION_MIN_LENGTH:
                errors["question"] = (
                    f"Question must be at least {FAQ_QUESTION_MIN_LENGTH} characters."
                )
            elif "<" in self.question or ">" in self.question:
                errors["question"] = "Use plain text only; HTML is not allowed."

        if self.answer:
            if len(self.answer) < FAQ_ANSWER_MIN_LENGTH:
                errors["answer"] = (
                    f"Answer must be at least {FAQ_ANSWER_MIN_LENGTH} characters."
                )
            elif "<" in self.answer or ">" in self.answer:
                errors["answer"] = "Use plain text only; HTML is not allowed."

        if self.product_id:
            siblings = ProductFAQ.objects.filter(product_id=self.product_id)
            if self.pk:
                siblings = siblings.exclude(pk=self.pk)

            if (
                self.question
                and siblings.filter(question__iexact=self.question).exists()
            ):
                errors["question"] = "This question is already used on this product."

            if siblings.count() >= FAQ_MAX_ITEMS:
                errors[NON_FIELD_ERRORS] = (
                    f"A product can have at most {FAQ_MAX_ITEMS} questions."
                )

            if (
                self.position is not None
                and siblings.filter(position=self.position).exists()
            ):
                errors["position"] = "This position is already used on this product."

        if errors:
            raise ValidationError(errors)


class RelatedProduct(models.Model):
    """A cross-link between two products (accessory, alternative, upgrade).

    ``relation_type`` drives storefront display labels and filtering.
    ``sort_order`` controls display sequence within a relation type.
    """

    RELATION_TYPE_CHOICES = (
        ("accessory", "Accessory"),
        ("alternative", "Alternative"),
        ("upgrade", "Upgrade"),
    )

    product = models.ForeignKey(
        Product, related_name="related_from", on_delete=models.CASCADE
    )
    related_product = models.ForeignKey(
        Product, related_name="related_to", on_delete=models.CASCADE
    )
    relation_type = models.CharField(max_length=20, choices=RELATION_TYPE_CHOICES)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["sort_order"]
        indexes = [
            models.Index(
                fields=["product", "relation_type"], name="relprod_prod_type_idx"
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["product", "related_product"],
                name="unique_related_product_link",
            ),
            models.CheckConstraint(
                condition=~models.Q(product=models.F("related_product")),
                name="related_product_no_self_link",
            ),
        ]

    def __str__(self):
        return f"{self.product_id} → {self.related_product_id} ({self.relation_type})"


class PricingTier(models.Model):
    """Volume-based pricing for a product.

    When a customer orders ``min_quantity`` or more of a product, the
    ``unit_price`` applies. Tiers are evaluated in ascending
    ``min_quantity`` order; the highest qualifying tier wins.
    """

    product = models.ForeignKey(
        Product, related_name="pricing_tiers", on_delete=models.CASCADE
    )
    min_quantity = models.PositiveIntegerField()
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        ordering = ["min_quantity"]
        indexes = [
            models.Index(fields=["product", "min_quantity"], name="tier_prod_qty_idx"),
        ]

    def __str__(self):
        return f"Tier {self.min_quantity}+ for {self.product_id}"


class FacetDefinition(models.Model):
    """Metadata describing a filterable facet for the product catalog.

    ``source_field`` determines which underlying data store is queried:
    ``product_specs`` for the JSON field, or ``product_field`` for direct
    model columns.

    ``key`` is the JSON key path (required for the JSON source) and
    ``field_name`` is the Django model field name (required for the
    relational source). Both must be consistent with the ``source_field``  -
    the ``clean()`` method enforces this.
    """

    SOURCE_CHOICES = (
        ("product_specs", "Product.specs (JSON)"),
        ("product_field", "Direct Product field"),
    )
    FACET_TYPE_CHOICES = (
        ("choice", "Choice"),
        ("range", "Range"),
    )

    # Direct model fields a facet may be defined over. Anything storefronts
    # will never filter by  -  timestamps, supplier cost, internal IDs  -  is
    # deliberately excluded so a misconfigured facet can't build a query
    # over a non-facet column. Availability (``stock_status``/``is_active``)
    # and ``price`` stay facetable: hiding unavailable items and bounding
    # prices are core catalog-filtering behavior.
    FACETABLE_PRODUCT_FIELDS = frozenset(
        {
            "product_type",
            "condition",
            "tax_class",
            "warranty_type",
            "country_of_origin",
            "voltage_rating",
            "frequency_rating",
            "wattage",
            "warranty_duration_months",
            "is_featured",
            "is_active",
            "stock_status",
            "price",
        }
    )

    name = models.CharField(max_length=100)
    key = models.CharField(
        max_length=100,
        blank=True,
        help_text="JSON key path  -  required when source is product_specs.",
    )
    field_name = models.CharField(
        max_length=100,
        blank=True,
        help_text="Model field name  -  required when source is product_field.",
    )
    source_field = models.CharField(max_length=20, choices=SOURCE_CHOICES)
    facet_type = models.CharField(
        max_length=20, choices=FACET_TYPE_CHOICES, default="choice"
    )
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "name"]
        indexes = [
            models.Index(fields=["is_active"], name="facet_active_idx"),
        ]

    def __str__(self):
        return f"{self.name} ({self.get_source_field_display()})"

    def clean(self):
        """Validate the ``key``/``field_name`` pairing and facetable sources.

        ``key`` is required for JSON sources; ``field_name`` must name a
        facetable column for relational sources.

        Raises:
            ValidationError: if the field pairing is inconsistent.
        """
        super().clean()
        json_sources = {"product_specs"}

        if self.source_field in json_sources and not self.key:
            raise ValidationError(
                {
                    "key": (
                        f"'key' is required when source_field is "
                        f"'{self.source_field}'."
                    )
                }
            )
        if self.source_field == "product_field":
            if not self.field_name:
                raise ValidationError(
                    {"field_name": "'field_name' is required for this source."}
                )
            if self.field_name not in self.FACETABLE_PRODUCT_FIELDS:
                raise ValidationError(
                    {
                        "field_name": (
                            f"'{self.field_name}' is not in the allowlist of "
                            "facetable product fields."
                        )
                    }
                )
