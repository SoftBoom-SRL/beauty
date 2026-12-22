"""Endpoint vendite: checkout appuntamenti, POS, storico con KPI, Stripe.

Qui c'è solo il lato HTTP: permessi, appartenenza al salone, forma della
risposta. Il checkout sta in checkout.py, la cassa delle caparre in
deposits.py, il webhook Stripe in stripe_webhooks.py, riepilogo e storico in
reports.py, la forma delle vendite in serializers.py; services.py scrive le
vendite e stripe_service.py parla con Stripe.
"""

from typing import Optional

from ninja import Query, Router
from ninja.errors import HttpError

from django.conf import settings as django_settings
from django.utils import timezone

from common.auth import client_auth, staff_auth
from common.permissions import (
    allowed_location_ids,
    can_see_location,
    location_q,
    location_scope,
    requested_location,
    require_owner,
    require_scope,
    visible_or_404,
    writing_location,
)
from common.schemas import OkOut
from common.utils import salon_get

from apps.agenda.models import Appointment
from apps.agenda.schemas import AppointmentOut
from apps.clients.models import Client
from apps.core.once import record_once
from apps.core.services import log_activity, open_locations

from . import corrections, notes, reports, serializers, stripe_service, stripe_webhooks
from .checkout import checkout_appointment, other_visits_to_cash
from .dues import client_amount_due, open_dues
from .models import CashAdjustment, Sale
from .schemas import (
    CashMovementIn,
    CashMovementOut,
    ChargeNoShowOut,
    CheckoutIn,
    CheckoutOut,
    ClientDuesOut,
    CorrectionListOut,
    CorrectPaymentsIn,
    DayRegisterOut,
    DepositLinkOut,
    PosIn,
    SaleDetailOut,
    SaleListOut,
    SalesNoteIn,
    SalesNoteOut,
    SalesNotesOut,
    SettleIn,
    SetupIntentOut,
    StripeConnectCallbackIn,
    StripeConnectStartIn,
    StripeConnectStartOut,
    StripeConnectStatusOut,
    TodaySummaryOut,
    VoidOut,
)
from .services import finalize_sale, record_no_show_charge, settle_sale
from .voiding import void_sale

router = Router(tags=["sales"])

# ---- Checkout e POS ----------------------------------------------------------


@router.post("/checkout/{int:appointment_id}", auth=staff_auth, response=CheckoutOut)
def checkout(request, appointment_id: int, data: CheckoutIn):
    """Chiude il conto di una visita (e, con `extra_appointment_ids`, di altre visite
    della stessa cliente nello stesso giorno: conto unico). Con `leave_due` la
    cliente può pagare meno del dovuto e il resto resta da saldare; con
    `write_off` la differenza è abbuonata e il conto si chiude."""
    ctx = request.auth
    require_scope(ctx, "sales")
    # 404 fuori dal salone, o in una sede che chi chiama non vede (anche per le
    # visite aggiunte al conto unico)
    visible_or_404(ctx, salon_get(Appointment, ctx, appointment_id))
    for extra_id in data.extra_appointment_ids:
        visible_or_404(ctx, salon_get(Appointment, ctx, extra_id))
    payload = data.dict()
    sale = checkout_appointment(ctx.salon, appointment_id, payload, actor=ctx.user)
    return {"sale": serializers.sale_detail(sale), "breakdown": serializers.operator_breakdown(sale)}


@router.get("/checkout/{int:appointment_id}/other-visits", auth=staff_auth, response=list[AppointmentOut])
def checkout_other_visits(request, appointment_id: int):
    """Le altre visite aperte della stessa cliente nello stesso giorno, ancora da incassare:
    si possono chiudere nello stesso conto (`extra_appointment_ids` del checkout)."""
    from apps.agenda.presenters import _appointment_out, gift_index  # lazy: forma della visita dell'agenda

    ctx = request.auth
    require_scope(ctx, "sales")
    appointment = visible_or_404(ctx, salon_get(Appointment, ctx, appointment_id))
    visits = [
        visit for visit in other_visits_to_cash(ctx.salon, appointment)
        if can_see_location(ctx, visit.location_id)
    ]
    gifts = gift_index(ctx.salon, [appointment.client_id])
    return [_appointment_out(visit, gifts, viewer=ctx) for visit in visits]


