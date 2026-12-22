"""Endpoint marketing: coupon, gift card, programmi fedeltà, comunicazioni, app cliente.

Qui c'è solo il lato HTTP: permessi, lettura delle righe del salone
(`salon_get`, che i test patchano in questo modulo), transazioni e lock delle
modifiche, forma della risposta. Le regole stanno nei moduli per argomento:
codes.py, coupons.py, gift_cards.py, loyalty.py, communications.py,
consent.py e wallet.py.
"""

from decimal import Decimal
from typing import Optional

from django.db import transaction
from django.db.models import Count, Q
from ninja import Router
from ninja.errors import HttpError
from ninja.pagination import LimitOffsetPagination, paginate

from apps.catalog.models import Service
from apps.clients.models import Client
from apps.clients.search import words_filter
from apps.core.once import record_once
from apps.core.services import log_activity
from apps.sales.models import Sale
from common import ratelimit
from common.auth import client_auth, staff_auth
from common.money import CENT
from common.permissions import requested_location, require_scope, writing_location
from common.schemas import OkOut
from common.utils import salon_get

from . import exclusive, wallet
from .codes import COUPON_CODE_LENGTH, codes_hidden, mark_expired_if_past, status_q, unique_code
from .communications import (
    already_sent,
    cancel_pending_send,
    check_audience_type,
    count_recipients,
    edit_communication,
    send_communication,
    settle_due_communications,
)
from .consent import record_marketing_consent
from .coupons import consume_coupon, validate_coupon_value, validate_max_uses
from .gift_cards import (
    CLIENT_GIFT_CARD_MAX,
    CLIENT_GIFT_CARD_MIN,
    CLIENT_GIFT_CARD_PER_DAY,
    adjust_gift_card,
    cancel_gift_card,
    cash_gift_card,
    create_gift_card,
    gift_card_kpis,
    gift_card_movements,
    sell_gift_card,
    top_up_gift_card,
)
from .loyalty import apply_program_data
from .models import Communication, Coupon, GiftCard, LoyaltyAccount, LoyaltyProgram
from .schemas import (
    CancelGiftCardIn,
    ClientGiftCardIn,
    CommunicationAudienceIn,
    CommunicationIn,
    CommunicationOut,
    CommunicationRecipientsOut,
    CommunicationSendIn,
    CommunicationSentOut,
    CouponIn,
    CouponOut,
    CouponRedeemIn,
    ExclusiveMembershipOut,
    ExclusiveQuoteOut,
    ExclusiveSubscribeIn,
    GiftCardAdjustIn,
    GiftCardIn,
    GiftCardListOut,
    GiftCardMovementOut,
    GiftCardOut,
    LoyaltyAccountOut,
    LoyaltyEnrollIn,
    LoyaltyProgramIn,
    LoyaltyProgramOut,
    MarketingConsentIn,
    MarkPaidIn,
    TopUpIn,
    WalletOut,
)

router = Router(tags=["marketing"])


def _get_client(ctx, client_id):
    return salon_get(Client, ctx, client_id)


# ---- Coupon ------------------------------------------------------------------


@router.get("/coupons", auth=staff_auth, response=list[CouponOut])
@paginate(LimitOffsetPagination)
def list_coupons(
    request,
    origin: str = "",
    status: str = "",
    q: str = "",
    client_id: Optional[int] = None,
):
    ctx = request.auth
    qs = Coupon.objects.filter(salon=ctx.salon).select_related("client")
    if origin:
        qs = qs.filter(origin=origin)
    if status:
        qs = qs.filter(status_q(Coupon, status))
    if q:
        fields = ["client__first_name", "client__last_name"]
        # A chi vede i codici mascherati la ricerca per codice direbbe comunque
        # se un pezzo di codice esiste: carattere dopo carattere lo ricostruisce.
        if not codes_hidden(ctx):
            fields.append("code")
        qs = qs.filter(words_filter(q, *fields))
    if client_id:
        qs = qs.filter(client_id=client_id)
    # `id` come spareggio: le pagine restano stabili anche a parità di data.
    return qs.order_by("-created_at", "-id")


