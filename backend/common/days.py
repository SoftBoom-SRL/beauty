"""I giorni del salone come istanti: come si cercano le righe di una giornata o di un periodo."""

import datetime as dt

from django.db.models import Q
from django.utils import timezone

# Oltre, la mezzanotte del salone esce dal calendario di Python. Le date arrivano anche dai
# filtri: battendo l'anno a mano il campo manda per un attimo «0001», e non è un errore del server.
_FIRST_DAY, _LAST_DAY = dt.date(2, 1, 1), dt.date(9998, 12, 31)


def day_bounds(first: dt.date, last: dt.date | None = None) -> tuple[dt.datetime, dt.datetime]:
    """Dal giorno `first` al giorno `last` compreso (di serie lui solo), come istanti [inizio, fine).

    Le mezzanotti sono quelle del salone: la domenica in cui cambia l'ora dura 23 o 25 ore.
    """
    first, last = (min(max(day, _FIRST_DAY), _LAST_DAY) for day in (first, last or first))
    after = last + dt.timedelta(days=1)
    return tuple(timezone.make_aware(dt.datetime.combine(day, dt.time.min)) for day in (first, after))


def in_days(field: str, first: dt.date, last: dt.date | None = None) -> Q:
    """Filtro: `field` cade fra quei giorni compresi. Al posto di `field__date`.

    `start__date=…` diventa `(start AT TIME ZONE 'Europe/Rome')::date`, e così
    PostgreSQL non può usare l'indice (salone, inizio): ogni apertura dell'agenda
    leggeva tutte le visite mai prese dal salone, 71 ms invece di 0,1 con quattro
    anni di storico, e in conferma succede col salone bloccato (01-12 della
    revisione del 22/12/2026).
    """
    start, end = day_bounds(first, last)
    return Q(**{f"{field}__gte": start, f"{field}__lt": end})