@router.post("/pos", auth=staff_auth, response=SaleDetailOut)
def pos_sale(request, data: PosIn):
    """Vendita al banco, senza appuntamento.

    Chi vede solo alcune sedi incassa in una delle sue: senza `location_id` nella
    sua, se è una sola, altrimenti 400. L'operatrice di una sede che non vede è
    un 404, come in agenda.
    """
    ctx = request.auth
    require_scope(ctx, "sales")
    client = None
    if data.client_id:
        client = salon_get(Client, ctx, data.client_id)
    location = writing_location(ctx, data.location_id, "Scegli la sede che incassa")
    _require_my_operators(ctx, data.blocks)
    payload = data.dict()

    def sell():
        return finalize_sale(
            ctx.salon,
            kind=Sale.Kind.POS,
            location=location,
            blocks=payload["blocks"],
            payments=payload["payments"],
            client=client,
            coupon_code=payload["coupon_code"],
            actor=ctx.user,
            allow_due=payload["leave_due"],
            write_off=payload["write_off"],
            receipt_issued=payload["receipt_issued"],
        )

    return serializers.sale_detail(record_once(ctx.salon, "pos", data, sell, find=_sale_finder(ctx)))


def _require_my_operators(ctx, blocks) -> None:
    """404 se una vendita al banco è accreditata a un'operatrice di una sede che chi incassa non vede.

    Nel conto di una visita no: l'operatrice è quella che ha fatto il servizio.
    """
    from apps.staff.models import Operator  # lazy

    mine = allowed_location_ids(ctx)
    ids = {block.operator_id for block in blocks if block.operator_id}
    if mine is None or not ids:
        return
    if Operator.objects.filter(location_q(mine), salon=ctx.salon, id__in=ids).count() != len(ids):
        raise HttpError(404, "Operatrice non trovata")


def _sale_finder(ctx):
    """Per `record_once`: ritrova la vendita (None se intanto è stata annullata)."""
    return lambda sale_id: Sale.objects.filter(salon=ctx.salon, pk=sale_id).first()


# ---- Conti da saldare --------------------------------------------------------


# ---- Note di vendita ---------------------------------------------------------


@router.get("/notes", auth=staff_auth, response=SalesNotesOut)
def list_sales_notes(request, month: str = ""):
    """Le note di vendita di un mese (`month` = AAAA-MM, default il mese in
    corso nel fuso del salone) con il totale e i totali per operatrice. Chi è
    limitato ad alcune sedi vede le note delle operatrici delle sue sedi, di
    quelle senza sede e quelle senza operatrice."""
    ctx = request.auth
    require_scope(ctx, "sales")
    return notes.list_notes(
        ctx.salon, month or timezone.localdate().strftime("%Y-%m"), allowed_location_ids(ctx)
    )


@router.post("/notes", auth=staff_auth, response=SalesNoteOut)
def create_sales_note(request, data: SalesNoteIn):
    """Annota una vendita (operatrice, importo, giorno). Non è una vendita di
    cassa: non entra in cassa né nei report. L'operatrice di una sede che chi
    chiama non vede è un 404."""
    ctx = request.auth
    require_scope(ctx, "sales")
    return notes.create_note(
        ctx.salon, amount=data.amount, sold_on=data.sold_on or timezone.localdate(),
        operator_id=data.operator_id, label=data.label, actor=ctx.user,
        location_ids=allowed_location_ids(ctx),
    )