@router.post("/coupons", auth=staff_auth, response=CouponOut)
def create_coupon(request, data: CouponIn):
    ctx = request.auth
    require_scope(ctx, "marketing")
    if data.kind not in Coupon.Kind.values:
        raise HttpError(422, "Tipo coupon non valido")
    value = validate_coupon_value(data.kind, data.value)
    max_uses = validate_max_uses(data.max_uses)
    client = _get_client(ctx, data.client_id) if data.client_id else None
    coupon = Coupon.objects.create(
        salon=ctx.salon,
        client=client,
        code=unique_code(Coupon, ctx.salon, COUPON_CODE_LENGTH),
        kind=data.kind,
        value=value,
        origin=Coupon.Origin.MANUAL,
        expires_at=data.expires_at,
        max_uses=max_uses,
    )
    log_activity(
        ctx.salon,
        "coupon.created",
        f"Coupon {coupon.code} ({coupon.get_kind_display()} {coupon.value})",
        actor=ctx.user,
        payload={"coupon_id": coupon.id, "code": coupon.code},
    )
    return coupon


@router.put("/coupons/{int:coupon_id}", auth=staff_auth, response=CouponOut)
def update_coupon(request, coupon_id: int, data: CouponIn):
    ctx = request.auth
    require_scope(ctx, "marketing")
    coupon = salon_get(Coupon, ctx, coupon_id)
    if coupon.status != Coupon.Status.ACTIVE:
        raise HttpError(422, "Solo i coupon attivi sono modificabili")
    if data.kind not in Coupon.Kind.values:
        raise HttpError(422, "Tipo coupon non valido")
    value = validate_coupon_value(data.kind, data.value)
    max_uses = validate_max_uses(data.max_uses, coupon.uses)
    client = _get_client(ctx, data.client_id) if data.client_id else None
    # UPDATE condizionato a status='active', solo sui campi della maschera. Il
    # save() completo della copia letta a inizio richiesta riscriveva anche
    # status e vendita: se nel frattempo la cassa aveva consumato il buono
    # (mark_coupon_redeemed), tornava «attivo» e senza vendita — scontrino
    # scontato e buono di nuovo spendibile.
    # Condizionato anche agli utilizzi letti: uno arrivato dalla cassa nel
    # frattempo può aver superato il limite nuovo.
    updated = Coupon.objects.filter(
        pk=coupon.pk, salon=ctx.salon, status=Coupon.Status.ACTIVE, uses=coupon.uses
    ).update(client=client, kind=data.kind, value=value, expires_at=data.expires_at, max_uses=max_uses)
    if not updated:
        raise HttpError(422, "Coupon appena utilizzato o scaduto: non è più modificabile")
    coupon.refresh_from_db()
    log_activity(
        ctx.salon,
        "coupon.updated",
        f"Coupon {coupon.code} aggiornato",
        actor=ctx.user,
        payload={"coupon_id": coupon.id},
    )
    return coupon


@router.delete("/coupons/{int:coupon_id}", auth=staff_auth, response=OkOut)
def delete_coupon(request, coupon_id: int):
    ctx = request.auth
    require_scope(ctx, "marketing")
    coupon = salon_get(Coupon, ctx, coupon_id)
    log_activity(
        ctx.salon,
        "coupon.deleted",
        f"Coupon {coupon.code} eliminato",
        actor=ctx.user,
        payload={"coupon_id": coupon.id, "code": coupon.code},
    )
    coupon.delete()
    return OkOut()


