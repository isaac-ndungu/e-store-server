"""Tests for the orders app.

Covers staff order intake (confirmed creation, server-side pricing,
order-time snapshots, the staff-quoted delivery fee, status-history audit),
staff-driven status transitions, fulfilment completion to delivered, and
payment-method validation. Endpoint coverage for intake idempotency and
access control lives in ``tests_intake.py``.
"""

from decimal import Decimal

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from apps.accounts.models import User
from apps.catalog.models import Brand, Category, Product
from apps.orders.models import Order
from apps.orders.services import apply_staff_status, create_staff_order

_SEQ = [0]


def _make_staff(email="staff@example.com", is_staff=True):
    """Create a staff user for intake tests."""
    return User.objects.create_user(
        email=email,
        username=email.split("@")[0],
        password="StrongPass123!",
        phone_number="+254700000001",
        is_staff=is_staff,
    )


def _login(client, email="staff@example.com"):
    """Attach a JWT for the staff user to the test client."""
    url = reverse("api:accounts:login")
    response = client.post(
        url, {"email": email, "password": "StrongPass123!"}, format="json"
    )
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {response.data['access']}")


def _make_product(price="5000.00", stock_status="in_stock", **kwargs):
    """Create an active product."""
    _SEQ[0] += 1
    n = _SEQ[0]
    category = Category.objects.get_or_create(name="Appliances", slug="appliances")[0]
    brand = Brand.objects.get_or_create(name="Samsung", slug="samsung")[0]
    return Product.objects.create(
        name=f"Kettle {n}",
        slug=f"kettle-{n}",
        sku=f"KTL-{n}",
        description="A test product.",
        category=category,
        brand=brand,
        price=Decimal(price),
        package_weight=Decimal("2.00"),
        stock_status=stock_status,
        is_active=True,
        **kwargs,
    )


def _place_intake_order(product, staff=None, quantity=1, **kwargs):
    """Create a confirmed intake order for a product."""
    staff = staff or _make_staff(email=f"s{_SEQ[0]}@example.com")
    params = {
        "staff_user": staff,
        "phone": "+254712345678",
        "lines": [{"product_id": product.pk, "quantity": quantity}],
        "order_source": "whatsapp",
        "payment_method": "cod",
    }
    params.update(kwargs)
    return create_staff_order(**params)