@router.delete("/notes/{int:note_id}", auth=staff_auth, response=OkOut)
def delete_sales_note(request, note_id: int):
    """Elimina una nota di vendita (404 per quella di un'operatrice di una sede
    che chi chiama non vede)."""
    ctx = request.auth
    require_scope(ctx, "sales")
    notes.delete_note(ctx.salon, note_id, actor=ctx.user, location_ids=allowed_location_ids(ctx))
    return {"ok": True}


@router.post("/{int:sale_id}/settle", auth=staff_auth, response=SaleDetailOut)
def settle(request, sale_id: int, data: SettleIn):
    """Paga (tutto o in parte) quanto resta da saldare di una vendita: i pagamenti
    hanno la data di adesso, ed è oggi che la cassa li conta. Un conto si salda
    in qualunque sede, anche se chi chiama non vede quella della vendita: il
    denaro entra nella cassa della sede che incassa (`location_id`)."""
    ctx = request.auth
    require_scope(ctx, "sales")
    sale = salon_get(Sale, ctx, sale_id)
    location = _settling_location(ctx, sale, data.location_id)
    sale = record_once(
        ctx.salon, f"settle:{sale_id}", data,
        lambda: settle_sale(ctx.salon, sale_id, data.dict()["payments"], actor=ctx.user, location=location),
        find=_sale_finder(ctx),
    )
    return serializers.sale_detail(sale)


def _settling_location(ctx, sale, location_id):
    """La sede che incassa un saldo (None = quella della vendita).

    Il debito è della cliente col salone: la reception di Prati lo vede in cassa
    e nella scheda anche quando il conto è di Africano, ma «Salda adesso»
    rispondeva 404, e con più conti aperti si fermava a metà dopo averne già
    incassati alcuni (03-05 della revisione del 22/12/2026). Senza una sede
    detta dalla richiesta, chi non vede quella della vendita (o la trova chiusa)
    incassa nella sua, se è una sola. Una vendita senza sede sta nella cassa di
    tutte, e il saldo pure, tranne quando incassa chi ne vede solo alcune.
    """
    if sale.location_id is None:
        return writing_location(ctx, location_id, "Scegli in quale sede incassi il saldo")
    location = requested_location(ctx, location_id)
    if location is not None:
        return location
    mine = [place for place in open_locations(ctx.salon) if can_see_location(ctx, place.id)]
    if any(place.id == sale.location_id for place in mine):
        return None
    if len(mine) == 1:
        return mine[0]
    if can_see_location(ctx, sale.location_id):
        return None
    raise HttpError(422, "Questo conto è di un'altra sede: scegli in quale sede incassi il saldo")


@router.post("/{int:sale_id}/void", auth=staff_auth, response=VoidOut)
def void(request, sale_id: int):
    """Annulla un passaggio cassa chiuso per sbaglio (solo il titolare).

    La vendita sparisce da storico, cassa del giorno e report; i prodotti
    tornano a magazzino, i punti fedeltà accreditati si tolgono e le visite
    che chiudeva tornano «in corso», da incassare di nuovo. Solo per conti di
    servizi e prodotti pagati in contanti, carta, bonifico o altro; gift card,
    pacchetti ed Exclusive Card emessi dal conto si annullano se non sono ancora
    stati usati (la carta viene annullata, l'iscrizione torna com'era). Negli altri
    casi 422 con il motivo (lo stesso di `void_blocker` nel dettaglio).
    """
    ctx = request.auth
    require_scope(ctx, "sales")
    require_owner(ctx)
    visible_or_404(ctx, salon_get(Sale, ctx, sale_id))  # 404 fuori dal salone o dalle sue sedi
    return void_sale(ctx.salon, sale_id, actor=ctx.user)


@router.get("/dues", auth=staff_auth, response=ClientDuesOut)
def client_dues(request, client_id: int):
    """I conti della cliente ancora da saldare, dal più vecchio, e il loro totale."""
    ctx = request.auth
    require_scope(ctx, "sales")
    client = salon_get(Client, ctx, client_id)
    sales = list(open_dues(client).select_related("client"))
    return {
        "client_id": client.id,
        "amount_due": client_amount_due(client),
        "sales": [serializers.sale_out(sale) for sale in sales],
    }


