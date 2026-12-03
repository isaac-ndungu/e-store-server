"""Data model for the core app.

Holds the single runtime business-settings record (``SiteConfig``), the
data-level counterpart to ``config/settings.py``. ``config/`` is deployed
code configuration; ``SiteConfig`` is staff-editable business data (VAT rate,
KRA PIN, legal copy, feature toggles) that changes without a deploy.
"""

from django.db import models

from apps.catalog.validators import validate_image_upload


def default_site_settings():
    """Return the recommended default ``settings`` JSON for a fresh install.

    Seeds every feature toggle and business constant downstream (loyalty
    rates, shipping VAT) with a sensible
    starting value out of the box. Because staff can edit ``settings`` at
    runtime, readers must still use ``.get(key, default)`` rather than direct
    indexing.

    Returns:
        dict: the default ``settings`` payload.
    """
    return {
        "product_type": "appliance",
        "currency": "KES",
        "enable_bundles": True,
        "enable_loyalty": True,
        "enable_social_proof": True,
        "enable_reviews": True,
        "payment_methods": ["mpesa", "cod", "bank_transfer"],
        "default_payment_method": "mpesa",
        "smart_collection_refresh_minutes": 15,
        "loyalty_points_earned_per_kes_spent": 1,
        "loyalty_points_per_kes_redeemed": 10,
        "shipping_is_vatable": True,
        "whatsapp_number": "",
        "order_intake_email": "",
        "inquiry_retention_days": 180,
    }