class IntakeOrderTests(APITestCase):
    """Exercises staff order creation through the service layer."""

    def setUp(self):
        cache.clear()
        self.staff = _make_staff()
        self.product = _make_product()

    def test_intake_creates_confirmed_order_with_history(self):
        """A staff intake lands confirmed with a single audit row."""
        order = _place_intake_order(self.product, staff=self.staff)
        self.assertEqual(order.status, "confirmed")
        self.assertEqual(order.staff_created_by, self.staff)
        self.assertEqual(order.status_history.count(), 1)
        history = order.status_history.first()
        self.assertEqual(history.from_status, "")
        self.assertEqual(history.to_status, "confirmed")

    def test_intake_snapshots_product_data(self):
        """Order items snapshot catalogue data at creation time."""
        product = _make_product(price="3000.00")
        order = _place_intake_order(product, staff=self.staff, quantity=2)
        item = order.items.get()
        self.assertEqual(item.product_name, product.name)
        self.assertEqual(item.product_sku, product.sku)
        self.assertEqual(item.unit_price, Decimal("3000.00"))
        self.assertEqual(item.quantity, 2)
        self.assertEqual(item.total_price, Decimal("6000.00"))

    def test_intake_applies_active_promotion(self):
        """The charged unit price reflects the current effective price."""
        product = _make_product(price="5000.00")
        from datetime import timedelta

        from django.utils import timezone

        from apps.promotions.services import create_discount

        create_discount(
            name="Spring Sale",
            scope="product",
            discount_type="percent",
            value="10.00",
            starts_at=timezone.now() - timedelta(days=1),
            products=[product.pk],
        )
        order = _place_intake_order(product, staff=self.staff, quantity=2)
        item = order.items.get()
        self.assertEqual(item.unit_price, Decimal("4500.00"))

    def test_intake_ignores_compare_at_price_and_charges_effective(self):
        """Order totals charge the effective price even when compare_at_price is set."""
        product = _make_product(price="4000.00")
        product.compare_at_price = Decimal("5000.00")
        product.save()
        order = _place_intake_order(product, staff=self.staff, quantity=2)
        item = order.items.get()
        self.assertEqual(item.unit_price, Decimal("4000.00"))
        self.assertEqual(item.total_price, Decimal("8000.00"))
        self.assertEqual(order.subtotal, Decimal("8000.00"))

    def test_intake_needs_no_stock_rows(self):
        """Creation succeeds with no stock tracking behind the product."""
        order = _place_intake_order(self.product, staff=self.staff, quantity=3)
        self.assertEqual(order.status, "confirmed")
        self.assertEqual(order.items.get().quantity, 3)

    def test_intake_rejects_out_of_stock_product(self):
        """A product flagged out of stock fails and creates nothing."""
        product = _make_product(stock_status="out_of_stock")
        with self.assertRaises(ValidationError):
            _place_intake_order(product, staff=self.staff, quantity=1)
        self.assertEqual(Order.objects.count(), 0)

    def test_intake_records_quoted_delivery_fee(self):
        """The staff-quoted fee is stored with VAT on top."""
        order = _place_intake_order(
            self.product, staff=self.staff, delivery_fee=Decimal("450.00")
        )
        self.assertEqual(order.delivery_fee, Decimal("450.00"))
        self.assertEqual(order.shipping_tax_amount, Decimal("72.00"))

    def test_intake_rejects_negative_delivery_fee(self):
        """A negative fee fails and creates nothing."""
        with self.assertRaises(ValidationError):
            _place_intake_order(
                self.product, staff=self.staff, delivery_fee=Decimal("-5.00")
            )
        self.assertEqual(Order.objects.count(), 0)

    def test_intake_rejects_disabled_payment_method(self):
        """A method outside the enabled list is rejected."""
        with self.assertRaises(ValidationError):
            _place_intake_order(self.product, staff=self.staff, payment_method="card")

    def test_intake_accepts_bank_transfer(self):
        """Bank transfers are a first-class assisted payment method."""
        order = _place_intake_order(
            self.product,
            staff=self.staff,
            payment_method="bank_transfer",
            payment_reference="TRX2026ABC",
        )
        self.assertEqual(order.payment_method, "bank_transfer")
        self.assertEqual(order.payment_reference, "TRX2026ABC")

    def test_intake_rejects_unknown_source(self):
        """An order source outside the choices is rejected."""
        with self.assertRaises(ValidationError):
            _place_intake_order(self.product, staff=self.staff, order_source="website")


