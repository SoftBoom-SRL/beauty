"""Servizi trasversali: registro attività + outbox eventi verso Yourang.

Ogni app chiama queste due funzioni dentro le proprie transazioni:

    log_activity(salon, "appointment.created", "Nuovo appuntamento per Sofia Ricci",
                 actor=ctx.user, payload={"appointment_id": appt.id})
    emit_event(salon, "appointment.created", {...})

Un evento può essere TRATTENUTO per qualche secondo prima della consegna
(`delay_seconds`) e legato a un oggetto (`coalesce_key`). Finché è trattenuto
nessuno l'ha ancora ricevuto, quindi si può ancora fondere con un evento
successivo sullo stesso oggetto o farlo sparire del tutto: è così che un
appuntamento inserito e spostato un istante dopo produce un messaggio solo.

Un tipo nuovo di evento o di riga del registro va scritto anche in altri due
posti, se serve: la scadenza del messaggio per Yourang in core.outbox
(`EXPIRY_FIELDS`/`EXPIRY_AGES`: senza, non scade mai) e l'area che lo riceve
nel feed live in core.livefeed (`LIVE_FEED_SCOPES`: senza, il feed non lo
consegna a nessuno, nemmeno al titolare).
"""

import logging

from django.utils import timezone
from ninja.errors import HttpError

from common.days import day_bounds

from .models import ActivityLog, Location, OutboxEvent, Salon, SalonSettings

logger = logging.getLogger("youty.events")


# Lunghezze delle colonne di ActivityLog: il registro va TRONCATO, non fatto
# fallire. log_activity gira dentro la transazione dell'operazione, quindi un
# nome o un riepilogo troppo lunghi facevano fallire l'azione vera e propria —
# una collaboratrice con un nome di 130 caratteri non poteva più fare nulla.
MAX_ACTOR_NAME = 120
MAX_SUMMARY = 255
MAX_TYPE = 60


def log_activity(salon, type: str, summary: str, *, actor=None, location=None, payload=None):
    """Una riga del registro attività (e un evento del feed dal vivo).

    `location`: la sede di ciò che è successo, come oggetto o come id (di solito
    `visita.location_id`, che non costa una query). Va passata per tutto quello
    che una sede ce l'ha (visite, vendite, pause, operatrici, cabine…): chi è
    limitata ad altre sedi non deve leggerlo né nel registro né dal vivo
    (`core.livefeed`). Senza sede la riga è di tutto il salone, e la legge
    chiunque ne abbia il permesso d'area.
    """
    actor_name = (actor.get_full_name() or actor.email) if actor else ""
    return ActivityLog.objects.create(
        salon=salon,
        location_id=getattr(location, "pk", location),
        actor=actor if (actor and getattr(actor, "pk", None)) else None,
        actor_name=actor_name[:MAX_ACTOR_NAME],
        type=str(type)[:MAX_TYPE],
        summary=str(summary)[:MAX_SUMMARY],
        payload=payload or {},
    )


# Perché l'evento di un salone dimostrativo non è partito: si legge nell'admin
# (Outbox Yourang) accanto allo stato «Non inviato».
DEMO_SKIP_NOTE = (
    "Non inviato: salone dimostrativo. Le clienti di una demo sono inventate e "
    "nessun messaggio (conferme, promemoria, codici di accesso, automazioni) esce."
)


def emit_event(
    salon,
    event_type: str,
    payload: dict | None = None,
    *,
    delay_seconds: int = 0,
    coalesce_key: str = "",
):
    """Accoda un evento per Yourang: lo consegna il worker `flush_outbox` (core.outbox).

    `delay_seconds` > 0 trattiene l'evento: prima di quell'istante nessun worker
    lo consegna (vedi `core.outbox._due`). `coalesce_key` lo lega a un oggetto,
    così chi emette l'evento successivo può ritrovarlo con `held_events` e
    fonderlo invece di accodarne un altro; il worker consegna inoltre gli eventi
    con la stessa chiave nell'ordine in cui sono nati.

    Un salone dimostrativo (`Salon.is_demo`) non manda messaggi: l'evento nasce
    `skipped`, già concluso, e nessun worker lo consegna né lo ritenta (vedi
    `DEMO_SKIP_NOTE`).
    """
    now = timezone.now()
    if salon.is_demo:
        event = OutboxEvent.objects.create(
            salon=salon,
            event_type=event_type,
            payload=payload or {},
            coalesce_key=coalesce_key or "",
            status=OutboxEvent.Status.SKIPPED,
            last_error=DEMO_SKIP_NOTE,
            next_attempt_at=None,
            due_at=now,
        )
        logger.info("outbox event %s (#%s) non inviato: salone dimostrativo", event_type, event.id)
        return event
    hold_until = (
        now + timezone.timedelta(seconds=int(delay_seconds))
        if delay_seconds and int(delay_seconds) > 0
        else None
    )
    event = OutboxEvent.objects.create(
        salon=salon,
        event_type=event_type,
        payload=payload or {},
        coalesce_key=coalesce_key or "",
        next_attempt_at=hold_until,
        due_at=hold_until or now,
    )
    # Solo tipo e id: il payload può contenere dati personali e codici OTP,
    # che non devono finire nei log.
    logger.info("outbox event %s (#%s)", event_type, event.id)
    return event


