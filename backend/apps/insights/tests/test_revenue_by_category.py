"""«Per categoria» (GET /api/insights/revenue-by-category): la somma delle voci è il venduto.

08-06 della revisione del 22/12/2026: con 571 € venduti, 250 dei quali in gift
card, il riquadro mostrava 321 € e nessuna voce spiegava la differenza.
"""

from decimal import Decimal

from apps.accounts.models import Membership, User
from apps.catalog.models import Service, ServiceCategory
from apps.core.models import Location
from apps.sales.models import Sale, SaleLine
from common.testing import bearer

from ..services import kpis, revenue_by_category
from .base import _aware, _Base

JUNE = _aware(2026, 6, 15).date()


class RevenueByCategoryTests(_Base):
    def setUp(self):
        super().setUp()
        self.hands = ServiceCategory.objects.create(salon=self.salon, name_it="Mani", name_en="Hands", order=1)
        self.hair = ServiceCategory.objects.create(salon=self.salon, name_it="Capelli", order=2)
        self.manicure = Service.objects.create(
            salon=self.salon, category=self.hands, name_it="Manicure", duration_min=30, price=Decimal("25")
        )

    def _sold(self, total, *lines, location=None, **kwargs):
        """Una vendita di giugno: `lines` sono (tipo, importo) o (tipo, importo, servizio)."""
        sale = Sale.objects.create(salon=self.salon, kind="pos", total=Decimal(total), location=location, **kwargs)
        Sale.objects.filter(pk=sale.pk).update(created_at=_aware(2026, 6, 10, 12))
        for line_type, amount, *service in lines:
            SaleLine.objects.create(
                sale=sale, line_type=line_type, service=service[0] if service else None, qty=1,
                unit_price=Decimal(amount), amount=Decimal(amount),
            )
        return sale

    def _rows(self, **kwargs):
        rows = revenue_by_category(self.salon, "month", JUNE, **kwargs)
        self.assertEqual(sum(r["revenue"] for r in rows), kpis(self.salon, "month", JUNE, **kwargs)["revenue"])
        return [(r["kind"], r["category"], r["revenue"]) for r in rows]

    def test_everything_sold_has_its_row_and_the_sum_is_what_was_sold(self):
        self._sold("321", ("service", "300", self.manicure), ("product", "21"))
        self._sold("250", ("gift_card", "250"))
        self._sold("150", ("package", "120"), ("membership", "30"))
        # un servizio eliminato dal listino (la riga resta, il servizio no)
        self._sold("40", ("service", "40"))
        # la caparra non è venduto: lo sarà il conto della visita, per intero
        visit = self._appt(self._client(), _aware(2026, 6, 20), status="confirmed")
        self._sold("30", ("service", "30"), deposit_appointment=visit)
        self.assertEqual(self._rows(), [
            ("service", "Mani", Decimal("300")),
            ("service", "Capelli", Decimal("0")),
            ("product", "Prodotti", Decimal("21")),
            ("gift_card", "Gift card", Decimal("250")),
            ("package", "Pacchetti", Decimal("120")),
            ("membership", "Exclusive Card", Decimal("30")),
            ("other", "Altro", Decimal("40")),
        ])

    def test_the_rows_beyond_services_and_products_appear_only_when_something_was_sold(self):
        self._sold("25", ("service", "25", self.manicure))
        self.assertEqual(self._rows(), [
            ("service", "Mani", Decimal("25")),
            ("service", "Capelli", Decimal("0")),
            ("product", "Prodotti", Decimal("0")),
        ])

    def test_a_location_has_its_own_sales_and_those_without_a_location(self):
        centre = Location.objects.create(salon=self.salon, name="Centro", is_default=True)
        north = Location.objects.create(salon=self.salon, name="Nord")
        self._sold("250", ("gift_card", "250"), location=centre)
        self._sold("60", ("package", "60"), location=north)
        self._sold("12", ("product", "12"))
        rows = self._rows(location_ids={north.id})
        self.assertEqual([r for r in rows if r[2]], [
            ("product", "Prodotti", Decimal("12")), ("package", "Pacchetti", Decimal("60")),
        ])

    def test_the_api_says_what_each_row_is(self):
        self._sold("275", ("service", "25", self.manicure), ("gift_card", "250"))
        owner = User.objects.create_user(email="sole@parlour.it", password="x")
        Membership.objects.create(user=owner, salon=self.salon, is_owner=True)
        res = self.client.get(
            "/api/insights/revenue-by-category", {"period": "month", "date": "2026-06-15"}, **bearer(owner, self.salon)
        )
        self.assertEqual(res.status_code, 200, res.content)
        # gli importi sono testo: «25» su SQLite, «25.00» su PostgreSQL
        self.assertEqual([{**row, "revenue": Decimal(row["revenue"])} for row in res.json()], [
            {"kind": "service", "category": "Mani", "category_en": "Hands", "revenue": Decimal("25")},
            {"kind": "service", "category": "Capelli", "category_en": "", "revenue": Decimal("0")},
            {"kind": "product", "category": "Prodotti", "category_en": "Products", "revenue": Decimal("0")},
            {"kind": "gift_card", "category": "Gift card", "category_en": "Gift cards", "revenue": Decimal("250")},
        ])