@router.post("/coupons/{int:coupon_id}/redeem", auth=staff_auth, response=CouponOut)
def redeem_coupon(request, coupon_id: int, data: CouponRedeemIn):
    ctx = request.auth
    require_scope(ctx, "marketing")
    coupon = salon_get(Coupon, ctx, coupon_id)
    if coupon.status != Coupon.Status.ACTIVE:
        raise HttpError(422, "Coupon non più valido")
    if mark_expired_if_past(coupon):
        raise HttpError(422, "Coupon scaduto")
    sale = None
    if data.sale_id:
        sale = salon_get(Sale, ctx, data.sale_id)
        # Un buono intestato si lega solo a una vendita della sua cliente, con
        # la regola e il messaggio della cassa (`validate_coupon`): prima
        # passava la vendita di chiunque, e il buono di Maria risultava usato
        # nella vendita di Anna, o in una vendita senza cliente.
        if coupon.client_id and sale.client_id != coupon.client_id:
            raise HttpError(422, "Coupon riservato a un altro cliente: intestalo alla vendita")
    # Il consumo è una sola UPDATE filtrata su status='active': è il database a
    # decidere chi arriva primo. Con il leggi-poi-scrivi di prima, due banchi che
    # battevano lo stesso codice nello stesso istante lo trovavano attivo
    # entrambi e lo scalavano due volte.
    # Un utilizzo: un buono a più utilizzi resta attivo finché ne ha.
    updated = consume_coupon(ctx.salon, coupon.pk, sale)
    if not updated:
        raise HttpError(422, "Coupon non più valido")
    coupon.refresh_from_db()
    log_activity(
        ctx.salon,
        "coupon.redeemed",
        f"Coupon {coupon.code} utilizzato",
        actor=ctx.user,
        location=sale.location_id if sale else None,
        payload={"coupon_id": coupon.id, "sale_id": data.sale_id},
    )
    return coupon


# ---- Gift card ---------------------------------------------------------------


@router.get("/gift-cards", auth=staff_auth, response=GiftCardListOut)
def list_gift_cards(
    request,
    status: str = "",
    payment_status: str = "",
    q: str = "",
    client_id: Optional[int] = None,
    kind: str = "",
    limit: int = 200,
    offset: int = 0,
):
    """Gift card del salone con i KPI sulle carte filtrate.

    `kind` (gift | prepaid | package) separa i regali dai trattamenti già pagati
    e dalle sedute dei pacchetti; `q` cerca anche per trattamento e pacchetto.
    """
    # select_related anche su gift_service e package: la riga «carta a
    # trattamento» mostra il nome del servizio (e del pacchetto), e senza
    # questo ogni carta dell'elenco costava una query in più.
    ctx = request.auth
    qs = GiftCard.objects.filter(salon=ctx.salon).select_related(
        "buyer_client", "gift_service", "package"
    )
    if status:
        qs = qs.filter(status_q(GiftCard, status))
    if payment_status:
        qs = qs.filter(payment_status=payment_status)
    if kind:
        qs = qs.filter(kind=kind)
    if q:
        fields = [
            "recipient_name", "buyer_client__first_name", "buyer_client__last_name",
            "gift_service__name_it", "package__name",
        ]
        # Codici mascherati: niente ricerca per pezzi di codice (vedi list_coupons).
        if not codes_hidden(ctx):
            fields.append("code")
        qs = qs.filter(words_filter(q, *fields))
    if client_id:
        # il cliente può comparire come acquirente e/o destinatario della carta
        qs = qs.filter(Q(buyer_client_id=client_id) | Q(recipient_client_id=client_id))
    kpi = gift_card_kpis(qs)
    # Elenco paginato: i KPI restano calcolati su TUTTE le carte filtrate, ma
    # la risposta non trascina più migliaia di righe in un colpo solo.
    total = qs.count()
    limit = max(1, min(limit, 500))
    offset = max(0, offset)
    items = list(qs.order_by("-created_at", "-id")[offset : offset + limit])
    return {"kpi": kpi, "total": total, "items": items}


