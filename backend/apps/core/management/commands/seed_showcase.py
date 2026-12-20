"""Salone dimostrativo per un potenziale cliente, da un profilo (apps.core.showcase).

    python manage.py seed_showcase newconceptnails [--reset] [--password P]
        [--allow-production] [--days N]

Crea il salone del profilo come salone dimostrativo (`Salon.is_demo`: non
manda messaggi alle clienti, e `--reset` lo può cancellare), con due sedi,
listino, operatrici, clienti inventate, lo storico degli ultimi `--days`
giorni (90 di serie) incassato con la cassa, l'agenda di oggi e quella dei
prossimi giorni. Stampa gli accessi (titolare e reception, una password per
tutti, mostrata solo ora) e gli indirizzi da mandare al potenziale cliente.

È pensato per la produzione: lo si lancia una volta dal terminale di Coolify
della risorsa `beauty-api` (vedi DEPLOY.md). Con DEBUG spento serve
`--allow-production`, perché il comando crea un account di accesso. Non
tocca mai un salone vero: rifiuta lo slug di un salone che non è
dimostrativo e un accesso del profilo che appartiene a un salone vero;
`--reset` cancella e ricrea soltanto il salone dimostrativo del profilo.
Tutto in una transazione: se qualcosa va storto non resta niente a metà.
"""

import logging
import secrets
import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.core.demo import NotADemoSalon, delete_demo_salon
from apps.core.models import Salon
from apps.core.showcase import PROFILES
from apps.core.showcase.builder import build_showcase, dashboard_urls, refusal


class Command(BaseCommand):
    help = "Crea il salone dimostrativo di un profilo per un potenziale cliente (anche in produzione)"

    def add_arguments(self, parser):
        parser.add_argument("profile", help=f"Il profilo del salone: {', '.join(sorted(PROFILES))}")
        parser.add_argument("--reset", action="store_true", help="Cancella il salone dimostrativo e lo ricrea")
        parser.add_argument(
            "--password", default="",
            help="Password dei tre accessi (di serie una casuale, stampata una volta sola)",
        )
        parser.add_argument(
            "--allow-production", action="store_true",
            help="Esegui con DEBUG spento: è il caso d'uso, la demo per un potenziale cliente in produzione",
        )
        parser.add_argument("--days", type=int, default=90, help="Giorni di storico (90 di serie)")

    def handle(self, *args, **options):
        profile = PROFILES.get(options["profile"])
        if profile is None:
            raise CommandError(
                f"Profilo «{options['profile']}» sconosciuto: quelli disponibili sono {', '.join(sorted(PROFILES))}."
            )
        if not settings.DEBUG and not options["allow_production"]:
            raise CommandError(
                "seed_showcase è pensato proprio per creare in produzione un salone dimostrativo da far "
                "provare a un potenziale cliente, con account di accesso veri: con DEBUG spento parte solo "
                "con --allow-production, scritto apposta."
            )
        if options["days"] < 0:
            raise CommandError("--days non può essere negativo.")
        reason = refusal(profile)
        if reason:
            raise CommandError(reason)
        existing = Salon.objects.filter(slug=profile.slug, is_demo=True).first()
        if existing and not options["reset"]:
            self.stdout.write(self.style.WARNING(
                f"Il salone dimostrativo «{existing.name}» ({profile.slug}) c'è già: usa --reset per ricrearlo."
            ))
            return

        password = options["password"] or secrets.token_urlsafe(9)
        started = time.monotonic()
        # Ogni visita dello storico accoda i suoi eventi (non inviati: è una
        # demo) e il registro ne scrive una riga ciascuno: migliaia di righe nel
        # terminale di Coolify, fra cui il riepilogo con gli accessi si perdeva.
        events_log = logging.getLogger("youty.events")
        level = events_log.level
        events_log.setLevel(logging.WARNING)
        try:
            with transaction.atomic():
                if existing:
                    try:
                        delete_demo_salon(existing)
                    except NotADemoSalon as exc:  # già escluso da `refusal`, ma è l'ultima difesa
                        raise CommandError(str(exc)) from exc
                result = build_showcase(profile, password=password, days=options["days"])
        finally:
            events_log.setLevel(level)
        elapsed = time.monotonic() - started
        self._report(profile, result, password, elapsed)

    def _report(self, profile, result, password, elapsed):
        dashboard, client_app = dashboard_urls(profile)
        counts = result.counts
        lines = [
            f"Salone dimostrativo creato: {result.salon.name} (slug {result.salon.slug}) in {elapsed:.0f} s",
            "",
            f"Dashboard:  {dashboard}",
            f"Web app delle clienti: {client_app}",
            "",
            "Accessi (password mostrata solo ora):",
        ]
        width = max(len(spec.email) for spec in profile.accounts)
        names = {location.key: location.name for location in profile.locations}
        for spec in profile.accounts:
            where = ", ".join(names[key] for key in spec.locations) or "tutte le sedi"
            who = "titolare" if spec.owner else f"{spec.role}, vede solo {where}"
            lines.append(f"  {spec.email.ljust(width)}  {password}   ({who})")
        lines += [
            "",
            f"  {counts['locations']} sedi · {counts['operators']} operatrici · {counts['services']} servizi "
            f"+ {counts['addons']} aggiuntivi · {counts['clients']} clienti",
            f"  visite: {counts['visits_past']} nei giorni passati · {counts['visits_today']} oggi · "
            f"{counts['visits_future']} nei prossimi giorni · {counts['visits_closed']} incassate · "
            f"{counts['no_shows']} no-show · {counts['cancelled']} annullate",
            f"  {counts['sales']} vendite · incassato € {counts['revenue']} · {counts['products']} prodotti "
            f"({counts['stock_movements']} movimenti) · {counts['gift_cards']} gift card · "
            f"{counts['packages_sold']} pacchetti · {counts['waitlist']} in lista d'attesa · "
            f"{counts['loyalty_members']} iscritte alla fedeltà",
            f"  messaggi non inviati (salone dimostrativo): {counts['outbox_skipped']}",
        ]
        self.stdout.write(self.style.SUCCESS("\n".join(lines)))
        if result.closed_today:
            self.stdout.write(self.style.WARNING(
                "Oggi il salone è chiuso: l'agenda di oggi è vuota. Per far trovare la giornata piena, "
                "rilancia con --reset la mattina di un giorno di apertura."
            ))
        if result.rejected:
            self.stdout.write(self.style.WARNING(
                f"{result.rejected} prenotazioni pianificate non sono entrate in agenda (orario non libero)."
            ))
