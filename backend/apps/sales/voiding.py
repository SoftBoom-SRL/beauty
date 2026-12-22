"""Annullamento di un passaggio cassa chiuso per sbaglio.

Un conto chiuso male (metodo sbagliato, servizio dimenticato, prezzo
sbagliato) restava per sempre nello storico, nella cassa del giorno e nei
report: non c'era modo di toglierlo né di rifarlo (Beauty Boutique, 11/2026).
Annullarlo cancella la vendita, rimette a magazzino i prodotti, toglie i punti
fedeltà accreditati e riapre le visite che chiudeva, così il conto si rifà da
capo. Nel registro attività resta tutto quello che c'era (righe e pagamenti).

Si annullano le vendite pagate in contanti, carta, bonifico o altro. Gift
card, pacchetti ed Exclusive Card emessi dal conto si annullano solo se non
sono ancora stati usati (carta intatta, sedute tutte da fare, iscrizione
ancora quella della vendita): la carta viene annullata e l'iscrizione torna
com'era. Buoni sconto, caparre e pagamenti con carta regalo lasciano tracce in
altre app (saldi, sedute, buoni consumati) che una cancellazione non
riporterebbe indietro (Beauty Boutique, 12/2026).
"""

from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from ninja.errors import HttpError

from apps.agenda.models import Appointment
from apps.core.services import log_activity

from . import visit_completed
from .models import Payment, Sale, SaleLine

_VOIDABLE_LINES = {SaleLine.LineType.SERVICE, SaleLine.LineType.PRODUCT}
_ISSUING_LINES = {
    SaleLine.LineType.GIFT_CARD, SaleLine.LineType.PACKAGE, SaleLine.LineType.MEMBERSHIP,
}
_VOIDABLE_PAYMENTS = {
    Payment.Method.CASH, Payment.Method.CARD, Payment.Method.OTHER, Payment.Method.TRANSFER,
}


def _card_changed(card, expected_value: Decimal | None = None) -> str:
    """Che cosa è successo alla carta dopo che la vendita l'ha emessa; "" se è intatta.

    È intatta anche quella che qualcuno ha già annullato senza che fosse mai
    stata usata. La carta intestata alla cliente sbagliata si annulla da
    Promozioni, che per il rimborso manda in cassa; e la cassa rispondeva «è già
    stata usata o ricaricata», per una carta che non aveva mai pagato niente. La
    stessa frase usciva per il bonus della carta VIP (03-13 della revisione del
    22/12/2026): ora il motivo è quello vero.
    """
    from apps.marketing.models import GiftCard  # lazy

    if card.redeemed_in_payments.exists():
        return "è già stata usata"
    if card.sold_in_lines.count() > 1:
        return "è stata anche ricaricata"
    if card.adjustments.exists():
        return "ha ricevuto il bonus della carta VIP o una modifica del saldo"
    if expected_value is not None and card.initial_value != expected_value:
        return "c'era già, e il conto l'ha ricaricata"
    if card.status == GiftCard.Status.CANCELLED:
        return ""
    if (
        card.status != GiftCard.Status.ACTIVE
        or card.balance != card.initial_value
        or card.sessions_left != card.sessions_total
    ):
        return "non è più com'era quando è stata venduta"
    return ""