@router.post("/gift-cards", auth=staff_auth, response=GiftCardOut)
def create_gift_card_staff(request, data: GiftCardIn):
    """Vende una gift card dallo staff (pagata subito, da pagare o credito importato).

    Una carta a importo pagata per una cliente che ha già la sua carta a
    importo attiva (la «carta VIP») non ne crea una seconda: il credito si
    somma a quella, come una ricarica, e la risposta è quella carta.
    """
    ctx = request.auth
    # «Pagata ora» è un incasso: crea vendita e pagamento, quindi lo decide la
    # cassa (`sales`), non il marketing. Il Front desk non poteva vendere una
    # carta intestata alla destinataria (il POS crea solo carte con un nome
    # scritto a mano), e un ruolo solo-marketing registrava incassi senza poter
    # vedere la cassa. Una carta che nasce da pagare resta del marketing.
    # Importare un credito crea saldo spendibile: è della cassa come un incasso.
    require_scope(ctx, "sales" if data.paid or data.imported else "marketing")
    buyer = _get_client(ctx, data.buyer_client_id) if data.buyer_client_id else None
    # Gift card trattamento: il valore è (autoritativamente) il prezzo del servizio
    # per le sedute, e `sell_gift_card` ignora l'eventuale `value` inviato.
    # gift_service_id None => carta monetaria.
    gift_service = salon_get(Service, ctx, data.gift_service_id) if data.gift_service_id else None
    recipient = _get_client(ctx, data.recipient_client_id) if data.recipient_client_id else None
    # Da pagare o importata non è un incasso: la sede non serve, e chi ne vede
    # due non deve sceglierne una.
    location = _cashing_location(ctx, data.location_id) if data.paid else requested_location(ctx, data.location_id)

    def sell():
        return sell_gift_card(
            ctx.salon,
            data.value,
            gift_service=gift_service,
            buyer=buyer,
            recipient=recipient,
            recipient_name=data.recipient_name,
            paid=data.paid,
            paid_method=data.paid_method,
            delivery_date=data.delivery_date,
            expires_at=data.expires_at,
            actor=ctx.user,
            kind=data.kind,
            sessions=data.sessions,
            imported=data.imported,
            location=location,
        )

    return record_once(ctx.salon, "gift_card", data, sell, find=_card_finder(ctx))


def _cashing_location(ctx, location_id):
    """La sede che incassa una carta: per chi ne vede solo alcune, una delle sue (`writing_location`)."""
    return writing_location(ctx, location_id, "Scegli la sede che incassa")


def _card_finder(ctx):
    """Per `record_once`: ritrova la carta venduta o ricaricata."""
    return lambda card_id: GiftCard.objects.filter(salon=ctx.salon, pk=card_id).first()


@router.post("/gift-cards/{int:card_id}/top-up", auth=staff_auth, response=GiftCardOut)
def top_up_gift_card_staff(request, card_id: int, data: TopUpIn):
    """Ricarica di una carta a importo (la «carta VIP»): incasso in cassa."""
    ctx = request.auth
    require_scope(ctx, "sales")
    card = salon_get(GiftCard, ctx, card_id)
    location = _cashing_location(ctx, data.location_id)
    return record_once(
        ctx.salon, f"top_up:{card_id}", data,
        lambda: top_up_gift_card(
            ctx.salon, card, data.amount, method=data.method, actor=ctx.user, receipt_issued=data.receipt_issued,
            location=location,
        ),
        find=_card_finder(ctx),
    )


@router.post("/gift-cards/{int:card_id}/adjust", auth=staff_auth, response=GiftCardOut)
def adjust_gift_card_staff(request, card_id: int, data: GiftCardAdjustIn):
    """Modifica manuale del saldo di una carta a importo (la «carta VIP»), senza incasso.

    `amount` sposta il saldo (+50, −20) oppure `new_balance` lo fissa; `note`
    (il motivo) è obbligatoria. Nessuna vendita né pagamento: la cassa non
    cambia. Il movimento compare in GET /gift-cards/{id}/movements.
    """
    ctx = request.auth
    # Il saldo è credito già pagato: lo tocca chi tocca la cassa, come la ricarica.
    require_scope(ctx, "sales")
    card = salon_get(GiftCard, ctx, card_id)
    return adjust_gift_card(
        ctx.salon, card, note=data.note, delta=data.amount, new_balance=data.new_balance, actor=ctx.user
    )


@router.get("/gift-cards/{int:card_id}/movements", auth=staff_auth, response=list[GiftCardMovementOut])
def gift_card_movements_staff(request, card_id: int):
    """Storico dei movimenti della carta, dal più vecchio: emissione o carichi in
    cassa, utilizzi, modifiche manuali del saldo (con il motivo), annullamento."""
    ctx = request.auth
    card = salon_get(GiftCard, ctx, card_id)
    return gift_card_movements(card)


