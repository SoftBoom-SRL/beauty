"""Schemi condivisi fra le app."""

from typing import Annotated

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from ninja import Schema
from pydantic import AfterValidator, Field


def _empty_or_valid(value: str) -> str:
    value = value.strip()
    if value:
        try:
            validate_email(value)
        except ValidationError:
            raise ValueError("indirizzo non valido") from None
    return value


# L'email facoltativa che la cliente scrive da sé (app, form pubblico): vuota o
# scritta bene. Si salvava anche «anna@gmail», e i messaggi non arrivavano mai.
OptionalEmail = Annotated[str, Field(max_length=254), AfterValidator(_empty_or_valid)]


# Risposta delle azioni che non restituiscono dati: `{"ok": true}`.
#
# Era scritta identica in undici `schemas.py` (accounts, agenda, automations,
# catalog, clients, core, integrations, inventory, marketing, sales, staff).
# Il nome resta `OkOut`, quello del componente nello schema OpenAPI, e la classe
# non ha docstring apposta: pydantic la pubblicherebbe come `description` dello
# schema, e le risposte che la usano cambierebbero forma nel contratto HTTP.
class OkOut(Schema):
    ok: bool = True


class SentOnceIn(Schema):
    """Il corpo di una richiesta da registrare una volta sola, anche se arriva due volte (`apps.core.once`)."""

    request_key: str = Field(
        "",
        max_length=64,
        description=(
            "Chiave scelta da chi manda la richiesta, facoltativa (un UUID). Ripetendo la stessa richiesta "
            "con la stessa chiave, per esempio dopo un errore di rete, si riceve quello che la prima ha "
            "registrato; con un corpo diverso la risposta è 409."
        ),
    )
