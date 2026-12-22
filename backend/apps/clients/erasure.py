"""«Cancella i dati personali»: la cliente che lo chiede diventa una scheda senza nome.

Una cliente che è venuta almeno una volta non si può eliminare: la visita la
protegge (`Appointment.client` è PROTECT, perché la cascata portava via lo
storico e gli incassi del salone), e la dashboard sapeva solo archiviarla. A chi
chiedeva di essere cancellata restavano in archivio nome, numero, note, foto,
firme e dichiarazione di salute (07-03 della revisione del 22/12/2026, GDPR
art. 17).

`erase` svuota la scheda e toglie ciò che la riconosce anche fuori da qui: gli
invii a Yourang già conclusi, il registro attività, l'indirizzo degli ordini
online, l'abbinamento col gestionale esterno, la carta salvata su Stripe. Visite e
vendite restano, su una scheda senza nome: sono i conti del salone. Non si torna
indietro, quindi:

- lo fa solo il titolare, che prima vede che cosa succede (`preview`);
- finché c'è qualcosa in sospeso con lei (`blockers`) si rifiuta: senza nome e
  numero nessuno saprebbe più chi aspettare, o a chi chiedere e ridare i soldi.

Restano fuori il contatto su Yourang, che da qui non si può eliminare (la cliente
però esce dalle promozioni), i pagamenti già fatti su Stripe, le copie di
sicurezza del database e ciò che è stato scritto a mano altrove, come il motivo
di una correzione di cassa.
"""

import re
from decimal import Decimal

from django.apps import apps as registry
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone
from ninja.errors import HttpError

from apps.core.services import MAX_SUMMARY, log_activity
from common.days import day_bounds
from common.money import CENT

from .models import Client, default_consents
from .profiles import archive_profile, notify_marketing

ERASED_NAME = ("Dati", "cancellati")
ERASED_MESSAGE = (
    "I dati di questa cliente sono stati cancellati su sua richiesta: se torna, crea una scheda nuova"
)

# Che cosa succede alle righe legate alla cliente. Un modello nuovo con una
# chiave verso `Client` va messo in uno dei due elenchi: lo controlla un test.
DELETED = (
    "accounts.ClientOTP",
    "agenda.WaitlistEntry",
    "clients.ClientNote",
    "clients.TechnicalSheet",
    "consents.ConsentEvent",
    "consents.ConsentSignature",
    "consents.HealthProfile",
    "consents.HealthProfileRevision",
    "consents.MarketingPreference",
    "integrations.YourangContactSync",
)
KEPT = (
    "agenda.Appointment",  # senza le note
    "automations.AutomationSend",  # dice solo che un messaggio è partito
    "clients.Client",  # chi si contattava tramite lei: scollegata, come in `archive_profile`
    "marketing.Coupon",
    "marketing.ExclusiveMembership",
    "marketing.GiftCard",  # senza il nome di chi la riceve
    "marketing.LoyaltyAccount",
    "sales.Sale",
    "shop.ShopOrder",  # senza l'indirizzo
)
# La motivazione di un annullamento e la nota scritta a mano dopo (`joinReason`
# nella dashboard: «Malattia — ha la varicella»): resta solo la prima.
REASON_SEP = " — "


def refuse_if_erased(client: Client) -> None:
    """409 per chi vuole scrivere su una scheda cancellata: tornerebbe ad avere dei dati."""
    if client.erased_at is not None:
        raise HttpError(409, ERASED_MESSAGE)


# ---- Prima di farlo --------------------------------------------------------------


def blockers(client: Client) -> list[dict]:
    """Che cosa c'è ancora in sospeso con lei: `{code, count, amount}`, vuoto se niente.

    `visits` gli appuntamenti aperti da oggi in poi, `due` quanto deve ancora al
    salone, `refunds` le caparre che il salone deve ridarle, `orders` gli ordini
    online non conclusi.
    """
    from apps.agenda.models import Appointment  # lazy, come gli altri modelli qui sotto
    from apps.sales.dues import client_amount_due, open_dues
    from apps.shop.models import ShopOrder

    deposits, orders = Appointment.DepositStatus, ShopOrder.Status
    visits = Appointment.objects.filter(client=client)
    today, _ = day_bounds(timezone.localdate())
    pending = {
        "visits": visits.filter(status__in=Appointment.OPEN_STATUSES, start__gte=today).count(),
        "due": open_dues(client).count(),
        "refunds": visits.filter(deposit_status__in=(deposits.REFUND_DUE, deposits.REFUNDING)).count(),
        "orders": ShopOrder.objects.filter(client=client)
        .exclude(status__in=(orders.COMPLETED, orders.CANCELLED, orders.REFUNDED))
        .count(),
    }
    return [
        {"code": code, "count": count, "amount": client_amount_due(client) if code == "due" else None}
        for code, count in pending.items()
        if count
    ]