# ---- Ritardo di sicurezza e fusione degli eventi ---------------------------------

# Secondi di trattenuta se il salone non ha ancora impostazioni salvate.
DEFAULT_AUTOMATION_DELAY_SECONDS = SalonSettings._meta.get_field(
    "automation_delay_seconds"
).default


def automation_delay_seconds(salon) -> int:
    """Quanti secondi trattenere gli eventi dell'agenda, per questo salone."""
    value = (
        SalonSettings.objects.filter(salon=salon)
        .values_list("automation_delay_seconds", flat=True)
        .first()
    )
    return int(DEFAULT_AUTOMATION_DELAY_SECONDS if value is None else value)


def held_events(salon, coalesce_key: str, *, now=None, lock: bool = False):
    """Eventi ancora TRATTENUTI per quell'oggetto: nessuno li ha ancora ricevuti.

    `attempts=0` esclude quelli già tentati e in attesa di ritentativo: quelli
    possono essere arrivati a destinazione (timeout di rete con risposta persa),
    quindi non si toccano. `lock=True` solo dentro una transazione: serve a non
    far fondere lo stesso evento a due richieste in parallelo.
    """
    now = now or timezone.now()
    qs = OutboxEvent.objects.filter(
        salon=salon,
        coalesce_key=coalesce_key,
        status=OutboxEvent.Status.PENDING,
        attempts=0,
        next_attempt_at__gt=now,
    ).order_by("id")
    return qs.select_for_update() if lock else qs


def supersede_events(events) -> int:
    """Marca gli eventi come sostituiti: non partiranno mai. Ritorna quanti."""
    ids = [event.id for event in events]
    if not ids:
        return 0
    # Filtro ripetuto su status: fra la lettura e questo UPDATE un worker può
    # aver preso in carico l'evento, e in quel caso il messaggio è già in volo.
    count = OutboxEvent.objects.filter(
        id__in=ids, status=OutboxEvent.Status.PENDING
    ).update(status=OutboxEvent.Status.SUPERSEDED, next_attempt_at=None)
    if count:
        logger.info("outbox superseded %s eventi (%s)", count, ids)
    return count


# ---- Orari di apertura -----------------------------------------------------------

WEEKDAYS_IT = ["Lun", "Mar", "Mer", "Gio", "Ven", "Sab", "Dom"]


def normalize_opening_hours_week(value) -> dict:
    """Valida {"0".."6": [["HH:MM","HH:MM"], …]} e ritorna la forma canonica.

    Solleva ValueError con messaggio user-facing. Accetta chiavi int o str,
    intervalli come liste/tuple di due stringhe "H:MM"/"HH:MM"; ordina e
    rifiuta sovrapposizioni e intervalli invertiti.

    `{}` (come None o "") vuol dire «orari non impostati», com'è in /admin/:
    prima diventava sette giorni vuoti, cioè «chiuso tutti i giorni», e
    l'agenda smetteva di proporre orari.
    """
    import re

    if value in (None, "") or (isinstance(value, dict) and not value):
        return {}
    if not isinstance(value, dict):
        raise ValueError("Orari non validi")
    out: dict[str, list] = {}
    for day in range(7):
        raw = value.get(str(day), value.get(day, []))
        if raw in (None, ""):
            raw = []
        if not isinstance(raw, (list, tuple)):
            raise ValueError(f"Orari non validi per {WEEKDAYS_IT[day]}")
        ranges = []
        for rng in raw:
            if not isinstance(rng, (list, tuple)) or len(rng) != 2:
                raise ValueError(f"Intervallo non valido per {WEEKDAYS_IT[day]}")
            mins = []
            for hm in rng:
                m = re.fullmatch(r"(\d{1,2}):(\d{2})", str(hm).strip())
                # La giornata finisce a mezzanotte: "24:30" veniva accettato e
                # salvato, il salone risultava chiuso in agenda e le
                # Impostazioni continuavano a mostrare una fascia dall'aria valida.
                if not m or int(m.group(2)) > 59 or int(m.group(1)) * 60 + int(m.group(2)) > 24 * 60:
                    raise ValueError(f"Orario non valido per {WEEKDAYS_IT[day]}: {hm}")
                mins.append(int(m.group(1)) * 60 + int(m.group(2)))
            if mins[1] <= mins[0]:
                raise ValueError(f"Intervallo invertito per {WEEKDAYS_IT[day]}")
            ranges.append(mins)
        ranges.sort()
        for a, b in zip(ranges, ranges[1:]):
            if b[0] < a[1]:
                raise ValueError(f"Intervalli sovrapposti per {WEEKDAYS_IT[day]}")
        out[str(day)] = [[f"{a // 60:02d}:{a % 60:02d}", f"{b // 60:02d}:{b % 60:02d}"] for a, b in ranges]
    return out


