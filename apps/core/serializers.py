"""Serializers for the core app.

Reads are public (the storefront needs site config and legal copy before a
user is authenticated), so the read serializers declare an explicit readable
field list and mark every field read-only. Writes go through a separate
update serializer with its own explicit writable list: storefront contact
and policy facts are staff-editable over the API, while VAT, legal copy, and
the JSON blobs stay Django-admin-only.
"""

import re

from rest_framework import serializers

from apps.core.models import SiteConfig

WHATSAPP_DIGITS = re.compile(r"^\+?[0-9]{7,15}$")
PIXEL_DATASET_ID = re.compile(r"^[0-9]{10,20}$")


class SiteConfigSerializer(serializers.ModelSerializer):
    """Full public site configuration (branding, theme, VAT rate, toggles)."""

    class Meta:
        model = SiteConfig
        fields = [
            "site_name",
            "tagline",
            "domain",
            "logo",
            "favicon",
            "theme",
            "settings",
            "contact_email",
            "support_phone",
            "whatsapp_number",
            "order_intake_email",
            "inquiry_response_promise",
            "facebook_url",
            "instagram_url",
            "tiktok_url",
            "meta_pixel_id",
            "social_links",
            "kra_pin",
            "business_registration_number",
            "physical_address",
            "return_policy_text",
            "return_policy_category",
            "return_policy_days",
            "return_policy_method",
            "return_policy_fees",
            "return_policy_fee_payer",
            "return_policy_fee_amount",
            "return_policy_country",
            "return_policy_summary",
            "shipping_nairobi_mode",
            "shipping_nairobi_rate",
            "shipping_rest_of_kenya_mode",
            "shipping_rest_of_kenya_rate",
            "shipping_handling_days_min",
            "shipping_handling_days_max",
            "shipping_transit_days_min",
            "shipping_transit_days_max",
            "shipping_destination_country",
            "shipping_policy_summary",
            "cooling_off_period_days",
            "standard_vat_rate",
        ]
        read_only_fields = fields