def _membership_undo(sale: Sale, *, lock: bool = False):
    """Cosa fare dell'iscrizione Exclusive Card emessa da `sale`: `(piano, "")`
    oppure `(None, motivo)`. Il piano è `("delete", m)` o `("restore", m, scadenza)`.

    L'iscrizione cambia a ogni rinnovo e non porta il riferimento alla vendita:
    si annulla solo se l'ultima operazione registrata è questa (stessa scadenza),
    se no si toglierebbe un anno a una scadenza che nel frattempo è cambiata.

    `lock`: tiene ferma la riga dell'iscrizione, e lo chiede solo chi sta per
    cambiarla (`_undo_issued`, dentro la transazione dell'annullo). Il lock era
    sempre acceso, ma questa funzione serve anche al dettaglio della vendita
    (`void_blocker`), che si legge fuori da una transazione: su PostgreSQL ogni
    vendita di un'Exclusive Card rispondeva 500, e il pulsante per annullarla
    sta proprio lì (03-01 della revisione del 22/12/2026).
    """
    from apps.core.models import ActivityLog  # lazy
    from apps.marketing.exclusive import add_year  # lazy
    from apps.marketing.models import ExclusiveMembership  # lazy

    blocked = "L'Exclusive Card di questo conto è stata modificata dopo: non si può annullare da qui"
    members = ExclusiveMembership.objects.filter(salon=sale.salon, client_id=sale.client_id)
    member = (members.select_for_update() if lock else members).first()
    if member is None or sale.client_id is None:
        return None, blocked
    # Un rinnovo successivo ha già spostato la scadenza: si annulla prima quello.
    later = Sale.objects.filter(
        salon=sale.salon, client_id=sale.client_id, id__gt=sale.id,
        lines__line_type=SaleLine.LineType.MEMBERSHIP,
    )
    if later.exists():
        return None, blocked
    logs = ActivityLog.objects.filter(
        salon=sale.salon, type__in=["exclusive.subscribed", "exclusive.renewed"]
    ).order_by("-id")
    last = next((entry for entry in logs[:200] if entry.payload.get("client_id") == sale.client_id), None)
    if last is None or abs((last.created_at - sale.created_at).total_seconds()) > 120:
        return None, blocked
    if last.payload.get("expires_on") != member.expires_on.isoformat():
        return None, blocked
    if not last.payload.get("renewal"):
        # Prima iscrizione: si toglie. Un ritorno dopo la scadenza ha perso la data vecchia.
        return (("delete", member), "") if member.renewals == 0 else (None, blocked)
    try:
        previous = member.expires_on.replace(year=member.expires_on.year - 1)
    except ValueError:  # scadenza al 29 febbraio: l'anno prima non si ricostruisce
        return None, blocked
    if add_year(previous) != member.expires_on or member.renewals < 1:
        return None, blocked
    return ("restore", member, previous), ""


def _issued_blocker(sale: Sale) -> str:
    """Perché le carte o l'iscrizione emesse dal conto non si possono annullare."""
    for line in sale.lines.all():
        if line.line_type == SaleLine.LineType.GIFT_CARD:
            card = line.gift_card
            # Una ricarica della carta VIP (o con bonus) non è una carta nata da qui.
            changed = "non c'è più" if card is None else _card_changed(card, line.amount)
            if changed:
                return f"Una gift card di questo conto {changed}: non si può annullare da qui"
        elif line.line_type == SaleLine.LineType.PACKAGE:
            cards = list(line.package_credits.all())
            if not cards or any(_card_changed(card) for card in cards):
                return "Una seduta del pacchetto di questo conto è già stata usata: non si può annullare da qui"
        elif line.line_type == SaleLine.LineType.MEMBERSHIP:
            plan, reason = _membership_undo(sale)
            if plan is None:
                return reason
    return ""


# La vendita nata da un ordine del negozio online si annulla dal negozio: lì
# parte anche il rimborso sulla carta della cliente. Annullata dalla cassa,
# spariva la vendita e tornava la merce a magazzino, ma l'ordine restava
# «pagato» e i soldi alla cliente non tornavano.
SHOP_ORDER_BLOCKER = (
    "È un ordine del negozio online: si annulla dal Negozio online, che rimborsa anche la cliente"
)


def _from_shop_order(sale: Sale) -> bool:
    from apps.shop.models import ShopOrder  # lazy: il negozio è un'app a parte

    return ShopOrder.objects.filter(sale_id=sale.id).exists()


def _refunded_blocker(sale: Sale) -> str:
    """Il motivo per una vendita già rimborsata in un giorno successivo; "" se non lo è.

    Il rimborso è già uscito dalla cassa del suo giorno (`SaleRefund`): annullando
    anche la vendita l'incasso sparirebbe una seconda volta. E per un ordine
    online rimborsato lo Storico diceva «si annulla dal Negozio online», come se
    il rimborso alla cliente fosse ancora da fare.
    """
    refunds = list(sale.refunds.order_by("created_at", "id"))
    # Restituita solo in parte: il resto è ancora da rimborsare, dal negozio.
    if not refunds or sum(r.amount for r in refunds) < sale.total:
        return ""
    day = timezone.localtime(refunds[-1].created_at).strftime("%d/%m/%Y")
    return f"Già rimborsata il {day}: non c'è più niente da annullare"


def void_blocker(sale: Sale) -> str:
    """Perché la vendita non si può annullare dalla cassa; "" se si può."""
    refunded = _refunded_blocker(sale)
    if refunded:
        return refunded
    if _from_shop_order(sale):
        return SHOP_ORDER_BLOCKER
    return content_blocker(sale)


