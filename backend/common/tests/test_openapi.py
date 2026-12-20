"""La documentazione pubblica delle API (OpenAPI, /api/docs).

I docstring degli endpoint e degli schemi sono la descrizione che leggono le
integrazioni (Yourang, CRM): un endpoint senza docstring compare in /api/docs
senza dire cosa fa, che permesso chiede e quali errori dà.
"""

from django.test import SimpleTestCase

from config.api import api


def _operation(schema, path, method):
    return schema["paths"][path][method]


def _component(schema, ref):
    return schema["components"]["schemas"][ref["$ref"].rsplit("/", 1)[-1]]


def _fields(schema, path, method, *, body=False, item=False):
    """I campi documentati del corpo (`body`) o della risposta 200 dell'operazione;
    `item`: quelli di un elemento della lista."""
    operation = _operation(schema, path, method)
    if body:
        ref = operation["requestBody"]["content"]["application/json"]["schema"]
    else:
        ref = operation["responses"][200]["content"]["application/json"]["schema"]
    if item:
        ref = ref["items"]
    return set(_component(schema, ref)["properties"])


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
        ("/api/insights/services", "get"),
        ("/api/insights/payment-methods", "get"),
    ]

    # Le analisi con il filtro `location_id`. Anche le due nate dopo (servizi
    # svolti e incassi per metodo) dicevano solo «`location_id` per una sede»:
    # né il 403 su una sede non propria né i dati senza sede compresi.
    WITH_LOCATION = (
        "/api/insights/kpis", "/api/insights/revenue-series",
        "/api/insights/revenue-by-category", "/api/insights/occupancy-by-weekday",
        "/api/insights/services", "/api/insights/payment-methods",
    )

    def test_the_new_endpoints_say_what_they_do(self):
        schema = api.get_openapi_schema()
        for path, method in self.DOCUMENTED:
            with self.subTest(path=path, method=method):
                self.assertTrue(_operation(schema, path, method).get("description", "").strip())

    # I movimenti di magazzino per sede: senza docstring /api/docs non diceva che
    # con `location_id` ci sono anche i movimenti senza sede, né il 403.
    MOVEMENTS = ("/api/inventory/movements", "/api/inventory/products/{product_id}/movements")

    def test_the_insights_say_what_location_id_does(self):
        schema = api.get_openapi_schema()
        for path in self.WITH_LOCATION + self.MOVEMENTS:
            with self.subTest(path=path):
                description = _operation(schema, path, "get")["description"]
                self.assertIn("location_id", description)
                self.assertIn("403", description)
                self.assertIn("senza sede", description)


class ShopSchemaNamesTests(SimpleTestCase):
    """OpenAPI tiene uno schema per nome di classe: `OrderOut`, `OrderLineOut`,
    `CheckoutIn` e `CheckoutOut` del negozio online avevano gli stessi nomi di
    quelli degli ordini ai fornitori (magazzino) e del conto della cassa, e in
    /api/docs ne restava uno solo. `POST /api/sales/checkout/{id}` risultava
    rispondere `{order, checkout_url}` (il negozio), e le righe degli ordini ai
    fornitori avevano i campi delle righe del negozio. Il JSON delle risposte
    non cambia: cambia solo il nome dello schema nella documentazione."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.schema = api.get_openapi_schema()

    def test_the_cash_checkout_is_documented_with_its_own_fields(self):
        path = "/api/sales/checkout/{appointment_id}"
        self.assertEqual(_fields(self.schema, path, "post"), {"sale", "breakdown"})
        self.assertIn("blocks", _fields(self.schema, path, "post", body=True))

    def test_the_supplier_orders_are_documented_with_their_own_fields(self):
        fields = _fields(self.schema, "/api/inventory/orders/{order_id}", "get")
        self.assertIn("supplier_id", fields)
        lines = _component(
            self.schema,
            _component(self.schema, _operation(self.schema, "/api/inventory/orders/{order_id}", "get")[
                "responses"][200]["content"]["application/json"]["schema"])["properties"]["lines"]["items"],
        )
        self.assertIn("qty_ordered", lines["properties"])

    def test_the_shop_has_its_own_schemas(self):
        self.assertEqual(_fields(self.schema, "/api/shop/client/checkout", "post"), {"order", "checkout_url"})
        self.assertIn("fulfilment", _fields(self.schema, "/api/shop/client/checkout", "post", body=True))
        self.assertIn("client_name", _fields(self.schema, "/api/shop/orders/{order_id}", "get"))


class SchemaNamesOnMainTests(SimpleTestCase):
    """Le stesse collisioni c'erano già prima del negozio: `SettingsIn` delle
    impostazioni del salone e `StatusOut` del collegamento Yourang avevano i nomi
    degli schemi di Treatwell. In /api/docs `PUT /api/core/settings` risultava
    accettare il solo `writes_enabled`, e lo stato di Yourang aveva i campi del
    plugin di Treatwell."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.schema = api.get_openapi_schema()

    def test_the_salon_settings_are_documented_with_their_own_fields(self):
        fields = _fields(self.schema, "/api/core/settings", "put", body=True)
        self.assertIn("opening_hours_week", fields)
        self.assertNotIn("writes_enabled", fields)
        self.assertEqual(_fields(self.schema, "/api/treatwell/settings", "put", body=True), {"writes_enabled"})

    def test_the_yourang_status_is_documented_with_its_own_fields(self):
        fields = _fields(self.schema, "/api/integrations/yourang/status", "get")
        self.assertIn("connected", fields)
        self.assertNotIn("paired", fields)
        self.assertIn("paired", _fields(self.schema, "/api/treatwell/status", "get"))


def _schema_classes():
    """Tutte le classi pydantic (gli `Schema` di ninja compresi) dei moduli del
    progetto, una volta caricate le rotte dell'API."""
    from pydantic import BaseModel

    found, todo = set(), [BaseModel]
    while todo:
        for sub in todo.pop().__subclasses__():
            if sub not in found:
                found.add(sub)
                todo.append(sub)
    return [
        cls for cls in found
        if cls.__module__.split(".", 1)[0] in ("apps", "common", "config")
        and ".tests" not in cls.__module__
    ]


class UniqueSchemaNamesTests(SimpleTestCase):
    """OpenAPI tiene uno schema per nome di classe, e l'ultimo letto copre gli
    altri senza dire niente: i doppioni di `OrderOut`, `CheckoutIn`, `SettingsIn`
    e `StatusOut` documentavano un endpoint con i campi di un altro (vedi i test
    qui sopra). Si trovavano solo leggendo /api/docs; ora un nome già usato in un
    altro modulo fa fallire la suite."""

    def test_no_two_schemas_share_a_name(self):
        self.assertTrue(api.get_openapi_schema()["components"]["schemas"])
        modules = {}
        for cls in _schema_classes():
            modules.setdefault(cls.__name__, set()).add(f"{cls.__module__}.{cls.__qualname__}")
        doubles = {name: sorted(where) for name, where in modules.items() if len(where) > 1}
        self.assertEqual(
            doubles, {},
            "Due Schema con lo stesso nome: in /api/docs ne resta uno solo. Rinomina la classe "
            "(il JSON non cambia, cambia solo il nome nella documentazione).",
        )