def _blocked_message(found: list[dict]) -> str:
    texts = {
        "visits": lambda n, _: "ha un appuntamento in agenda" if n == 1 else f"ha {n} appuntamenti in agenda",
        "due": lambda _, amount: f"deve ancora saldare € {amount}",
        "refunds": lambda n, _: "aspetta il rimborso di una caparra" if n == 1 else f"aspetta il rimborso di {n} caparre",
        "orders": lambda n, _: "ha un ordine online non concluso" if n == 1 else f"ha {n} ordini online non conclusi",
    }
    return "Dati non cancellati, la cliente " + ", ".join(texts[b["code"]](b["count"], b["amount"]) for b in found)


def preview(client: Client) -> dict:
    """Che cosa succede cancellando i dati (`ClientErasureOut`), da mostrare prima di chiedere conferma."""
    from apps.agenda.models import Appointment  # lazy
    from apps.marketing.codes import not_expired_q
    from apps.marketing.models import GiftCard

    cards = GiftCard.objects.filter(
        Q(recipient_client=client) | Q(recipient_client__isnull=True, recipient_name="", buyer_client=client),
        not_expired_q(timezone.now()),
        status=GiftCard.Status.ACTIVE,
        payment_status=GiftCard.PaymentStatus.PAID,
    )
    return {
        "erased_at": client.erased_at,
        "blockers": [] if client.erased_at else blockers(client),
        "visits": Appointment.objects.filter(client=client).count(),
        "sales": client.sales.count(),
        "credit": (cards.aggregate(total=Sum("balance"))["total"] or Decimal("0")).quantize(CENT),
        "card_saved": bool(client.stripe_customer_id),
        "on_yourang": bool(client.yourang_contact_id),
    }


# ---- Farlo -------------------------------------------------------------------------


def erase(ctx, client: Client) -> tuple[Client, list[Client]]:
    """Cancella i dati personali. Ritorna la scheda e chi si contattava tramite lei.

    Ripetibile: su una scheda già cancellata riprova solo a togliere la carta da
    Stripe, se la prima volta Stripe non aveva risposto (`stripe_customer_id`
    resta scritto finché non conferma).
    """
    from apps.agenda.services.locking import lock_salon  # lazy
    from apps.sales.stripe_service import delete_customer

    unlinked = []
    with transaction.atomic():
        # Salone prima della scheda, come le scritture dell'agenda: una
        # prenotazione che sta entrando adesso si vede fra gli appuntamenti.
        lock_salon(ctx.salon)
        client = Client.objects.select_for_update().get(pk=client.pk)
        if client.erased_at is None:
            found = blockers(client)
            if found:
                raise HttpError(409, _blocked_message(found))
            _stop_marketing(ctx, client)
            hers = _traces(client)
            for label in DELETED:
                registry.get_model(label).objects.filter(client=client).delete()
            _clean_kept_rows(client, hers)
            _forget_events(client, hers)
            _anonymise_logs(client, hers)
            _empty_card(client)
            # Dopo aver tolto il nome: le righe che scrive nel registro non lo riportano.
            unlinked = archive_profile(ctx, client)
            log_activity(
                ctx.salon,
                "client.erased",
                "Dati personali di una cliente cancellati su sua richiesta",
                actor=ctx.user,
                payload={"client_id": client.id},
            )
    # Fuori dalla transazione: Stripe non si può disfare, e può non rispondere.
    delete_customer(client)
    return client, unlinked