# ---- Storico e riepiloghi ----------------------------------------------------


@router.get("/", auth=staff_auth, response=SaleListOut)
def list_sales(
    request,
    kind: str = "",
    date_from: str = "",
    date_to: str = "",
    q: str = "",
    client_id: Optional[int] = None,
    operator_id: Optional[int] = None,
    # Con limit/offset negativi lo slice del queryset esplodeva in 500: i limiti
    # li mette lo schema, così la risposta è un 422 leggibile.
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    due: bool = False,
    receipt: Optional[bool] = None,
    location_id: Optional[int] = None,
):
    """Storico vendite con KPI {revenue, count, items_count, due_total} sul filtro corrente.
    `due=1`: solo i conti con qualcosa ancora da saldare. `receipt=1|0`: solo
    le vendite con o senza scontrino. `location_id`: solo le vendite di quella
    sede e quelle senza sede (403 se non è fra le sedi di chi chiama); senza,
    chi è limitato ad alcune sedi vede le loro."""
    ctx = request.auth
    require_scope(ctx, "sales")
    return reports.sales_history(
        ctx.salon,
        kind=kind,
        date_from=date_from,
        date_to=date_to,
        q=q,
        client_id=client_id,
        operator_id=operator_id,
        limit=limit,
        offset=offset,
        due=due,
        receipt=receipt,
        location_ids=location_scope(ctx, location_id),
    )


@router.get("/register", auth=staff_auth, response=DayRegisterOut)
def day_register(request, date: str = "", location_id: Optional[int] = None):
    """La cassa di un giorno (`date` YYYY-MM-DD, vuoto = oggi): ogni pagamento
    arrivato, i totali per metodo e la divisione con/senza scontrino.
    `location_id` come nello storico: la sede e le vendite senza sede."""
    ctx = request.auth
    require_scope(ctx, "sales")
    day = reports._filter_day(date) or timezone.localdate()
    return reports.day_register(ctx.salon, day, location_scope(ctx, location_id))


@router.get("/today-summary", auth=staff_auth, response=TodaySummaryOut)
def get_today_summary(request, location_id: Optional[int] = None):
    """Gli incassi di oggi, il riquadro «Riepilogo di cassa» dell'agenda.
    `location_id` (facoltativo, 403 se non è fra le sedi di chi chiama): i totali
    di quella sede e delle vendite senza sede, come la cassa del giorno; senza,
    quelli di tutto il salone, o delle sedi di chi ne vede solo alcune."""
    # Senza `require_scope`: è il riquadro incassi dell'agenda, che ogni
    # operatrice vede aprendo la sua giornata. Sono totali di giornata, non lo
    # scontrino di una cliente: il dettaglio, quello sì, chiede il permesso.
    # Con più sedi l'agenda manda la sua (rilievo 33): la sede che si guarda in
    # agenda, non la somma di tutte.
    ctx = request.auth
    return reports.today_summary(ctx.salon, location_scope(ctx, location_id))


@router.get("/{int:sale_id}", auth=staff_auth, response=SaleDetailOut)
def sale_detail(request, sale_id: int):
    # L'elenco chiede il permesso «vendite» e il dettaglio no: un'operatrice
    # senza quel permesso si leggeva lo scontrino intero conoscendone l'id.
    require_scope(request.auth, "sales")
    sale = visible_or_404(request.auth, salon_get(Sale, request.auth, sale_id))
    return serializers.sale_detail(sale)


# ---- Stripe ------------------------------------------------------------------