@router.post("/gift-cards/{int:card_id}/mark-paid", auth=staff_auth, response=GiftCardOut)
def mark_gift_card_paid(request, card_id: int, data: MarkPaidIn):
    """Incassa al banco una carta «da pagare», comprata dall'app o venduta senza incasso."""
    ctx = request.auth
    # Incassare è della cassa (vedi create_gift_card_staff): la carta comprata
    # dall'app la paga la cliente al banco, dove c'è chi ha `sales`.
    require_scope(ctx, "sales")
    card = salon_get(GiftCard, ctx, card_id)
    return cash_gift_card(
        ctx.salon, card, method=data.method, actor=ctx.user, location=_cashing_location(ctx, data.location_id)
    )


@router.post("/gift-cards/{int:card_id}/cancel", auth=staff_auth, response=GiftCardOut)
def cancel_gift_card_staff(request, card_id: int, data: CancelGiftCardIn):
    """Annulla una gift card creata per errore.

    La carta resta nell'elenco con stato `cancelled`, saldo e sedute a zero, e
    non si può più usare, ricaricare o incassare. `reason` resta sulla carta
    (`cancel_reason`) e nel registro attività insieme al saldo che aveva. Non
    rimborsa niente: se era stata pagata, il rimborso si fa dalla cassa.
    """
    ctx = request.auth
    card = salon_get(GiftCard, ctx, card_id)
    # Togliere un credito già pagato è della cassa, come crearlo pagato o
    # ricaricarlo; una carta ancora da pagare resta del marketing.
    require_scope(ctx, "sales" if card.payment_status == GiftCard.PaymentStatus.PAID else "marketing")
    return cancel_gift_card(ctx.salon, card, reason=data.reason, actor=ctx.user)


# ---- Programmi fedeltà -------------------------------------------------------


# ---- Exclusive Card -------------------------------------------------------------


@router.get("/exclusive-cards", auth=staff_auth, response=list[ExclusiveMembershipOut])
def list_exclusive_cards(
    request, status: Optional[str] = None, days: Optional[int] = None, client_id: Optional[int] = None
):
    """Iscritte alla Exclusive Card, per scadenza.

    `status`: `active`, `expiring` (attive che scadono entro `days` giorni, 30
    se manca) o `expired`; senza, tutte. `client_id` per una cliente sola.
    """
    return exclusive.members(request.auth.salon, status=status, days=days, client_id=client_id)


@router.get("/exclusive-cards/client/{int:client_id}", auth=staff_auth, response=ExclusiveQuoteOut)
def exclusive_card_of_client(request, client_id: int):
    """L'iscrizione della cliente (null se non c'è) e quanto pagherebbe adesso
    per iscriversi o rinnovare, con la nuova scadenza."""
    ctx = request.auth
    client = _get_client(ctx, client_id)
    current = exclusive.membership_of(ctx.salon, client)
    return {
        **exclusive.quote_for(ctx.salon, client),
        "membership": exclusive.membership_out(current) if current else None,
    }


@router.post("/exclusive-cards/client/{int:client_id}/subscribe", auth=staff_auth, response=ExclusiveMembershipOut)
def subscribe_exclusive_card(request, client_id: int, data: ExclusiveSubscribeIn):
    """Iscrive la cliente alla Exclusive Card o la rinnova, e incassa la quota.

    Iscrizione attiva: rinnovo anticipato al prezzo di rinnovo, un anno in più
    dalla scadenza attuale. Nuova o scaduta: prezzo pieno, un anno da oggi. La
    quota entra in cassa come vendita al banco.
    """
    ctx = request.auth
    require_scope(ctx, "sales")
    client = _get_client(ctx, client_id)
    location = _cashing_location(ctx, data.location_id)
    membership = record_once(
        ctx.salon, f"exclusive:{client_id}", data,
        lambda: exclusive.subscribe(
            ctx.salon, client, method=data.method, actor=ctx.user, receipt_issued=data.receipt_issued,
            location=location, seen_amount=data.amount, seen_expires_on=data.expires_on,
        ),
        find=lambda _id: exclusive.membership_of(ctx.salon, client),
    )
    return exclusive.membership_out(membership)