def _stop_marketing(ctx, client: Client) -> None:
    """Fuori anche dalle promozioni che Yourang ha già in mano.

    Prima di togliere il numero: l'evento per Yourang lo contiene, e di là la
    cliente si ritrova da quello.
    """
    if (client.consents or {}).get("marketing"):
        client.consents = {**client.consents, "marketing": False}
        client.save(update_fields=["consents"])
        notify_marketing("marketing_consent_changed", client, accepted=False, source="dashboard", actor=ctx.user)


def _traces(client: Client) -> dict[str, set[int]]:
    """Gli id di ciò che parla di lei, col nome che hanno nel registro attività e negli eventi per Yourang."""
    from apps.agenda.models import Appointment  # lazy
    from apps.marketing.models import GiftCard

    def ids(rows) -> set[int]:
        return set(rows.values_list("id", flat=True))

    visits = ids(Appointment.objects.filter(client=client))
    return {
        "client_id": {client.id},
        "appointment_id": visits,
        "appointment_ids": visits,
        "entry_id": ids(client.waitlist_entries),
        "gift_card_id": ids(GiftCard.objects.filter(recipient_client=client)),
        "order_id": ids(client.shop_orders),
        "sale_id": ids(client.sales),
    }


def _clean_kept_rows(client: Client, hers: dict[str, set[int]]) -> None:
    """Dalle righe che restano (`KEPT`) si toglie ciò che parla di lei."""
    from apps.agenda.models import Appointment, UndoEntry  # lazy
    from apps.automations.models import AutomationSend
    from apps.integrations.models import YourangEventSync
    from apps.marketing.models import GiftCard
    from apps.shop.models import ShopOrder
    from apps.treatwell.models import TreatwellOp

    visits = Appointment.objects.filter(client=client)
    # «Da richiamare»: non c'è più nessuno da richiamare.
    visits.update(note="", client_note="", auto_released=False)
    for visit in visits.filter(cancel_reason__contains=REASON_SEP).only("cancel_reason"):
        Appointment.objects.filter(pk=visit.pk).update(cancel_reason=visit.cancel_reason.split(REASON_SEP)[0])
    # Un «torna indietro» rimetterebbe le note, o la visita appena disdetta.
    for entry in UndoEntry.objects.filter(salon=client.salon):
        snaps = [snap for side in (entry.before, entry.after) for snap in side.get("appointments") or []]
        touched = {snap["id"] for snap in snaps}.union(entry.created.get("appointments") or [])
        if touched & hers["appointment_id"]:
            entry.delete()
    YourangEventSync.objects.filter(appointment__in=visits).update(remote_client="")
    AutomationSend.objects.filter(client=client).update(error="")
    GiftCard.objects.filter(recipient_client=client).update(recipient_name="")
    ShopOrder.objects.filter(client=client).update(
        shipping_name="", shipping_address="", shipping_zip="", shipping_city="", shipping_province="",
        shipping_phone="", notes="", tracking="",
    )
    # Nome, numero ed email copiati nelle prenotazioni scritte di là. Quelle
    # ancora aperte sono disdette, che portano solo gli id.
    TreatwellOp.objects.filter(appointment__in=visits).exclude(status__in=TreatwellOp.OPEN_STATUSES).update(
        payload={}, result={}
    )


def _forget_events(client: Client, hers: dict[str, set[int]]) -> None:
    """Gli eventi su di lei, con nome e numero dentro, e gli abbinamenti che la farebbero ritrovare.

    Quelli non riusciti non li cancella nessuna pulizia, e quelli ancora in coda
    per lei non devono più partire. Resta da consegnare solo l'ultimo cambio del
    consenso marketing, cioè la revoca.

    Gli abbinamenti degli import da un altro gestionale restano: è da lì che si
    sa che la sua scheda è già stata portata, e un import rifatto la ricreerebbe.
    """
    from django.contrib.admin.models import LogEntry  # lazy
    from django.contrib.contenttypes.models import ContentType

    from apps.core.models import ExternalRef, OutboxEvent
    from apps.marketing.consent import CONSENT_EVENT
    from apps.treatwell.mapping import CUSTOMER
    from apps.treatwell.models import SOURCE

    about = Q(payload__phone=client.phone) if client.phone else Q()
    for key in ("client_id", "appointment_id", "entry_id", "order_id"):
        about |= Q(**{f"payload__{key}__in": list(hers[key])})
    events = OutboxEvent.objects.filter(about, salon=client.salon)
    revoked = events.filter(event_type=CONSENT_EVENT, status=OutboxEvent.Status.PENDING).order_by("id").last()
    events.exclude(pk=revoked and revoked.pk).exclude(status=OutboxEvent.Status.SENDING).delete()

    card = ContentType.objects.get_for_model(Client)
    ExternalRef.objects.filter(
        salon=client.salon, source__startswith=SOURCE, kind=CUSTOMER, content_type=card, object_id=client.id
    ).delete()
    LogEntry.objects.filter(content_type=card, object_id=str(client.id)).update(object_repr=" ".join(ERASED_NAME))