@router.post(
    "/appointments/{appointment_id}/charge-no-show",
    auth=staff_auth,
    response=ChargeNoShowOut,
)
def charge_no_show(request, appointment_id: int):
    ctx = request.auth
    require_scope(ctx, "sales")
    appointment = visible_or_404(ctx, salon_get(Appointment, ctx, appointment_id))
    # L'importo torna dal servizio: è quello davvero chiesto a Stripe. Prima si
    # ricalcolava qui il totale della visita, e con una caparra trattenuta la
    # carta veniva addebitata di 70 mentre risposta e registro dicevano 100.
    intent, amount = stripe_service.charge_full_amount(appointment)
    intent_id = intent.get("id") or ""
    # L'addebito è denaro davvero incassato: senza la vendita corrispondente un
    # no-show da 80 € lasciava a zero il riepilogo di giornata e tutti i KPI.
    record_no_show_charge(ctx.salon, appointment, amount=amount, actor=ctx.user)
    log_activity(
        ctx.salon,
        "sale.no_show_charged",
        f"Addebito no-show € {amount} — {appointment.client.full_name}",
        actor=ctx.user,
        location=appointment.location_id,
        payload={
            "appointment_id": appointment.id,
            "amount": str(amount),
            "payment_intent_id": intent_id,
        },
    )
    return {"ok": True, "payment_intent_id": intent_id, "amount": amount}


@router.post("/client/setup-intent", auth=client_auth, response=SetupIntentOut)
def client_setup_intent(request):
    # La carta si salva sull'account del salone: senza, finirebbe su quello
    # della piattaforma e un eventuale addebito no-show incasserebbe lei.
    if not stripe_service.payments_enabled(request.auth.salon):
        raise HttpError(503, "Il salone non accetta ancora pagamenti online")
    intent = stripe_service.create_setup_intent(request.auth.client)
    return {"setup_intent_id": intent.get("id") or "", "client_secret": intent.get("client_secret")}


# ---- Link caparra ------------------------------------------------------------


@router.post("/appointments/{int:appointment_id}/deposit-link", auth=staff_auth, response=DepositLinkOut)
def deposit_link(request, appointment_id: int, resend: bool = True):
    """Crea (o rimanda) il link di pagamento della caparra alla cliente."""
    ctx = request.auth
    require_scope(ctx, "sales")
    appointment = visible_or_404(ctx, salon_get(Appointment, ctx, appointment_id))
    if appointment.deposit_status != "required":
        raise HttpError(400, "La caparra di questo appuntamento non è in attesa di pagamento")
    if appointment.status not in stripe_service.OPEN_APPOINTMENT_STATUSES:
        raise HttpError(400, "L'appuntamento non è più in agenda: nessun link da mandare")
    if not stripe_service.payments_enabled(ctx.salon):
        # Il motivo giusto: account da collegare, oppure creato ma non ancora attivo.
        stripe_service.require_salon_account(ctx.salon)
        raise HttpError(503, stripe_service.NOT_CONNECTED_MSG)
    stripe_service.ensure_deposit_link(appointment, resend=resend, actor=ctx.user)
    return serializers.deposit_link_out(appointment)


@router.post("/client/appointments/{int:appointment_id}/deposit-link", auth=client_auth, response=DepositLinkOut)
def client_deposit_link(request, appointment_id: int):
    """La cliente chiede il link per pagare la caparra del proprio appuntamento."""
    ctx = request.auth
    appointment = salon_get(Appointment, ctx, appointment_id, client=ctx.client)
    if appointment.deposit_status != "required":
        raise HttpError(400, "Nessuna caparra da pagare per questo appuntamento")
    # Dopo il rilascio per caparra non versata la caparra resta «richiesta» ma
    # l'appuntamento è annullato: un link nuovo porterebbe solo a un rimborso.
    if appointment.status not in stripe_service.OPEN_APPOINTMENT_STATUSES:
        raise HttpError(400, "Questo appuntamento non è più attivo: contatta il salone")
    if not stripe_service.payments_enabled(ctx.salon):
        raise HttpError(503, "Il salone non accetta ancora pagamenti online: paga in sede")
    # Se la sessione salvata è scaduta (Stripe la chiude dopo 24 ore) il link
    # viene rifatto: prima la cliente riceveva per sempre quello morto (05-10).
    stripe_service.ensure_deposit_link(appointment)
    return serializers.deposit_link_out(appointment)