def opening_hours_text(week: dict) -> str:
    """Riassunto leggibile: "Lun–Ven 9:00–13:00, 14:00–19:00 · Sab 9:00–13:00 · Dom chiuso"."""
    if not week:
        return ""

    def fmt(rng):
        return ", ".join(f"{_short(a)}–{_short(b)}" for a, b in rng)

    def _short(hm):
        h, m = hm.split(":")
        return f"{int(h)}:{m}"

    groups = []  # [ [start_day, end_day, label] ]
    for day in range(7):
        label = fmt(week.get(str(day), [])) or "chiuso"
        if groups and groups[-1][2] == label and groups[-1][1] == day - 1:
            groups[-1][1] = day
        else:
            groups.append([day, day, label])
    parts = []
    for a, b, label in groups:
        days = WEEKDAYS_IT[a] if a == b else f"{WEEKDAYS_IT[a]}–{WEEKDAYS_IT[b]}"
        parts.append(f"{days} {label}")
    return " · ".join(parts)


def location_opening_week(location) -> dict | None:
    """Gli orari propri della sede (Impostazioni → Sedi), None se segue quelli del salone.

    Stanno in `SalonSettings.location_opening_hours`, per id di sede: vedi il
    modello per il perché.
    """
    salon_settings = getattr(location.salon, "settings", None)
    return (getattr(salon_settings, "location_opening_hours", None) or {}).get(str(location.pk)) or None


def keep_past_shifts_of(salon) -> None:
    """Prima di cambiare gli orari di apertura: le ferie già godute restano contate coi vecchi.

    Un giorno di ferie pesa se il centro era aperto; aggiungendo oggi la chiusura
    del lunedì, tutti i lunedì di ferie dell'anno smettevano di contare.
    """
    from apps.staff.hr import keep_past_shifts  # lazy: lo staff legge gli orari da qui
    from apps.staff.models import Operator

    keep_past_shifts(Operator.objects.filter(salon=salon))


def set_location_opening_hours(location, week) -> dict | None:
    """Dà alla sede orari di apertura suoi, o la rimette su quelli del salone.

    `week` nel formato di `opening_hours_week`; None o {} = come il salone.
    Ritorna gli orari salvati (None = come il salone). ValueError con il
    messaggio per l'utente se non sono validi. Sotto lock sulla riga delle
    impostazioni: due sedi salvate insieme non si cancellano a vicenda.
    """
    from django.db import transaction

    cleaned = normalize_opening_hours_week(week)
    with transaction.atomic():
        salon_settings = (
            SalonSettings.objects.select_for_update().filter(salon_id=location.salon_id).first()
            or SalonSettings.objects.create(salon_id=location.salon_id)
        )
        hours = dict(salon_settings.location_opening_hours or {})
        if hours.get(str(location.pk)) != (cleaned or None):
            keep_past_shifts_of(location.salon)
        if cleaned:
            hours[str(location.pk)] = cleaned
        else:
            hours.pop(str(location.pk), None)
        salon_settings.location_opening_hours = hours or None
        salon_settings.save(update_fields=["location_opening_hours", "updated_at"])
    return cleaned or None


# ---- Salone e sede predefinita ---------------------------------------------------