def _anonymise_logs(client: Client, hers: dict[str, set[int]]) -> None:
    """Il registro attività: via le righe della sua scheda, senza nome quelle di visite e incassi.

    Nelle righe legate a lei si tolgono il numero e il nome, anche se è scritto
    solo in parte («WhatsApp non inviato a Sofia»). Il nome intero si toglie da
    tutto il registro (una visita poi eliminata, «si contatta tramite»), a meno
    che in rubrica ce ne sia un'altra che si chiama così: quelle righe possono
    essere sue.
    """
    from apps.core.models import ActivityLog  # lazy

    rows = ActivityLog.objects.filter(salon=client.salon)
    rows.filter(type__startswith="client.", payload__client_id=client.id).delete()

    names = [name for name in (client.first_name, client.last_name) if name.strip()]
    texts = [text for text in (*names, client.phone) if text]
    if not texts:
        return
    others = Client.objects.filter(
        salon=client.salon, first_name__iexact=client.first_name, last_name__iexact=client.last_name
    ).exclude(pk=client.pk)
    unique = len(names) == 2 and not others.exists()
    full, partial = _whole(client.full_name), _whole(*texts)
    written = Q()
    for text in texts:
        written |= Q(summary__icontains=text)
    for row in rows.filter(written).iterator():
        payload = row.payload if isinstance(row.payload, dict) else {}
        about_her = any(ids.intersection(_ids(payload.get(key))) for key, ids in hers.items())
        if not about_her and not unique:
            continue
        summary = full.sub(" ".join(ERASED_NAME), row.summary)
        if about_her:
            summary = partial.sub(" ".join(ERASED_NAME), summary)
            if REASON_SEP in str(payload.get("reason") or ""):
                payload = {**payload, "reason": payload["reason"].split(REASON_SEP)[0]}
        if summary != row.summary or payload != row.payload:
            ActivityLog.objects.filter(pk=row.pk).update(summary=summary[:MAX_SUMMARY], payload=payload)


def _ids(value) -> list[int]:
    """Gli id di una voce del registro: uno solo, un elenco, o niente."""
    return [item for item in (value if isinstance(value, list) else [value]) if isinstance(item, int)]


def _whole(*texts: str) -> re.Pattern:
    """Uno di questi testi, come parola intera: «Sole» non deve rovinare «Solette»."""
    return re.compile(rf"(?<!\w)(?:{'|'.join(map(re.escape, texts))})(?!\w)", re.IGNORECASE)


def _empty_card(client: Client) -> None:
    """La scheda senza più nessuno dentro.

    Resta l'id del contatto su Yourang: è da lì che la sincronizzazione oraria la
    riconosce e non la riporta in rubrica (`integrations.sync._reconcile_contact`).
    Restano anche origine, lingua e la data da cui era cliente, che servono ai
    conteggi del salone e da sole non dicono di chi si parla.
    """
    client.first_name, client.last_name = ERASED_NAME
    client.phone = client.email = client.gender = client.blacklist_reason = ""
    client.birthday = client.blacklisted_at = client.blacklisted_by = client.contact_client = None
    client.birthday_year_known = True
    client.consents = default_consents()
    client.wa = client.whatsapp_reminders = client.deposit_always = False
    client.erased_at = timezone.now()
    client.save(
        update_fields=[
            "first_name", "last_name", "phone", "email", "gender", "birthday", "birthday_year_known",
            "blacklisted_at", "blacklisted_by", "blacklist_reason", "contact_client", "consents",
            "wa", "whatsapp_reminders", "deposit_always", "erased_at",
        ]
    )
    client.categories.clear()
