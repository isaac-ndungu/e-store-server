"""Selectors for the core app.

Views stay thin; the singleton access pattern lives here so any future caller
(readers of the VAT rate, KRA PIN, or feature toggles) uses the same entry
point.
"""

from apps.core import cache as core_cache
from apps.core.models import SiteConfig


def get_site_config():
    """Return the singleton SiteConfig, creating the default row on first use.

    Field values are cached briefly because the storefront reads this row on
    cold load and feature toggles are checked per request; the cache is
    dropped whenever the singleton is saved so staff edits apply promptly.

    Returns:
        SiteConfig: the one-and-only configuration record.
    """
    cached = core_cache.get_cached_site_config()
    if cached is not None:
        obj = SiteConfig(pk=1)
        for field, value in cached.items():
            setattr(obj, field, value)
        obj._state.adding = False
        return obj
    obj = SiteConfig.load()
    core_cache.cache_site_config(
        {
            "site_name": obj.site_name,
            "tagline": obj.tagline,
            "domain": obj.domain,
            "logo": obj.logo.name if obj.logo else "",
            "favicon": obj.favicon.name if obj.favicon else "",
            "theme": obj.theme,
            "settings": obj.settings,
            "contact_email": obj.contact_email,
            "support_phone": obj.support_phone,
            "whatsapp_number": obj.whatsapp_number,
            "order_intake_email": obj.order_intake_email,
            "inquiry_response_promise": obj.inquiry_response_promise,
            "facebook_url": obj.facebook_url,
            "instagram_url": obj.instagram_url,
            "tiktok_url": obj.tiktok_url,
            "meta_pixel_id": obj.meta_pixel_id,
            "social_links": obj.social_links,
            "kra_pin": obj.kra_pin,
            "business_registration_number": obj.business_registration_number,
            "physical_address": obj.physical_address,
            "return_policy_text": obj.return_policy_text,
            "return_policy_category": obj.return_policy_category,
            "return_policy_days": obj.return_policy_days,
            "return_policy_method": obj.return_policy_method,
            "return_policy_fees": obj.return_policy_fees,
            "return_policy_fee_payer": obj.return_policy_fee_payer,
            "return_policy_fee_amount": (
                str(obj.return_policy_fee_amount)
                if obj.return_policy_fee_amount is not None
                else None
            ),
            "return_policy_country": obj.return_policy_country,
            "return_policy_summary": obj.return_policy_summary,
            "shipping_nairobi_mode": obj.shipping_nairobi_mode,
            "shipping_nairobi_rate": (
                str(obj.shipping_nairobi_rate)
                if obj.shipping_nairobi_rate is not None
                else None
            ),
            "shipping_rest_of_kenya_mode": obj.shipping_rest_of_kenya_mode,
            "shipping_rest_of_kenya_rate": (
                str(obj.shipping_rest_of_kenya_rate)
                if obj.shipping_rest_of_kenya_rate is not None
                else None
            ),
            "shipping_handling_days_min": obj.shipping_handling_days_min,
            "shipping_handling_days_max": obj.shipping_handling_days_max,
            "shipping_transit_days_min": obj.shipping_transit_days_min,
            "shipping_transit_days_max": obj.shipping_transit_days_max,
            "shipping_destination_country": obj.shipping_destination_country,
            "shipping_policy_summary": obj.shipping_policy_summary,
            "cooling_off_period_days": obj.cooling_off_period_days,
            "standard_vat_rate": obj.standard_vat_rate,
        }
    )
    return obj