def get_salon_by_slug(slug: str) -> Salon:
    """Il salone di una richiesta pubblica, dal suo slug, o 404 «Salone non trovato».

    Gli endpoint senza autenticazione ricevono il salone come slug (`?salon=`
    per branding, catalogo, operatrici e disponibilità; `salon_slug` nel corpo
    per registrazione e accesso dall'app e per il modulo contatti) e lo
    cercavano ciascuno a mano, in sei copie uguali. Nessun filtro in più: il
    salone demo si trova come gli altri, con una sola query e senza
    `select_related`, come nelle copie.

    Dopo un cambio di slug vale anche quello precedente (`previous_slug`): i
    link e i QR già dati alle clienti continuano a funzionare.
    """
    salon = Salon.objects.filter(slug=slug).first() or Salon.objects.filter(previous_slug=slug).first()
    if salon is None:
        raise HttpError(404, "Salone non trovato")
    return salon


def open_locations(salon):
    """Le sedi aperte del salone: quelle fra cui si sceglie e in cui si lavora.

    Una sede chiusa (`Location.closed_at`, vedi `core.locations`) resta a
    database con la sua storia: chi elenca le sedi per prenotare, incassare,
    assegnare o contare quante ce ne sono passa da qui; chi legge dati già
    scritti (analisi, registro, movimenti) le guarda tutte.
    """
    return salon.locations.filter(closed_at__isnull=True)


def default_location(salon):
    """La sede su cui lavora l'app cliente: la predefinita, altrimenti la prima aperta.

    Ricerca e prenotazione devono guardare la stessa: cercando su tutte le sedi
    e prenotando su quella predefinita, l'app proponeva orari di un'operatrice
    che lavora altrove e poi rispondeva 409 alla conferma.

    Sta in core e non nell'agenda perché serve anche fuori: le operatrici
    pubbliche dello staff la importavano da `agenda.services` con un import
    pigro, e il branding pubblico ne aveva una copia.
    """
    places = open_locations(salon)
    return places.filter(is_default=True).first() or places.first()


def online_locations(salon) -> list:
    """Le sedi in cui si prenota dalla web app: la predefinita per prima, poi
    quelle che il titolare ha reso prenotabili online (`bookable_online`).

    Senza scelte del titolare c'è solo la predefinita, e l'app prenota lì come
    ha sempre fatto: un salone che aveva già più sedi non si ritrova un passo
    «Scegli la sede» che nessuno ha deciso, con visite che nascono in una sede
    che la reception non guarda.
    """
    main = default_location(salon)
    if main is None:
        return []
    others = open_locations(salon).filter(bookable_online=True).exclude(pk=main.pk).order_by("id")
    return [main, *others]


def make_only_default_location(salon, location, *, before) -> None:
    """La sede predefinita è UNA: le altre vanno azzerate nella stessa transazione.

    Chi legge fa `filter(is_default=True).first()` (`default_location`), che
    senza ordinamento esplicito restituisce la più vecchia: marcandone una
    seconda, la scelta del titolare veniva ignorata e dall'interfaccia non c'era
    modo di correggerla. La chiamano l'API delle sedi e l'admin: stava in
    core/api.py, e il salvataggio da /admin/ ne restava senza.

    `before`: la `default_location` letta prima di salvare (None se non c'era).
    Se perde il posto resta prenotabile online: il suo interruttore era spento
    perché la predefinita lo è sempre, e scegliendone un'altra spariva dalla web
    app senza che nessuno l'avesse deciso (11-04 della revisione del 22/12/2026).
    """
    Location.objects.filter(salon=salon, is_default=True).exclude(pk=location.pk).update(
        is_default=False
    )
    if before is not None and before.pk != location.pk:
        Location.objects.filter(pk=before.pk).update(bookable_online=True)


