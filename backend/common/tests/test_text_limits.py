"""Un testo che arriva dal client non può essere più lungo della colonna che lo riceve.

SQLite, su cui gira la suite, la lunghezza non la guarda: il titolo di una
comunicazione oltre i 200 caratteri passava i test, e in produzione PostgreSQL lo
rifiutava con un «errore del server» che non dice che cosa accorciare (03-18 della
revisione del 22/12/2026).
"""

import importlib
import inspect

from django.apps import apps
from django.db.models import CharField, TextField
from django.test import SimpleTestCase
from ninja import Schema

# Senza limite nello schema: ci pensa il codice, o in quella colonna non ci finiscono.
ELSEWHERE = {
    "accounts": {
        "InvitationAcceptIn.password": "si salva l'impronta",
        "OTPVerifyIn.code": "si confronta e basta",
        "StaffLoginIn.email": "si cerca e basta",
        "StaffLoginIn.password": "si confronta e basta",
    },
    "automations": {"AutomationIn.name": "si accorcia"},
    "clients": {
        # Una riga che il database rifiuta non ferma le altre, e il riepilogo la dice.
        f"ImportRowIn.{name}": "un savepoint per riga"
        for name in ("first_name", "last_name", "email", "phone", "origin")
    },
    "core": {
        "SalonSettingsIn.brand_color": "una sua espressione",
        "SalonSettingsIn.privacy_policy_url": "validate_url",
    },
    "integrations": {"ExchangeIn.state": "si cerca e basta"},
    "inventory": {
        "CsvRowIn.name": "si controlla se il prodotto è nuovo",
        "CsvRowIn.sku": "si controlla se il prodotto è nuovo",
    },
    "marketing": {
        "ClientGiftCardIn.recipient_name": "si accorcia",
        "GiftCardIn.recipient_name": "si accorcia",
    },
}


def _columns(app) -> dict[str, int]:
    """Nome → lunghezza massima. Senza le scelte e i colori, che hanno i loro controlli, e
    senza i nomi che in un altro modello dell'app sono testo libero (`note`)."""
    fields = [f for model in app.get_models() for f in model._meta.get_fields()]
    free = {f.name for f in fields if isinstance(f, TextField)}
    found: dict[str, int] = {}
    for field in fields:
        if isinstance(field, CharField) and field.max_length and not field.choices and field.name not in {*free, "color"}:
            found[field.name] = max(found.get(field.name, 0), field.max_length)
    return found


def _texts(schema) -> dict[str, int | None]:
    """Testo → limite dello schema. Non le date, e nemmeno le scelte chiuse."""
    found = {}
    for name, prop in schema.model_json_schema().get("properties", {}).items():
        for kind in [prop, *prop.get("anyOf", [])]:
            if kind.get("type") == "string" and "format" not in kind and "enum" not in kind:
                found[name] = kind.get("maxLength")
    return found


class TextLimitsTests(SimpleTestCase):
    def test_no_text_is_longer_than_its_column(self):
        for app in apps.get_app_configs():
            if not app.name.startswith("apps."):
                continue
            try:
                schemas = importlib.import_module(f"{app.name}.schemas")
            except ModuleNotFoundError:
                continue
            columns, elsewhere = _columns(app), ELSEWHERE.get(app.label, {})
            for name, schema in inspect.getmembers(schemas, inspect.isclass):
                if schema.__module__ != schemas.__name__ or not issubclass(schema, Schema) or not name.endswith("In"):
                    continue
                for text, limit in _texts(schema).items():
                    if text not in columns or f"{name}.{text}" in elsewhere:
                        continue
                    with self.subTest(f"{app.label}.{name}.{text}"):
                        self.assertIsNotNone(limit, f"manca Field(max_length={columns[text]}), o una riga in ELSEWHERE")
                        self.assertLessEqual(limit, columns[text])

    def test_the_exceptions_still_exist(self):
        for app, fields in ELSEWHERE.items():
            schemas = importlib.import_module(f"apps.{app}.schemas")
            for path in fields:
                name, text = path.split(".")
                with self.subTest(f"{app}.{path}"):
                    self.assertIn(text, getattr(schemas, name).model_fields)