class StaffOrderStatusTests(APITestCase):
    """Exercises staff-driven status transitions over HTTP."""

    def setUp(self):
        cache.clear()
        self.staff = _make_staff()
        self.product = _make_product()
        self.order = _place_intake_order(self.product, staff=self.staff)
        self.url = reverse(
            "api:orders:order-status-update", kwargs={"order_id": self.order.pk}
        )

    def test_anonymous_status_update_rejected(self):
        """Anonymous callers cannot move an order."""
        response = self.client.post(self.url, {"to_status": "processing"})
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_customer_status_update_rejected(self):
        """A non-staff token cannot reach the staff endpoint."""
        User.objects.create_user(
            email="buyer@example.com",
            username="buyer",
            password="StrongPass123!",
            phone_number="+254712345678",
            is_staff=False,
        )
        url = reverse("api:accounts:login")
        login = self.client.post(
            url,
            {"email": "buyer@example.com", "password": "StrongPass123!"},
            format="json",
        )
        self.assertEqual(login.status_code, status.HTTP_403_FORBIDDEN)

    def test_staff_advances_status_with_history(self):
        """A legal transition moves the order and appends history."""
        _login(self.client)
        response = self.client.post(
            self.url, {"to_status": "processing", "note": "Packed"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "processing")
        self.assertEqual(self.order.status_history.count(), 2)

    def test_staff_completes_order_through_to_delivered(self):
        """The fulfilment pipeline runs confirmed to delivered."""
        _login(self.client)
        for target in ("processing", "shipped", "delivered"):
            response = self.client.post(self.url, {"to_status": target})
            self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "delivered")
        self.assertEqual(self.order.status_history.count(), 4)

    def test_illegal_transition_rejected(self):
        """Skipping the fulfilment graph fails cleanly."""
        _login(self.client)
        response = self.client.post(self.url, {"to_status": "delivered"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_cancel_via_status_endpoint_rejected(self):
        """Cancellation must go through the cancel flow, not here."""
        _login(self.client)
        response = self.client.post(self.url, {"to_status": "cancelled"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "confirmed")

    def test_missing_order_is_404(self):
        """An unknown order id is a 404."""
        _login(self.client)
        url = reverse("api:orders:order-status-update", kwargs={"order_id": 999999})
        response = self.client.post(url, {"to_status": "processing"})
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


class PaymentMethodChoicesTests(APITestCase):
    """Locks the assisted payment-method set."""

    def test_retired_methods_are_gone(self):
        """Card and invoice are removed; bank transfer is offered."""
        keys = dict(Order.PAYMENT_METHOD_CHOICES)
        self.assertNotIn("card", keys)
        self.assertNotIn("invoice", keys)
        self.assertIn("bank_transfer", keys)
        self.assertIn("mpesa", keys)
        self.assertIn("cod", keys)

    def test_apply_staff_status_rejects_bad_transition(self):
        """The service guards the transition graph directly."""
        cache.clear()
        staff = _make_staff(email="svc@example.com")
        product = _make_product()
        order = _place_intake_order(product, staff=staff)
        with self.assertRaises(ValidationError):
            apply_staff_status(order, "delivered", changed_by=staff)

    def test_apply_staff_status_rejects_terminal_states(self):
        """Cancel/refund/return must go through the cancel/return flow."""
        cache.clear()
        staff = _make_staff(email="money@example.com")
        product = _make_product()
        order = _place_intake_order(product, staff=staff)
        for target in ("cancelled", "refunded", "returned"):
            with self.assertRaises(ValidationError):
                apply_staff_status(order, target, changed_by=staff)
        order.refresh_from_db()
        self.assertEqual(order.status, "confirmed")


class StaffOrderReadTests(APITestCase):
    """Exercises the staff order list and detail endpoints."""

    def setUp(self):
        cache.clear()
        self.staff = _make_staff()
        self.product = _make_product()
        self.order = _place_intake_order(self.product, staff=self.staff)
        self.list_url = reverse("api:orders:order-staff-list")
        self.detail_url = reverse(
            "api:orders:order-staff-detail", kwargs={"order_id": self.order.pk}
        )

    def test_staff_list_returns_order_with_item_count(self):
        """Support staff see the queue with per-row counts, no token."""
        _login(self.client)
        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        ids = [row["id"] for row in response.data["results"]]
        self.assertIn(self.order.pk, ids)
        row = next(r for r in response.data["results"] if r["id"] == self.order.pk)
        self.assertEqual(row["item_count"], 1)
        self.assertNotIn("lookup_token", row)

    def test_staff_detail_returns_items_and_history_without_token(self):
        """Detail carries lines and the audit trail, never the lookup token."""
        _login(self.client)
        response = self.client.get(self.detail_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["id"], self.order.pk)
        self.assertNotIn("lookup_token", response.data)
        self.assertEqual(len(response.data["items"]), 1)
        self.assertEqual(len(response.data["status_history"]), 1)

    def test_customer_list_and_detail_rejected(self):
        """Customers cannot obtain a token for the staff queue."""
        User.objects.create_user(
            email="cust@example.com",
            username="cust",
            password="StrongPass123!",
            phone_number="+254700000002",
            is_staff=False,
        )
        url = reverse("api:accounts:login")
        login = self.client.post(
            url,
            {"email": "cust@example.com", "password": "StrongPass123!"},
            format="json",
        )
        self.assertEqual(login.status_code, status.HTTP_403_FORBIDDEN)

    def test_anonymous_list_and_detail_rejected(self):
        """Unauthenticated reads are rejected."""
        self.assertEqual(
            self.client.get(self.list_url).status_code, status.HTTP_401_UNAUTHORIZED
        )
        self.assertEqual(
            self.client.get(self.detail_url).status_code, status.HTTP_401_UNAUTHORIZED
        )

    def test_missing_order_detail_is_404(self):
        """An unknown order id is a 404."""
        _login(self.client)
        url = reverse("api:orders:order-staff-detail", kwargs={"order_id": 999999})
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_list_filters_by_status(self):
        """The status filter keeps matching orders only."""
        _login(self.client)
        response = self.client.get(self.list_url, {"status": "confirmed"})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn(self.order.pk, [r["id"] for r in response.data["results"]])
        response = self.client.get(self.list_url, {"status": "delivered"})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertNotIn(self.order.pk, [r["id"] for r in response.data["results"]])

    def test_list_rejects_unknown_status(self):
        """An unknown status value is a 400, not a silent empty page."""
        _login(self.client)
        response = self.client.get(self.list_url, {"status": "teleported"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
