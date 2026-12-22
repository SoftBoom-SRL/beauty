"""Note di vendita: l'elenco di un mese con i totali, e le scritture.

Il totale lo calcola il server (somma di `Decimal`, mai float) così la
dashboard mostra sempre lo stesso numero, qualunque pagina o filtro abbia
davanti.

Profili sede: `location_ids` (None = tutte) sono le sedi di chi chiama. La
nota segue la sede della sua operatrice: chi vede solo Nord legge, scrive e
cancella le note delle operatrici di Nord, di quelle senza sede e quelle
senza operatrice. Prima la cassiera di Nord leggeva (e cancellava) gli
importi delle operatrici di Sud.
"""

import datetime as dt
from decimal import Decimal

from django.db.models import Sum
from ninja.errors import HttpError

from apps.core.services import log_activity
from apps.staff.models import Operator
from common.money import CENT, MAX_MONEY
from common.permissions import location_q

from .models import SalesNote


def month_bounds(month: str):
    """«YYYY-MM» → (primo giorno, primo giorno del mese dopo)."""
    try:
        year, mon = (int(x) for x in month.split("-"))
        first = dt.date(year, mon, 1)
    except (ValueError, TypeError):
        raise HttpError(422, "Mese non valido: usa il formato AAAA-MM")
    nxt = dt.date(year + (mon == 12), mon % 12 + 1, 1)
    return first, nxt


def list_notes(salon, month: str, location_ids=None) -> dict:
    """Le note del mese (la più recente per prima), il totale e i totali per operatrice."""
    first, nxt = month_bounds(month)
    qs = SalesNote.objects.filter(salon=salon, sold_on__gte=first, sold_on__lt=nxt).filter(
        location_q(location_ids, "operator__location")
    )
    notes = list(qs)
    total = qs.aggregate(s=Sum("amount"))["s"] or Decimal("0.00")
    by_name: dict[str, dict] = {}
    for n in notes:
        row = by_name.setdefault(n.operator_name, {"name": n.operator_name, "total": Decimal("0.00"), "count": 0})
        row["total"] += n.amount
        row["count"] += 1
    return {
        "month": f"{first.year:04d}-{first.month:02d}",
        "total": total,
        "by_operator": sorted(by_name.values(), key=lambda r: (-r["total"], r["name"])),
        "items": notes,
    }


def create_note(salon, *, amount, sold_on, operator_id=None, label="", actor=None, location_ids=None) -> SalesNote:
    amount = Decimal(amount).quantize(CENT)
    if amount <= 0 or amount > MAX_MONEY:
        raise HttpError(422, "L'importo deve essere maggiore di zero")
    operator = None
    name = ""
    if operator_id is not None:
        operator = Operator.objects.filter(salon=salon, pk=operator_id).filter(location_q(location_ids)).first()
        if operator is None:
            raise HttpError(404, "Operatrice non trovata")
        name = f"{operator.first_name} {operator.last_name}".strip()
    note = SalesNote.objects.create(
        salon=salon, operator=operator, operator_name=name, label=label.strip(),
        amount=amount, sold_on=sold_on, created_by=actor,
    )
    log_activity(
        salon, "sales_note.created", f"Nota di vendita di {amount} € ({name or 'senza operatrice'})",
        actor=actor, location=operator.location_id if operator else None,
        payload={"note_id": note.id, "amount": str(amount)},
    )
    return note


def delete_note(salon, note_id: int, *, actor=None, location_ids=None) -> None:
    note = (
        SalesNote.objects.filter(salon=salon, pk=note_id)
        .filter(location_q(location_ids, "operator__location"))
        .select_related("operator")
        .first()
    )
    if note is None:
        raise HttpError(404, "Nota non trovata")
    log_activity(
        salon, "sales_note.deleted", f"Nota di vendita di {note.amount} € eliminata ({note.operator_name or 'senza operatrice'})",
        actor=actor, location=note.operator.location_id if note.operator else None,
        payload={"note_id": note.id, "amount": str(note.amount)},
    )
    note.delete()