class SiteConfig(models.Model):
    """Runtime-editable business settings singleton, distinct from ``settings.py``.

    Exactly one row exists, pinned to ``pk=1`` by ``save()`` and addressed via
    ``load()``. Because the VAT rate and KRA PIN live here, the singleton must
    never be deleted or duplicated  -  the ``pk=1`` pin and the admin guards below
    enforce that.
    """

    RETURN_POLICY_CATEGORY_CHOICES = (
        ("finite_window", "Finite return window"),
        ("not_permitted", "Returns not permitted"),
        ("unlimited", "Unlimited return window"),
    )
    RETURN_METHOD_CHOICES = (
        ("return_by_mail", "Return by mail"),
        ("return_in_store", "Return in store"),
        ("return_at_kiosk", "Return at kiosk"),
    )
    RETURN_FEE_CHOICES = (
        ("free_return", "Free returns"),
        ("return_shipping_fees", "Merchant charges return shipping"),
        ("return_fees_customer_responsibility", "Customer pays return shipping"),
    )
    RETURN_FEE_PAYER_CHOICES = (
        ("merchant", "Merchant"),
        ("customer", "Customer"),
    )
    SHIPPING_RATE_MODE_CHOICES = (
        ("free", "Free"),
        ("flat", "Flat rate"),
    )

    site_name = models.CharField(max_length=255, default="My Store")
    tagline = models.CharField(max_length=255, blank=True)
    domain = models.CharField(max_length=255, blank=True)
    logo = models.ImageField(
        upload_to="site/logo/",
        blank=True,
        validators=[validate_image_upload],
    )
    favicon = models.ImageField(
        upload_to="site/favicon/",
        blank=True,
        validators=[validate_image_upload],
    )
    theme = models.JSONField(default=dict)
    settings = models.JSONField(default=default_site_settings)
    contact_email = models.EmailField(blank=True)
    support_phone = models.CharField(max_length=20, blank=True)
    whatsapp_number = models.CharField(
        max_length=20,
        blank=True,
        help_text="Business WhatsApp number in international format, e.g. 254712345678.",
    )
    order_intake_email = models.EmailField(
        blank=True,
        help_text="Mailbox that receives customer order emails.",
    )
    inquiry_response_promise = models.CharField(
        max_length=200,
        blank=True,
        default="We reply within 15 minutes, 8am to 8pm.",
        help_text="Reply-time promise shown on the inquiry confirmation screen.",
    )
    facebook_url = models.URLField(
        blank=True,
        default="",
        help_text="Full Facebook page URL, blank to hide the link.",
    )
    instagram_url = models.URLField(
        blank=True,
        default="",
        help_text="Full Instagram profile URL, blank to hide the link.",
    )
    tiktok_url = models.URLField(
        blank=True,
        default="",
        help_text="Full TikTok profile URL, blank to hide the link.",
    )
    meta_pixel_id = models.CharField(
        max_length=32,
        blank=True,
        default="",
        help_text="Meta Pixel numeric dataset ID for ads measurement, blank to keep tracking dormant.",
    )
    social_links = models.JSONField(default=dict, blank=True)
    kra_pin = models.CharField(max_length=20, blank=True)
    business_registration_number = models.CharField(max_length=50, blank=True)
    physical_address = models.TextField(blank=True)
    return_policy_text = models.TextField(blank=True)
    return_policy_category = models.CharField(
        max_length=20,
        choices=RETURN_POLICY_CATEGORY_CHOICES,
        blank=True,
        default="",
        help_text="Return window type. Leave blank to omit return policy markup.",
    )
    return_policy_days = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Days allowed for a finite return window.",
    )
    return_policy_method = models.CharField(
        max_length=20,
        choices=RETURN_METHOD_CHOICES,
        blank=True,
        default="",
        help_text="How customers return an item.",
    )
    return_policy_fees = models.CharField(
        max_length=40,
        choices=RETURN_FEE_CHOICES,
        blank=True,
        default="",
        help_text="Who carries the return shipping cost.",
    )
    return_policy_fee_payer = models.CharField(
        max_length=20,
        choices=RETURN_FEE_PAYER_CHOICES,
        blank=True,
        default="",
        help_text="Party paying any return fee.",
    )
    return_policy_fee_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Return fee in KES, when the customer pays a fixed amount.",
    )
    return_policy_country = models.CharField(
        max_length=2,
        blank=True,
        default="",
        help_text="ISO 3166-1 alpha-2 country the return policy applies to.",
    )
    return_policy_summary = models.TextField(
        blank=True,
        default="",
        help_text="Plain-language return policy summary shown on the returns page.",
    )
    shipping_nairobi_mode = models.CharField(
        max_length=10,
        choices=SHIPPING_RATE_MODE_CHOICES,
        blank=True,
        default="",
        help_text="Free or flat-rate delivery within Nairobi.",
    )
    shipping_nairobi_rate = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Flat delivery rate in KES within Nairobi.",
    )
    shipping_rest_of_kenya_mode = models.CharField(
        max_length=10,
        choices=SHIPPING_RATE_MODE_CHOICES,
        blank=True,
        default="",
        help_text="Free or flat-rate delivery in the rest of Kenya.",
    )
    shipping_rest_of_kenya_rate = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Flat delivery rate in KES for the rest of Kenya.",
    )
    shipping_handling_days_min = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Minimum dispatch days after an order is confirmed.",
    )
    shipping_handling_days_max = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Maximum dispatch days after an order is confirmed.",
    )
    shipping_transit_days_min = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Minimum delivery days after dispatch.",
    )
    shipping_transit_days_max = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Maximum delivery days after dispatch.",
    )
    shipping_destination_country = models.CharField(
        max_length=2,
        blank=True,
        default="",
        help_text="ISO 3166-1 alpha-2 destination country for delivery.",
    )
    shipping_policy_summary = models.TextField(
        blank=True,
        default="",
        help_text="Plain-language delivery policy summary shown on the delivery page.",
    )
    cooling_off_period_days = models.PositiveIntegerField(default=7)
    standard_vat_rate = models.DecimalField(
        max_digits=5, decimal_places=2, default=16.00
    )

    def save(self, *args, **kwargs):
        """Force the singleton identity: every write lands on the same row.

        ``force_insert`` must be dropped: ``objects.create()`` and
        ``get_or_create()`` pass it, which would make Django INSERT a duplicate
        row with ``pk=1`` instead of updating the existing one. The cached
        read is dropped so the next load sees the fresh values.
        """
        self.pk = 1
        kwargs.pop("force_insert", None)
        super().save(*args, **kwargs)
        try:
            from apps.core.cache import invalidate_site_config

            invalidate_site_config()
        except Exception:
            pass

    @classmethod
    def load(cls):
        """Return the singleton row, creating the default record on first use.

        Returns:
            SiteConfig: the one-and-only configuration row.
        """
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self):
        """Return a human-readable label for admin/trace output."""
        return self.site_name