def content_blocker(sale: Sale) -> str:
    """Perché il CONTENUTO della vendita non si può annullare (caparra, buono,
    gift card usate…), a prescindere da chi la annulla; "" se si può.

    Il negozio online la usa prima di rimborsare un ordine: se la vendita non
    si potrà annullare, il rimborso non deve nemmeno partire.
    """
    if sale.deposit_appointment_id is not None:
        return "È la caparra di un appuntamento: si gestisce dall'appuntamento"
    if sale.kind == Sale.Kind.POS and sale.appointment_id is not None:
        return "È l'addebito di un no-show: non si annulla dalla cassa"
    if sale.deposit_deducted > 0:
        return "Il conto ha detratto una caparra: non si può annullare da qui"
    if sale.coupon_discount > 0 or sale.coupons.exists():
        return "Il conto ha usato un buono sconto: non si può annullare da qui"
    if any(line.line_type not in _VOIDABLE_LINES | _ISSUING_LINES for line in sale.lines.all()):
        return "Il conto contiene righe che non si possono annullare da qui"
    if any(p.method not in _VOIDABLE_PAYMENTS for p in sale.payments.all()):
        return "Il conto è stato pagato con una gift card: non si può annullare da qui"
    return _issued_blocker(sale)


def _undo_issued(sale: Sale, actor) -> None:
    """Annulla le carte (e l'iscrizione) emesse dal conto: `void_blocker` ha già
    verificato che siano intatte. Quelle annullate a mano prima restano com'erano."""
    from apps.marketing.gift_cards import cancel_gift_card  # lazy
    from apps.marketing.models import GiftCard  # lazy

    reason = f"Annullamento vendita #{sale.id}"

    def cancel(card):
        if card.status != GiftCard.Status.CANCELLED:
            cancel_gift_card(sale.salon, card, reason=reason, actor=actor)

    for line in sale.lines.all():
        if line.line_type == SaleLine.LineType.GIFT_CARD and line.gift_card is not None:
            cancel(line.gift_card)
        elif line.line_type == SaleLine.LineType.PACKAGE:
            for card in line.package_credits.all():
                cancel(card)
        elif line.line_type == SaleLine.LineType.MEMBERSHIP:
            plan, reason_against = _membership_undo(sale, lock=True)
            if plan is None:  # rinnovata mentre si annullava: non si tocca niente
                raise HttpError(422, reason_against)
            if plan[0] == "delete":
                plan[1].delete()
            else:
                member = plan[1]
                member.expires_on = plan[2]
                member.renewals -= 1
                member.save(update_fields=["expires_on", "renewals", "updated_at"])
            log_activity(
                sale.salon, "exclusive.voided", f"Exclusive Card annullata con la vendita #{sale.id}",
                actor=actor, location=sale.location_id, payload={"sale_id": sale.id, "client_id": sale.client_id},
            )


def _restock(sale: Sale, actor, reason: str = "") -> None:
    """Rimette a magazzino quello che la vendita aveva scaricato, movimento per movimento.

    `reason` è il motivo del movimento (di serie «Annullamento vendita #id»;
    il rimborso di un giorno successivo, `refunds.py`, scrive il suo)."""
    from apps.inventory.models import StockMovement  # lazy
    from apps.inventory.services import apply_movement  # lazy

    # In ordine di prodotto, come la vendita (`deduct_stock_for_sale`) e
    # l'accensione delle giacenze per sede: nell'ordine di serie dei movimenti
    # (dal più recente) l'annullo o il rimborso di una tinta e una lacca
    # bloccava prima la lacca, mentre una vendita al banco delle stesse due
    # teneva la tinta e aspettava la lacca: deadlock su PostgreSQL, un 500.
    sold = (
        sale.stock_movements.filter(kind=StockMovement.Kind.SALE)
        .select_related("product")
        .order_by("product_id", "id")
    )
    for movement in sold:
        if movement.qty >= 0:
            continue
        apply_movement(
            movement.product,
            # Nella sede da cui era uscita (giacenze per sede; senza, non conta).
            location=movement.location,
            kind=StockMovement.Kind.ADJUSTMENT,
            qty=-movement.qty,
            reason=reason or f"Annullamento vendita #{sale.id}",
            author=actor,
        )


