"""La documentazione pubblica delle API (OpenAPI, /api/docs).

I docstring degli endpoint e degli schemi sono la descrizione che leggono le
integrazioni (Yourang, CRM): un endpoint senza docstring compare in /api/docs
senza dire cosa fa, che permesso chiede e quali errori dà.
"""

from django.test import SimpleTestCase

from config.api import api


def _operation(schema, path, method):
    return schema["paths"][path][method]


class EndpointDescriptionTests(SimpleTestCase):
    """Gli endpoint nuovi di negozio, consensi, HR e analisi erano senza
    docstring: in /api/docs non si leggeva cosa facessero, né la regola del
    parametro `location_id` delle analisi (403 su una sede non propria, dati
    senza sede compresi)."""

    DOCUMENTED = [
        ("/api/shop/listings/{listing_id}/image", "delete"),
        ("/api/shop/orders/{order_id}", "get"),
        ("/api/shop/client/orders/{order_id}", "get"),
        ("/api/consents/documents", "post"),
        ("/api/staff/{operator_id}/contracts", "post"),
        ("/api/staff/{operator_id}/contracts/{contract_id}", "delete"),
        ("/api/staff/{operator_id}/contracts/{contract_id}/document", "delete"),
        ("/api/insights/kpis", "get"),
        ("/api/insights/revenue-series", "get"),
        ("/api/insights/revenue-by-category", "get"),
        ("/api/insights/occupancy-by-weekday", "get"),
    ]

    def test_the_new_endpoints_say_what_they_do(self):
        schema = api.get_openapi_schema()
        for path, method in self.DOCUMENTED:
            with self.subTest(path=path, method=method):
                self.assertTrue(_operation(schema, path, method).get("description", "").strip())

    def test_the_insights_say_what_location_id_does(self):
        schema = api.get_openapi_schema()
        for path in (
            "/api/insights/kpis", "/api/insights/revenue-series",
            "/api/insights/revenue-by-category", "/api/insights/occupancy-by-weekday",
        ):
            with self.subTest(path=path):
                description = _operation(schema, path, "get")["description"]
                self.assertIn("location_id", description)
                self.assertIn("403", description)