class SiteConfigUpdateSerializer(serializers.ModelSerializer):
    """Staff-editable site-config fields for the console settings form.

    Only storefront contact facts are writable here: the WhatsApp number and
    intake email drive the cart hand-offs, the social profile URLs drive the
    footer links, the Pixel ID drives ads measurement, and the remaining
    fields are the matching public contact copy. VAT, KRA/legal copy, theme,
    settings, and media stay Django-admin-only so a console session cannot
    touch money or compliance data.
    """

    class Meta:
        model = SiteConfig
        fields = [
            "site_name",
            "tagline",
            "contact_email",
            "support_phone",
            "whatsapp_number",
            "order_intake_email",
            "inquiry_response_promise",
            "facebook_url",
            "instagram_url",
            "tiktok_url",
            "meta_pixel_id",
            "return_policy_category",
            "return_policy_days",
            "return_policy_method",
            "return_policy_fees",
            "return_policy_fee_payer",
            "return_policy_fee_amount",
            "return_policy_country",
            "return_policy_summary",
            "shipping_nairobi_mode",
            "shipping_nairobi_rate",
            "shipping_rest_of_kenya_mode",
            "shipping_rest_of_kenya_rate",
            "shipping_handling_days_min",
            "shipping_handling_days_max",
            "shipping_transit_days_min",
            "shipping_transit_days_max",
            "shipping_destination_country",
            "shipping_policy_summary",
        ]

    def validate_whatsapp_number(self, value):
        """Accept a blank number or an international digit string.

        Args:
            value: the submitted WhatsApp number.

        Returns:
            str: the trimmed number.

        Raises:
            serializers.ValidationError: when the value is not blank and does
                not look like an international phone number.
        """
        number = (value or "").strip().replace(" ", "")
        if number == "":
            return ""
        if not WHATSAPP_DIGITS.match(number):
            raise serializers.ValidationError(
                "Enter a valid international number, e.g. 254712345678."
            )
        return number

    def validate_meta_pixel_id(self, value):
        """Accept a blank ID or a numeric Meta Pixel dataset ID.

        Staff paste from Events Manager, where Meta also shows a JavaScript
        snippet: only the bare numeric ID is valid here, so anything
        containing non-digit characters is rejected rather than stored.

        Args:
            value: the submitted Pixel ID.

        Returns:
            str: the trimmed ID, or "" when tracking stays dormant.

        Raises:
            serializers.ValidationError: when the value is not blank and not
                a 10-to-20 digit dataset ID.
        """
        pixel_id = (value or "").strip()
        if pixel_id == "":
            return ""
        if not PIXEL_DATASET_ID.match(pixel_id):
            raise serializers.ValidationError(
                "Enter the numeric Pixel ID only, not the JavaScript snippet."
            )
        return pixel_id

    def validate_return_policy_country(self, value):
        """Accept a blank value or a two-letter ISO country code.

        Args:
            value: the submitted country code.

        Returns:
            str: the uppercased two-letter code, or "".

        Raises:
            serializers.ValidationError: when the code is not two ASCII letters.
        """
        return self._country_code(value)

    def validate_shipping_destination_country(self, value):
        """Accept a blank value or a two-letter ISO country code.

        Args:
            value: the submitted country code.

        Returns:
            str: the uppercased two-letter code, or "".

        Raises:
            serializers.ValidationError: when the code is not two ASCII letters.
        """
        return self._country_code(value)

    def validate(self, attrs):
        """Enforce the cross-field rules shared by the return and shipping blocks.

        Args:
            attrs (dict): validated fields supplied in this request.

        Returns:
            dict: the validated fields.

        Raises:
            serializers.ValidationError: when a finite window has no days, a
                flat rate has no amount, a paid return fee has no amount, or a
                day range is inverted.
        """
        current = self.instance
        errors = {}

        def effective(field):
            if field in attrs:
                return attrs[field]
            return getattr(current, field, None) if current is not None else None

        if effective("return_policy_category") == "finite_window":
            days = effective("return_policy_days")
            if days is None or days < 1:
                errors["return_policy_days"] = (
                    "Enter the number of days for a finite return window."
                )

        if effective("return_policy_fees") == "return_shipping_fees":
            amount = effective("return_policy_fee_amount")
            if amount is None or amount <= 0:
                errors["return_policy_fee_amount"] = (
                    "Enter the return shipping fee in KES."
                )

        for region in ("nairobi", "rest_of_kenya"):
            mode = effective(f"shipping_{region}_mode")
            rate = effective(f"shipping_{region}_rate")
            if mode == "flat" and rate is None:
                errors[f"shipping_{region}_rate"] = (
                    "Enter the flat delivery rate in KES."
                )

        for label, minimum, maximum in (
            (
                "handling",
                effective("shipping_handling_days_min"),
                effective("shipping_handling_days_max"),
            ),
            (
                "transit",
                effective("shipping_transit_days_min"),
                effective("shipping_transit_days_max"),
            ),
        ):
            if minimum is not None and maximum is not None and minimum > maximum:
                errors[f"shipping_{label}_days_max"] = (
                    "The maximum cannot be less than the minimum."
                )

        if errors:
            raise serializers.ValidationError(errors)
        return attrs

    @staticmethod
    def _country_code(value):
        """Return an uppercase ISO alpha-2 code, or blank.

        Args:
            value: the submitted country code.

        Returns:
            str: the normalized code.

        Raises:
            serializers.ValidationError: when the value is not two letters.
        """
        code = (value or "").strip().upper()
        if code == "":
            return ""
        if not re.fullmatch(r"[A-Z]{2}", code):
            raise serializers.ValidationError(
                "Use a two-letter country code such as KE."
            )
        return code


class LegalInformationSerializer(serializers.ModelSerializer):
    """Legal and trust copy the storefront must render (consumer-law fields)."""

    class Meta:
        model = SiteConfig
        fields = [
            "site_name",
            "domain",
            "contact_email",
            "support_phone",
            "whatsapp_number",
            "order_intake_email",
            "kra_pin",
            "business_registration_number",
            "physical_address",
            "return_policy_text",
            "return_policy_category",
            "return_policy_days",
            "return_policy_method",
            "return_policy_fees",
            "return_policy_fee_payer",
            "return_policy_fee_amount",
            "return_policy_country",
            "return_policy_summary",
            "shipping_nairobi_mode",
            "shipping_nairobi_rate",
            "shipping_rest_of_kenya_mode",
            "shipping_rest_of_kenya_rate",
            "shipping_handling_days_min",
            "shipping_handling_days_max",
            "shipping_transit_days_min",
            "shipping_transit_days_max",
            "shipping_destination_country",
            "shipping_policy_summary",
            "cooling_off_period_days",
        ]
        read_only_fields = fields