@router.get("/loyalty-programs", auth=staff_auth, response=list[LoyaltyProgramOut])
def list_loyalty_programs(request, active: bool | None = None):
    # Il conteggio degli iscritti arriva con la stessa query: risolto da
    # LoyaltyProgramOut come attributo annotato, non più con un COUNT per riga.
    qs = LoyaltyProgram.objects.filter(salon=request.auth.salon).annotate(
        accounts_count=Count("accounts")
    )
    if active is not None:
        qs = qs.filter(active=active)
    return qs


@router.post("/loyalty-programs", auth=staff_auth, response=LoyaltyProgramOut)
def create_loyalty_program(request, data: LoyaltyProgramIn):
    ctx = request.auth
    require_scope(ctx, "marketing")
    program = apply_program_data(LoyaltyProgram(salon=ctx.salon), ctx, data)
    log_activity(
        ctx.salon,
        "loyalty_program.created",
        f"Programma fedeltà «{program.name}»",
        actor=ctx.user,
        payload={"program_id": program.id},
    )
    return program


@router.put("/loyalty-programs/{int:program_id}", auth=staff_auth, response=LoyaltyProgramOut)
def update_loyalty_program(request, program_id: int, data: LoyaltyProgramIn):
    ctx = request.auth
    require_scope(ctx, "marketing")
    program = apply_program_data(salon_get(LoyaltyProgram, ctx, program_id), ctx, data)
    log_activity(
        ctx.salon,
        "loyalty_program.updated",
        f"Programma fedeltà «{program.name}» aggiornato",
        actor=ctx.user,
        payload={"program_id": program.id},
    )
    return program


@router.delete("/loyalty-programs/{int:program_id}", auth=staff_auth, response=OkOut)
def delete_loyalty_program(request, program_id: int):
    """Disattivazione (soft): i saldi punti dei clienti restano consultabili."""
    ctx = request.auth
    require_scope(ctx, "marketing")
    program = salon_get(LoyaltyProgram, ctx, program_id)
    program.active = False
    program.save(update_fields=["active"])
    log_activity(
        ctx.salon,
        "loyalty_program.deleted",
        f"Programma fedeltà «{program.name}» disattivato",
        actor=ctx.user,
        payload={"program_id": program.id},
    )
    return OkOut()


@router.get(
    "/loyalty-programs/{program_id}/accounts",
    auth=staff_auth,
    response=list[LoyaltyAccountOut],
)
@paginate(LimitOffsetPagination)
def list_loyalty_accounts(request, program_id: int, client_id: Optional[int] = None):
    """Conti fedeltà del programma; con `client_id` solo quello di una cliente.

    Senza il filtro la scheda di una cliente si trovava solo scorrendo le
    pagine: con qualche migliaio di iscritte la dashboard doveva scaricarle
    tutte per mostrare i punti di una sola persona.
    """
    program = salon_get(LoyaltyProgram, request.auth, program_id)
    # `id` come spareggio: con migliaia di iscritte a pari punti (i timbri
    # vanno da 0 a 9) PostgreSQL non garantisce lo stesso ordine fra una
    # pagina e l'altra, e una cliente poteva non cadere in nessuna pagina —
    # «Non ancora iscritta» per chi era a un timbro dal premio.
    qs = program.accounts.select_related("client").order_by("-points", "id")
    if client_id:
        qs = qs.filter(client_id=client_id)
    return qs