# ---- Stripe Connect (titolare) -----------------------------------------------


def _connect_status(salon) -> dict:
    salon_settings = getattr(salon, "settings", None)
    state = stripe_service.account_state(salon)
    return {
        "available": stripe_service.connect_available(),
        "oauth_available": stripe_service.oauth_available(),
        "payments_enabled": stripe_service.payments_enabled(salon),
        "state": state,
        "connected": state == "active",
        "account_id": getattr(salon_settings, "stripe_account_id", "") or "",
        "connected_at": getattr(salon_settings, "stripe_connected_at", None),
    }


_STATE_LOG = {
    "active": "Account Stripe attivo: le caparre online arrivano sul conto del salone",
    "pending": "Dati inviati a Stripe: l'account del salone è in verifica",
}


def _refresh_and_log(ctx, *, before: str) -> None:
    """Rilegge l'account da Stripe e scrive nel registro se è diventato attivo o in verifica."""
    stripe_service.refresh_account_state(ctx.salon)
    ctx.salon.refresh_from_db()
    after = stripe_service.account_state(ctx.salon)
    if after != before and after in _STATE_LOG:
        log_activity(
            ctx.salon,
            "settings.stripe_connected",
            _STATE_LOG[after],
            actor=ctx.user,
            payload={"account_id": stripe_service.salon_account_id(ctx.salon), "state": after},
        )


@router.get("/stripe/connect/status", auth=staff_auth, response=StripeConnectStatusOut)
def stripe_connect_status(request):
    ctx = request.auth
    # Un account non ancora attivo si rilegge da Stripe: se `account.updated`
    # non è arrivato, il pannello resterebbe «in verifica» per sempre.
    before = stripe_service.account_state(ctx.salon)
    if before in ("incomplete", "pending"):
        _refresh_and_log(ctx, before=before)
    return _connect_status(ctx.salon)


@router.post("/stripe/connect/start", auth=staff_auth, response=StripeConnectStartOut)
def stripe_connect_start(request, data: StripeConnectStartIn):
    """Pagina di Stripe dove mandare il titolare (popup).

    Di base l'account lo crea il portale e il titolare lo completa su Stripe
    (Account Links). Con `mode="existing"` collega invece un account che ha
    già, via OAuth, se la piattaforma lo ha abilitato.
    """
    ctx = request.auth
    require_owner(ctx)
    origin = django_settings.FRONTEND_ORIGIN.rstrip("/")
    if data.mode == "existing":
        return {"url": stripe_service.connect_authorize_url(ctx.salon, f"{origin}/stripe-connect/done")}
    url = stripe_service.connect_onboarding_url(
        ctx.salon,
        email=getattr(ctx.user, "email", "") or "",
        refresh_url=f"{origin}/stripe-connect/start",
        return_url=f"{origin}/stripe-connect/done",
    )
    return {"url": url}


@router.post("/stripe/connect/callback", auth=staff_auth, response=StripeConnectStatusOut)
def stripe_connect_callback(request, data: StripeConnectCallbackIn):
    """Ritorno da Stripe: con `code` è l'OAuth, senza è la fine dell'onboarding (Account Links)."""
    ctx = request.auth
    require_owner(ctx)
    if data.code:
        account_id = stripe_service.connect_exchange(ctx.salon, data.code, data.state)
        log_activity(ctx.salon, "settings.stripe_connected", "Account Stripe collegato", actor=ctx.user, payload={"account_id": account_id})
        ctx.salon.refresh_from_db()
        return _connect_status(ctx.salon)
    _refresh_and_log(ctx, before=stripe_service.account_state(ctx.salon))
    return _connect_status(ctx.salon)