def location_delete_blocker(location, *, deleting=()) -> str | None:
    """Perché la sede non si può eliminare (o chiudere), o None se si può.

    La regola unica di ogni punto che toglie sedi: l'API (`DELETE
    /api/core/locations/{id}`, che risponde 400 con questo messaggio, sia che
    la sede si chiuda sia che si elimini: vedi `core.locations`) e l'admin di
    Django. Stava dentro l'endpoint, e da /admin/ la sede si eliminava senza
    nessuno di questi controlli. Si ferma se:
    - è l'ultima sede aperta del salone (con `deleting`, gli id delle altre
      sedi eliminate insieme dall'admin: tutte le sedi di un salone in un colpo
      lasciavano il salone senza sede, e l'app clienti senza dove prenotare);
    - è la predefinita: visite senza sede, app delle clienti, negozio online e
      merce vanno lì, e quale prenda il suo posto lo decide il titolare;
    - è l'unica sede di qualche membro (o di un invito in attesa, vedi
      `accounts.team.members_only_in`), che resterebbe senza sedi, cioè con
      tutte: si chiede prima di assegnargliene un'altra, invece di allargarle
      l'accesso in silenzio. Con `deleting` contano anche le sedi eliminate
      insieme: chi ha Nord e Sud, tolte in un colpo dall'admin, restava senza;
    - è collegata a Treatwell (con qualunque collegamento: uno per sede), o ha
      cabine sue: senza sede tornerebbero «per tutte le sedi» (SET_NULL), le
      visite di ogni altra sede partirebbero verso la venue Treatwell di questa
      e la sua cabina laser vincolerebbe anche le altre. Lo si decide prima;
    - ci lavora qualcuna, o ci sono visite da fare: un'operatrice senza sede è
      prenotabile in tutte, e chi ha un appuntamento lì riceverebbe nome e
      indirizzo della predefinita (08-01 della revisione del 22/12/2026).
    """
    together = set(deleting) - {location.pk}
    others = open_locations(location.salon).exclude(pk__in={location.pk, *together})
    if not others.exists():
        return "Il salone resterebbe senza sedi" if together else "Impossibile eliminare l'unica sede"
    from apps.accounts.team import members_only_in  # lazy: core non dipende dagli account

    only_here = members_only_in(location, together)
    if only_here and together:
        return (
            "Con le altre sedi eliminate insieme resterebbero senza sedi " + ", ".join(only_here)
            + ": assegna loro un'altra sede (Impostazioni → Team) prima di eliminarle"
        )
    if only_here:
        return (
            "Questa sede è l'unica di " + ", ".join(only_here)
            + ": assegna loro un'altra sede (Impostazioni → Team) prima di eliminarla"
        )
    from apps.catalog.models import Cabin  # lazy: core non dipende dal catalogo
    from apps.treatwell.models import TreatwellConnection  # lazy

    linked = TreatwellConnection.objects.filter(salon_id=location.salon_id, location=location).first()
    if linked is not None and not linked.is_primary:
        # Il collegamento di una sede aggiunta dopo la prima (un collegamento per
        # sede): «scegli un'altra sede» era un vicolo cieco, perché le altre sedi
        # hanno già il loro collegamento (409). Quello si toglie.
        return (
            "Questa sede ha un suo collegamento a Treatwell: toglilo prima "
            "(Impostazioni → Collegamento agenda esterna → Sedi collegate), poi eliminala"
        )
    if linked is not None:
        return (
            "Questa sede è collegata a Treatwell: scegli prima un'altra sede per il collegamento "
            "(Impostazioni → Collegamento agenda esterna), poi eliminala"
        )
    cabins = list(
        Cabin.objects.filter(salon_id=location.salon_id, location=location)
        .order_by("name")
        .values_list("name", flat=True)
    )
    if cabins:
        return (
            "Le cabine " + ", ".join(cabins) + " sono di questa sede: "
            "spostale in un'altra sede o eliminale (Servizi → Cabine) prima di eliminarla"
        )
    if location.is_default:
        return (
            "Questa è la sede predefinita: segna prima come predefinita un'altra sede "
            "(Impostazioni → Sedi), poi eliminala"
        )
    from apps.staff.operators import working_at  # lazy: core non dipende dallo staff

    staff = working_at(location)
    if staff:
        return (
            "Lavorano in questa sede: " + ", ".join(staff)
            + ". Da' loro un'altra sede e togli i turni che hanno qui (Staff) prima di eliminarla"
        )
    from apps.agenda.models import Appointment  # lazy: core non dipende dall'agenda

    # Da oggi, non da adesso: la visita in corso va prima chiusa. Quelle rimaste
    # aperte nei giorni passati no, c'è chi le lascia così a centinaia.
    ahead = Appointment.objects.filter(
        location=location, status__in=Appointment.OPEN_STATUSES, start__gte=day_bounds(timezone.localdate())[0]
    ).count()
    if ahead:
        return (
            ("C'è 1 appuntamento da fare" if ahead == 1 else f"Ci sono {ahead} appuntamenti da fare")
            + " in questa sede: annullali o riprendili in un'altra sede prima di eliminarla"
        )
    return None