@router.post(
    # Stessa stringa di percorso dell'elenco: con «{int:program_id}» Django
    # registrerebbe un secondo pattern, e la POST finirebbe sul primo (solo GET).
    "/loyalty-programs/{program_id}/accounts",
    auth=staff_auth,
    response=LoyaltyAccountOut,
)
def enroll_loyalty_client(request, program_id: int, data: LoyaltyEnrollIn):
    """Iscrive una cliente al programma dallo staff.

    Con l'iscrizione «Su richiesta» o «A pagamento» nessuna via creava il conto
    (accrue_loyalty iscrive da sola solo con «Automatica»): il programma si
    salvava, il cassetto prometteva l'iscrizione su richiesta, e le nuove
    clienti non maturavano niente, in silenzio.
    """
    ctx = request.auth
    require_scope(ctx, "marketing")
    program = salon_get(LoyaltyProgram, ctx, program_id)
    if not program.active:
        raise HttpError(400, "Programma disattivato: riattivalo per iscrivere nuove clienti")
    client = _get_client(ctx, data.client_id)
    # get_or_create: due clic ravvicinati non fanno esplodere la unique, il
    # secondo trova il conto e riceve il 400.
    account, created = LoyaltyAccount.objects.get_or_create(program=program, client=client)
    if not created:
        raise HttpError(400, "La cliente è già iscritta a questo programma")
    log_activity(
        ctx.salon,
        "loyalty.enrolled",
        f"{client.full_name} iscritta al programma fedeltà «{program.name}»",
        actor=ctx.user,
        payload={"program_id": program.id, "client_id": client.id, "account_id": account.id},
    )
    return account


# ---- Comunicazioni -----------------------------------------------------------


@router.get("/communications", auth=staff_auth, response=list[CommunicationOut])
@paginate(LimitOffsetPagination)
def list_communications(request, status: str = ""):
    salon = request.auth.salon
    # Le programmate arrivate alla data sono partite: la scheda le mostra fra
    # le inviate, non più modificabili (07-02).
    settle_due_communications(salon)
    qs = Communication.objects.filter(salon=salon)
    if status:
        qs = qs.filter(status=status)
    return qs.order_by("-created_at", "-id")


def _locked_communication(ctx, comm_id: int) -> Communication:
    """La comunicazione del salone, bloccata fino a fine transazione.

    Modifica, invio ed eliminazione decidevano ciascuna sulla propria copia
    letta a inizio richiesta: un «Programma» e una modifica nello stesso
    momento lasciavano un invio vivo su una bozza.
    """
    comm = salon_get(Communication, ctx, comm_id)
    return Communication.objects.select_for_update().get(pk=comm.pk)


@router.post("/communications/recipients", auth=staff_auth, response=CommunicationRecipientsOut)
def communication_recipients(request, data: CommunicationAudienceIn):
    """Quante clienti riceverebbero una comunicazione con questi destinatari, da
    sapere prima di inviarla. Non scrive niente."""
    ctx = request.auth
    require_scope(ctx, "marketing")
    check_audience_type(data)
    return count_recipients(ctx.salon, data.audience_type, data.audience)


@router.post("/communications", auth=staff_auth, response=CommunicationOut)
def create_communication(request, data: CommunicationIn):
    ctx = request.auth
    require_scope(ctx, "marketing")
    check_audience_type(data)
    comm = Communication.objects.create(salon=ctx.salon, **data.dict())
    log_activity(
        ctx.salon,
        "communication.created",
        f"Comunicazione «{comm.title}»",
        actor=ctx.user,
        payload={"communication_id": comm.id},
    )
    return comm


@router.put("/communications/{int:comm_id}", auth=staff_auth, response=CommunicationOut)
def update_communication(request, comm_id: int, data: CommunicationIn):
    """Salva le modifiche. Una comunicazione già programmata torna in bozza e alla
    data non parte più: per cambiarla lasciandola programmata, `edits` nell'invio."""
    ctx = request.auth
    require_scope(ctx, "marketing")
    with transaction.atomic():
        comm = _locked_communication(ctx, comm_id)
        edit_communication(comm, data, actor=ctx.user)
    return comm


@router.delete("/communications/{int:comm_id}", auth=staff_auth, response=OkOut)
def delete_communication(request, comm_id: int):
    ctx = request.auth
    require_scope(ctx, "marketing")
    with transaction.atomic():
        comm = _locked_communication(ctx, comm_id)
        log_activity(
            ctx.salon,
            "communication.deleted",
            f"Comunicazione «{comm.title}» eliminata",
            actor=ctx.user,
            payload={"communication_id": comm.id},
        )
        # Prima l'invio in coda partiva lo stesso: i clienti ricevevano il
        # messaggio di una campagna che il salone aveva cancellato. Se Yourang
        # l'aveva già ricevuto, ora gli arriva l'annullamento.
        cancel_pending_send(comm)
        comm.delete()
    return OkOut()