@router.delete("/stripe/connect", auth=staff_auth, response=StripeConnectStatusOut)
def stripe_connect_disconnect(request):
    ctx = request.auth
    require_owner(ctx)
    suspended = stripe_service.connect_disconnect(ctx.salon)
    log_activity(
        ctx.salon,
        "settings.stripe_disconnected",
        "Account Stripe scollegato"
        + (f": {suspended} caparre in attesa senza più scadenza, da incassare al banco" if suspended else ""),
        actor=ctx.user,
        payload={"source": "dashboard", "deposits_suspended": suspended},
    )
    ctx.salon.refresh_from_db()
    return _connect_status(ctx.salon)


@router.post("/stripe/webhook", response=OkOut)
def stripe_webhook(request):
    event = stripe_service.verify_webhook(
        request.body, request.META.get("HTTP_STRIPE_SIGNATURE", "")
    )
    stripe_webhooks.handle_event(event)
    return {"ok": True}


# ---- Rettifiche di cassa (solo il titolare) -----------------------------------


@router.post("/{int:sale_id}/correct-payments", auth=staff_auth, response=SaleDetailOut)
def correct_payments(request, sale_id: int, data: CorrectPaymentsIn):
    """Rettifica metodo o ripartizione dei pagamenti di una vendita chiusa (solo il titolare).

    A parità di totale incassato e nello stesso giorno di cassa: cambiano solo i
    totali per metodo. Motivo obbligatorio. Non per caparre, addebiti no-show e
    ordini del negozio online (Stripe) né per i pagamenti con gift card: 422 con
    il motivo (lo stesso di `correction_blocker` nel dettaglio). Resta una riga
    nel registro delle rettifiche (GET `/corrections`) e nel registro attività.
    """
    ctx = request.auth
    require_scope(ctx, "sales")
    require_owner(ctx)
    salon_get(Sale, ctx, sale_id)  # 404 fuori dal salone
    payload = data.dict()
    sale = corrections.correct_payments(
        ctx.salon, sale_id, payments=payload["payments"], payment_ids=payload["payment_ids"],
        reason=payload["reason"], actor=ctx.user,
    )
    return serializers.sale_detail(sale)


@router.post("/cash-movements", auth=staff_auth, response=CashMovementOut)
def create_cash_movement(request, data: CashMovementIn):
    """Movimento di cassa manuale (solo il titolare): denaro entrato (+) o uscito (−)
    fuori da una vendita, nel giorno `day` (di serie oggi; non nel futuro).

    Entra nella cassa del giorno come «Rettifiche» (`adjustments` di `/register`
    e `/today-summary`, già dentro `cash_in`), mai nel venduto. Non si modifica
    né si cancella: uno sbagliato si compensa con uno di segno opposto.
    """
    ctx = request.auth
    require_scope(ctx, "sales")
    require_owner(ctx)
    location = requested_location(ctx, data.location_id)
    movement = record_once(
        ctx.salon, "cash_movement", data,
        lambda: corrections.record_cash_movement(
            ctx.salon, amount=data.amount, method=data.method, reason=data.reason, day=data.day,
            location=location, actor=ctx.user,
        ),
        find=lambda movement_id: CashAdjustment.objects.filter(salon=ctx.salon, pk=movement_id).first(),
    )
    return reports.movement_out(movement)


@router.get("/corrections", auth=staff_auth, response=CorrectionListOut)
def list_corrections(
    request,
    date_from: str = "",
    date_to: str = "",
    kind: str = "",
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    """Il registro delle rettifiche di cassa, dalla più recente (solo il titolare).

    `date_from` / `date_to` (YYYY-MM-DD): il giorno in cui la rettifica è stata
    fatta; `kind` payments | movement.
    """
    ctx = request.auth
    require_owner(ctx)
    return reports.corrections_history(
        ctx.salon, date_from=date_from, date_to=date_to, kind=kind, limit=limit, offset=offset,
    )
