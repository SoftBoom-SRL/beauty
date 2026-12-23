#!/usr/bin/env python
"""Database usa e getta per lo smoke test: migrate, cache, seed_demo ripetibile.

    python seed.py <backend-dir>

Legge DATABASE_URL (sqlite:////percorso/assoluto) e SMOKE_NOW dall'ambiente
(li imposta smoke.sh). Prima di Django ferma l'orologio a SMOKE_NOW e sostituisce
`secrets`/`random`/`uuid.uuid4` con un generatore a seme fisso (smokeclock.py):
due esecuzioni producono lo stesso database, riga per riga, compresi i codici
generati a caso (gift card, coupon, token dei webhook delle automazioni).
Ai dati della demo aggiunge una visita fra qualche giorno (`future_visit`).
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import smokeclock  # noqa: E402

SEED = 20260924


def main():
    if len(sys.argv) != 2:
        sys.exit("uso: seed.py <backend-dir>")
    if not os.environ.get("DATABASE_URL", "").startswith("sqlite:"):
        sys.exit("seed.py: DATABASE_URL deve puntare a un sqlite usa e getta")
    smokeclock.start_clock()
    smokeclock.seed_rng(SEED)
    smokeclock.django_env(sys.argv[1])

    import django

    django.setup()
    from django.conf import settings
    from django.core.management import call_command
    from django.utils import timezone

    db = settings.DATABASES["default"]["NAME"]
    print(f"[seed] database {db} · ora del backend {timezone.localtime().isoformat()}", flush=True)
    call_command("migrate", interactive=False, verbosity=0)
    call_command("createcachetable", verbosity=0)
    call_command("seed_demo", reset=True, password="theparlour")
    future_visit()
    print("[seed] fatto", flush=True)


def future_visit():
    """Un'altra visita di Giada Bellini fra tre giorni, uguale a quella di oggi.

    Quella di oggi è fra mezz'ora, sotto il preavviso del salone (24 ore): l'app
    cliente dice di chiamare, e i passi «Sposta» e «Annulla» non avrebbero niente
    da provare. La domenica il salone è chiuso: allora il giorno dopo.
    """
    import datetime as dt

    from apps.agenda.models import Appointment

    visit = Appointment.objects.get(client__first_name="Giada", client__last_name="Bellini")
    items = list(visit.items.all())
    days = 3 if (visit.start + dt.timedelta(days=3)).isoweekday() != 7 else 4
    visit.pk, visit._state.adding = None, True
    visit.start += dt.timedelta(days=days)
    visit.save()
    for item in items:
        item.pk, item._state.adding = None, True
        item.appointment = visit
        item.save()


if __name__ == "__main__":
    main()