@router.post("/communications/{int:comm_id}/send", auth=staff_auth, response=CommunicationSentOut)
def send_communication_endpoint(request, comm_id: int, data: CommunicationSendIn):
    """Invia adesso o programma. 422 se non la riceverebbe nessuno (`recipients`
    nella risposta dice a quante va), se è già inviata, o se è già programmata e
    non si mandano `edits`."""
    ctx = request.auth
    require_scope(ctx, "marketing")
    # `scheduled_at` assente = «usa la data salvata»; `scheduled_at: null`
    # esplicito = «invia adesso» anche se una data è salvata.
    fields = data.dict(exclude_unset=True)
    with transaction.atomic():
        comm = _locked_communication(ctx, comm_id)
        # Si invia solo da bozza. Prima una comunicazione già programmata
        # restava rinviabile all'infinito e ogni clic accodava un invio in più:
        # la stessa promozione arrivava due, tre, dieci volte alla stessa
        # cliente. Per cambiarle data si passa dalla modifica, che la riporta in
        # bozza: con `edits` nella stessa transazione, così un invio rifiutato
        # la lascia programmata com'era. In due richieste restava in bozza, e
        # alla data non partiva niente (11-03 della revisione del 22/12/2026).
        if data.edits is not None:
            edit_communication(comm, data.edits, actor=ctx.user)
        elif comm.status != Communication.Status.DRAFT:
            if already_sent(comm):
                raise HttpError(422, "Comunicazione già inviata")
            raise HttpError(
                422, "Comunicazione già programmata: modificala per cambiarle data"
            )
        if "scheduled_at" in fields:
            return send_communication(
                comm, scheduled_at=fields["scheduled_at"], actor=ctx.user
            )
        return send_communication(comm, actor=ctx.user)


# ---- Endpoint app cliente ----------------------------------------------------


@router.get("/client/wallet", auth=client_auth, response=WalletOut)
def client_wallet(request):
    ctx = request.auth
    return wallet.client_wallet(ctx.salon, ctx.client)


@router.post("/client/gift-cards", auth=client_auth, response=GiftCardOut)
def client_create_gift_card(request, data: ClientGiftCardIn):
    """Acquisto gift card dall'app: nasce unpaid, pagamento in salone
    (Stripe checkout in fase 2)."""
    ctx = request.auth
    value = Decimal(str(data.value)).quantize(CENT)
    if not CLIENT_GIFT_CARD_MIN <= value <= CLIENT_GIFT_CARD_MAX:
        raise HttpError(
            422,
            f"Il valore della gift card dev'essere fra €{CLIENT_GIFT_CARD_MIN:.0f} "
            f"e €{CLIENT_GIFT_CARD_MAX:.0f}",
        )
    recipient_name = (data.recipient_name or "").strip()
    # Nessuna carta viene pagata al momento: senza un limite, un ciclo dall'app
    # riempie la tabella di carte fantasma che il salone si ritrova da smaltire.
    ratelimit.enforce(
        f"giftcard:client:{ctx.client.id}",
        CLIENT_GIFT_CARD_PER_DAY,
        24 * 3600,
        "Troppe gift card richieste oggi: riprova domani",
    )
    return create_gift_card(
        ctx.salon,
        value,
        buyer_client=ctx.client,
        recipient_name=recipient_name,
        paid=False,
    )


@router.post("/client/marketing-consent", auth=client_auth, response=OkOut)
def client_set_marketing_consent(request, data: MarketingConsentIn):
    """Consenso marketing: concesso o REVOCATO dalla cliente (GDPR art. 7.3).

    Finora il consenso si poteva solo accendere — dal form pubblico o dalla
    scheda in salone — e nessuna schermata permetteva di spegnerlo: una volta
    dentro le campagne non si usciva più. Qui la revoca è immediata, e siccome
    `send_communication` risolve i destinatari su `consents.marketing=True`
    l'invio successivo la salta senza altre modifiche.
    """
    record_marketing_consent(request.auth.salon, request.auth.client, data.accepted)
    return OkOut()