def _reopen(visit: Appointment, sale: Sale, actor) -> bool:
    """La visita torna da incassare: anche quella tolta dall'agenda torna
    visibile, se no non si potrebbe più rifare il conto. Ritorna vero se intanto
    il suo posto l'ha preso un'altra cliente: la visita torna lo stesso, segnata
    come forzata, e chi annulla lo legge (prima se ne accorgeva chi trovava due
    clienti alle 10 con Giulia: 01-07 della revisione del 22/12/2026).

    Torna «in corso» quella di oggi o di ieri. Quella che deve ancora cominciare
    (la cliente aveva pagato oggi la visita di venerdì) torna «confermata»: «in
    corso» con tre giorni di anticipo non riceveva più il promemoria (03-16
    della revisione del 22/12/2026)."""
    from apps.agenda.services.occupancy import place_taken  # lazy

    overlaps = visit.removed_from_agenda_at is not None and place_taken(visit)
    ahead = visit.start > timezone.now()
    visit.status = Appointment.Status.CONFIRMED if ahead else Appointment.Status.IN_PROGRESS
    visit.paid_in_sale = None
    visit.removed_from_agenda_at = None
    visit.forced = visit.forced or overlaps
    visit.save(update_fields=["status", "paid_in_sale", "removed_from_agenda_at", "forced", "updated_at"])
    log_activity(
        visit.salon,
        "appointment.reopened",
        f"Visita di {visit.client.full_name} riaperta: incasso annullato",
        actor=actor,
        location=visit.location_id,
        payload={
            "appointment_id": visit.id, "status": visit.status, "voided_sale_id": sale.id, "overlaps": overlaps,
        },
    )
    return overlaps


def void_sale(salon, sale_id: int, *, actor=None, from_shop: bool = False) -> dict:
    """Annulla (cancella) la vendita `sale_id` del salone e ritorna cosa ha riaperto.

    404 se non c'è; 422 con il motivo se non è annullabile (`void_blocker`).
    `from_shop`: la chiama il negozio online mentre rimborsa l'ordine della
    vendita, quindi vale solo `content_blocker` (dalla cassa no, vedi
    `SHOP_ORDER_BLOCKER`).
    """
    from apps.agenda.services.locking import lock_salon  # lazy
    from apps.marketing.loyalty import reverse_loyalty  # lazy

    with transaction.atomic():
        # Lo stesso ordine del check-out: prima il salone, poi le righe.
        lock_salon(salon)
        # `of=("self",)`: si blocca solo la riga della vendita. Il cliente può
        # mancare (LEFT OUTER JOIN) e PostgreSQL rifiuta FOR UPDATE sul lato
        # vuoto di un join esterno: senza, l'annullo rispondeva 500.
        sale = (
            Sale.objects.select_for_update(of=("self",))
            .select_related("client")
            .filter(pk=sale_id, salon=salon)
            .first()
        )
        if sale is None:
            raise HttpError(404, "Vendita non trovata")
        reason = content_blocker(sale) if from_shop else void_blocker(sale)
        if reason:
            raise HttpError(422, reason)

        visits = list(
            Appointment.objects.select_for_update(of=("self",))
            .select_related("client", "salon")
            .filter(salon=salon)
            .filter(pk__in=[sale.appointment_id] if sale.appointment_id else [])
        ) + list(
            Appointment.objects.select_for_update(of=("self",))
            .select_related("client", "salon")
            .filter(salon=salon, paid_in_sale=sale)
        )
        lines = list(sale.lines.select_related("service", "product", "operator"))
        payments = list(sale.payments.all())

        _restock(sale, actor)
        _undo_issued(sale, actor)
        reverse_loyalty(sale)
        overlapping = [visit.id for visit in visits if _reopen(visit, sale, actor)]
        visit_completed.withdraw(salon, visits)

        client_label = f" — {sale.client.full_name}" if sale.client else ""
        log_activity(
            salon,
            "sale.voided",
            f"Vendita #{sale.id} annullata € {sale.total}{client_label}",
            actor=actor,
            location=sale.location_id,
            payload={
                "sale_id": sale.id,
                "kind": sale.kind,
                "total": str(sale.total),
                "created_at": sale.created_at.isoformat(),
                "receipt_issued": sale.receipt_issued,
                "client_id": sale.client_id,
                "appointment_ids": [v.id for v in visits],
                "lines": [
                    {
                        "line_type": line.line_type,
                        "name": (line.service.name_it if line.service else "")
                        or (line.product.name if line.product else ""),
                        "operator": line.operator.full_name if line.operator else "",
                        "qty": line.qty,
                        "unit_price": str(line.unit_price),
                        "discount_pct": line.discount_pct,
                        "is_gift": line.is_gift,
                        "amount": str(line.amount),
                    }
                    for line in lines
                ],
                "payments": [
                    {"method": p.method, "amount": str(p.amount), "at": p.created_at.isoformat()}
                    for p in payments
                ],
                "written_off": str(sale.written_off),
                "amount_due": str(sale.amount_due),
            },
        )
        voided_total = Decimal(sale.total)
        sale.delete()
    return {
        "sale_id": sale_id,
        "total": voided_total,
        "reopened_appointment_ids": [v.id for v in visits],
        "overlapping_appointment_ids": overlapping,
    }
