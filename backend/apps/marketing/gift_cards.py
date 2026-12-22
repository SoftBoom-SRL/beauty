"""Gift card: emissione e riscatto, vendita e incasso al banco, KPI degli elenchi.

Emissione e riscatto stavano in services.py; la vendita dallo staff e
l'incasso della carta comprata dall'app — con la vendita che porta il denaro
in cassa — e le regole dei KPI stavano dentro gli endpoint di api.py.
`create_gift_card` e `redeem_gift_card` li chiama anche la cassa
(apps.sales.services, import pigro): le firme NON vanno cambiate.

Una carta può essere un regalo, un trattamento già pagato dalla cliente o le
sedute di un pacchetto (`GiftCard.kind`); `has_remaining_q` dice quali hanno
ancora qualcosa da dare, saldo o sedute (agenda, caparra, portafoglio).
"""

from decimal import Decimal

from django.db import transaction
from django.db.models import Case, DecimalField, F, OuterRef, Q, Subquery, Sum, Value, When
from django.db.models.functions import Coalesce
from django.utils import timezone
from ninja.errors import HttpError

from apps.core.models import SalonSettings
from apps.core.services import log_activity
from apps.sales.models import Payment, SaleLine
from common.money import MAX_MONEY

from .codes import GIFT_CARD_CODE_LENGTH, mark_expired_if_past, not_expired_q, unique_code
from .models import GiftCard, GiftCardAdjustment

# Metodo di pagamento delle carte che il programma fedeltà regala come premio:
# nascono «pagate» ma nessuno le ha pagate. Non sono ricavi (KPI «Venduto») e
# spenderle non fa guadagnare altri punti.
LOYALTY_PAID_METHOD = "loyalty"

# Credito che la cliente aveva già nel gestionale di prima (la «carta VIP»
# ricaricata, Beauty Boutique 10/2026): i soldi li ha versati allora, non oggi.
# Come i premi fedeltà la carta nasce pagata ma senza incasso: niente vendita,
# niente «Venduto», niente cassa del giorno.
IMPORTED_PAID_METHOD = "import"
NOT_CASHED_METHODS = (LOYALTY_PAID_METHOD, IMPORTED_PAID_METHOD)

# Una gift card comprata dall'app è un impegno che il salone dovrà onorare: il
# tetto è quello che una cliente può ragionevolmente regalare. Senza, un POST
# con value=99999999.99 creava una carta da cento milioni che entrava nei KPI
# del salone, e in ciclo riempiva la tabella.
CLIENT_GIFT_CARD_MIN = Decimal("5")
CLIENT_GIFT_CARD_MAX = Decimal("1000")
CLIENT_GIFT_CARD_PER_DAY = 5

# Sedute massime su una carta: un abbonamento annuale settimanale ci sta.
MAX_SESSIONS = 100

_ZERO = Value(Decimal("0"), output_field=DecimalField(max_digits=12, decimal_places=2))


def _require_payment_method(method: str) -> None:
    """422 se il metodo d'incasso di una carta non è uno di quelli della cassa.

    Passava qualunque stringa: una più lunga della colonna (20 caratteri)
    arrivava al database e PostgreSQL rifiutava la riga, con un 500; una corta
    ma inventata («bonifico») restava sulla carta mentre in cassa il pagamento
    diventava «other». Vuoto vuol dire «non indicato», come prima: in cassa
    resta «other» (vedi `record_gift_card_cashed`).

    Nemmeno «gift_card»: qui non si chiede quale, quindi la carta nuova risultava
    pagata con un credito che nessuno scalava. Con una carta si paga dal Banco.
    """
    if method and (method not in Payment.Method.values or method == Payment.Method.GIFT_CARD):
        raise HttpError(422, "Metodo di pagamento non valido")


def create_gift_card(
    salon,
    value,
    *,
    gift_service=None,
    buyer_client=None,
    recipient_client=None,
    recipient_name="",
    paid=False,
    paid_method="",
    sold_by=None,
    sale=None,
    location=None,
    cash_in=True,
    kind=GiftCard.Kind.GIFT,
    sessions=1,
    package=None,
    package_line=None,
    expires_at=None,
):
    """Crea una gift card (usata anche da sales per le righe gift_card vendute).

    Se `gift_service` è valorizzato la carta regala quel trattamento: il valore
    passato deve già coincidere col prezzo del servizio (garantito dal chiamante).
    Con `sessions` > 1 la carta copre più sedute di quel trattamento (pacchetto
    o trattamenti pagati in anticipo): `value` è il prezzo di TUTTE le sedute.

    `kind` dice come la si legge in agenda e in cassa: regalo, già pagato dalla
    cliente stessa, sedute di un pacchetto (`package`, `package_line`).

    `cash_in=False` per le carte che nascono già pagate ma senza che nessuno
    abbia versato denaro (i premi fedeltà): la carta resta spendibile, ma nel
    registro attività non compare un incasso che non c'è stato.

    `location`: la sede che la vende, quando la vendita non c'è ancora (con
    `sale` è la sua). La carta è del salone e vale in tutte: serve al registro."""
    if sale is not None:
        location = sale.location_id
    value = Decimal(value)
    # Zero solo per un trattamento (pacchetto o seduta in omaggio): una carta a
    # importo da zero euro non serve a niente. Oltre MAX_MONEY il valore non
    # entra nella colonna: la carta venduta dallo staff non aveva tetto, e un
    # miliardo diventava un 500 di PostgreSQL invece di un errore.
    if value < 0 or value > MAX_MONEY or (value == 0 and gift_service is None):
        raise HttpError(422, "Valore della gift card non valido")
    if kind not in GiftCard.Kind.values:
        raise HttpError(422, "Tipo di gift card non valido")
    try:
        sessions = int(sessions or 1)
    except (TypeError, ValueError):
        raise HttpError(422, "Numero di sedute non valido") from None
    if sessions < 1 or sessions > MAX_SESSIONS:
        raise HttpError(422, "Numero di sedute non valido")
    if sessions > 1 and gift_service is None:
        # Le sedute contano un trattamento: una carta a importo non ne ha.
        raise HttpError(422, "Le sedute si indicano solo per un trattamento")
    # Spesso è il nome della scheda, che fra nome e cognome arriva a 161 caratteri: si
    # accorcia. Rifiutato dal database, fermava la vendita intera, o l'incasso che fa
    # nascere un premio fedeltà (03-18 della revisione del 22/12/2026).
    recipient_name = recipient_name[:GiftCard._meta.get_field("recipient_name").max_length]
    card = GiftCard.objects.create(
        salon=salon,
        kind=kind,
        code=unique_code(GiftCard, salon, GIFT_CARD_CODE_LENGTH),
        initial_value=value,
        balance=value,
        gift_service=gift_service,
        sessions_total=sessions,
        sessions_left=sessions,
        package=package,
        package_line=package_line,
        buyer_client=buyer_client,
        recipient_client=recipient_client,
        recipient_name=recipient_name,
        payment_status=GiftCard.PaymentStatus.PAID if paid else GiftCard.PaymentStatus.UNPAID,
        paid_at=timezone.now() if paid else None,
        paid_method=paid_method if paid else "",
        expires_at=expires_at,
    )
    log_activity(
        salon,
        "giftcard.created",
        _created_summary(card),
        actor=sold_by,
        location=location,
        payload={
            "gift_card_id": card.id,
            "code": card.code,
            "value": str(card.initial_value),
            "paid": paid,
            "sale_id": sale.id if sale else None,
            "kind": card.kind,
            "sessions": card.sessions_total,
        },
    )
    if paid and cash_in:
        log_activity(
            salon,
            "giftcard.paid",
            f"Incasso gift card {card.code}: €{card.initial_value} ({paid_method or 'n/d'})",
            actor=sold_by,
            location=location,
            payload={"gift_card_id": card.id, "amount": str(card.initial_value), "method": paid_method},
        )
    return card


def _created_summary(card) -> str:
    """La riga del registro attività per una carta appena creata, secondo il tipo.

    Una carta di sedute di un pacchetto o un trattamento pagato in anticipo
    scritti «Gift card … da €…» si confondevano nel registro con i regali.
    """
    what = f"€{card.initial_value}"
    if card.gift_service_id:
        sessions = f" ×{card.sessions_total}" if card.sessions_total > 1 else ""
        what = f"{card.gift_service.name_it}{sessions} (€{card.initial_value})"
    if card.kind == GiftCard.Kind.PACKAGE:
        name = f" «{card.package.name}»" if card.package_id else ""
        return f"Pacchetto{name} {card.code}: {what}"
    if card.kind == GiftCard.Kind.PREPAID:
        return f"Già pagato {card.code}: {what}"
    return f"Gift card {card.code} da €{card.initial_value}"


def vip_bonus_for(salon, amount) -> Decimal:
    """Il bonus della carta VIP per un carico di `amount` €: quello della soglia
    più alta raggiunta (Impostazioni, `gift_card_bonus_rules`), 0 senza regole.

    Beauty Boutique 11/2026: «paga 500 € e riceve 600 € di credito». Prima il
    bonus si aggiungeva a mano caricando 600 €, e in cassa risultavano 600 €
    incassati invece di 500.
    """
    rules = SalonSettings.objects.filter(salon=salon).values_list("gift_card_bonus_rules", flat=True).first()
    amount = Decimal(str(amount))
    best = Decimal("0.00")
    best_min = None
    for rule in rules or []:
        min_amount = Decimal(str(rule.get("min_amount", "0")))
        if amount >= min_amount and (best_min is None or min_amount > best_min):
            best_min, best = min_amount, Decimal(str(rule.get("bonus", "0")))
    return best if best > 0 else Decimal("0.00")


def add_vip_bonus(salon, card, paid, *, actor=None, location=None) -> Decimal:
    """Aggiunge alla carta a importo il bonus del carico `paid`, senza incasso.

    Da chiamare nella transazione della vendita o della ricarica, con la carta
    già scritta: il credito sale del bonus (anche il valore iniziale, così
    «speso» resta giusto), in cassa resta solo `paid`. Il bonus è una riga
    dello storico della carta (`GiftCardAdjustment`) col suo motivo.
    """
    if card.gift_service_id or Decimal(str(paid)) <= 0:
        return Decimal("0.00")
    bonus = vip_bonus_for(salon, paid)
    if bonus <= 0 or card.balance + bonus > MAX_MONEY or card.initial_value + bonus > MAX_MONEY:
        return Decimal("0.00")
    card.balance += bonus
    card.initial_value += bonus
    card.save(update_fields=["balance", "initial_value"])
    note = f"Bonus VIP: caricati € {Decimal(str(paid)).quantize(Decimal('0.01'))}, credito +€ {bonus}"
    GiftCardAdjustment.objects.create(
        salon=salon, gift_card=card, delta=bonus, balance_after=card.balance, note=note, created_by=actor,
    )
    log_activity(
        salon,
        "giftcard.adjusted",
        f"{note} sulla gift card {card.code}, saldo €{card.balance}",
        actor=actor,
        location=location,
        payload={"gift_card_id": card.id, "delta": str(bonus), "balance": str(card.balance),
                 "note": note, "bonus": True},
    )
    return bonus


def own_money_card(salon, client, *, before=None):
    """La carta a importo della cliente ancora in uso (la «carta VIP»), o None.

    È sua se ne è la destinataria, o se l'ha comprata senza indicare a chi va
    (come `ownsCredit` nella scheda cliente); pagata, attiva e non scaduta. Con
    più carte vale la più vecchia: quella che la cliente conosce. `before`:
    solo carte nate prima (non quelle appena emesse nello stesso conto).

    La carta premio della fedeltà resta fuori: quello che si spende con lei non
    dà punti (`loyalty._loyalty_basis`), e la cliente che comprava la carta VIP
    da 500 € avendo ancora il premio da 20 si ritrovava 520 € sul premio, senza
    più maturare né punti né timbri (03-06 della revisione del 22/12/2026).
    """
    if client is None:
        return None
    owned = Q(recipient_client=client) | Q(recipient_client__isnull=True, recipient_name="", buyer_client=client)
    qs = GiftCard.objects.all() if before is None else GiftCard.objects.filter(created_at__lt=before)
    return (
        qs.filter(
            owned,
            not_expired_q(timezone.now()),
            salon=salon,
            gift_service__isnull=True,
            payment_status=GiftCard.PaymentStatus.PAID,
            status=GiftCard.Status.ACTIVE,
        )
        .exclude(kind=GiftCard.Kind.PACKAGE)
        .exclude(paid_method=LOYALTY_PAID_METHOD)
        .order_by("created_at", "id")
        .first()
    )


def _own_card_owner(buyer, recipient, recipient_name):
    """La cliente per cui è la carta venduta, se la compra per sé; None per un regalo.

    Per sé: destinataria e acquirente sono la stessa scheda, oppure c'è solo
    l'acquirente e nessun nome di chi la riceve (come `ownsCredit` nella scheda
    cliente). Con un'altra destinataria è un regalo, e resta una carta nuova.
    """
    if recipient is not None:
        return recipient if buyer is None or buyer.pk == recipient.pk else None
    return buyer if not recipient_name else None


def load_onto_own_card(salon, card, value, *, expires_at=None):
    """Somma `value` al credito della carta già della cliente invece di emetterne una nuova.

    Beauty Boutique 11/2026: la cliente che rifà la carta VIP prima di finire il
    credito si ritrovava con due carte, e in cassa doveva spenderle una per
    volta. Il nuovo credito va sulla carta che ha già. Solo saldo, valore
    iniziale (così «speso» resta giusto) e scadenza: la vendita e il bonus VIP
    li scrive chi chiama, nella sua transazione.

    Chi l'ha trovata (`own_money_card`) l'ha letta senza lock: mentre questa
    cassa vendeva 500 € di credito, l'altra incassava gli ultimi 100, e i 500
    finivano su una carta «esaurita», che nessuna cassa accetta (03-12 della
    revisione del 22/12/2026). Una carta appena finita torna attiva, come con
    una ricarica; una annullata o scaduta non riceve niente: ritorna None, e chi
    chiama ne emette una nuova.
    """
    value = Decimal(value)
    card = GiftCard.objects.select_for_update().get(pk=card.pk)
    if value <= 0 or card.balance + value > MAX_MONEY or card.initial_value + value > MAX_MONEY:
        raise HttpError(422, "Valore della gift card non valido")
    if card.status not in (GiftCard.Status.ACTIVE, GiftCard.Status.REDEEMED) or mark_expired_if_past(card):
        return None
    card.balance += value
    card.initial_value += value
    card.status = GiftCard.Status.ACTIVE
    card.sessions_left = 1
    card.save(update_fields=["balance", "initial_value", "status", "sessions_left"])
    _extend_expiry(card, expires_at)
    return card


def _extend_expiry(card, expires_at) -> None:
    """La scadenza della carta che riceve credito nuovo: la più lunga delle due.

    Il credito nuovo non deve scadere prima di quanto promesso vendendolo; una
    carta senza scadenza resta senza, e un credito nuovo senza scadenza la toglie.
    """
    if card.expires_at is None:
        return
    if expires_at is None or expires_at > card.expires_at:
        card.expires_at = expires_at
        card.save(update_fields=["expires_at"])


def has_remaining_q() -> Q:
    """Carte che hanno ancora qualcosa da dare: saldo, oppure sedute di un trattamento.

    Un pacchetto in omaggio ha saldo zero dall'inizio, e una carta a sedute di
    cui la cassa ha già scalato tutto il saldo ha ancora le sedute pagate: con
    il solo «saldo > 0» sparivano dall'agenda e dal portafoglio, e la caparra
    si chiedeva su trattamenti che la cliente non pagherà. Lo stato (attiva,
    pagata, non scaduta) lo filtra chi chiama.
    """
    return Q(balance__gt=0) | Q(gift_service__isnull=False, sessions_left__gt=0)


def has_remaining(card) -> bool:
    """La stessa regola di `has_remaining_q`, su una carta già letta."""
    return card.balance > 0 or bool(card.gift_service_id and card.sessions_left > 0)


def covers_line(card) -> bool:
    """Vero se la carta paga per intero una riga del suo trattamento, anche dove costa di più.

    Le sedute (pacchetto, trattamento già pagato, carta a più sedute) e una carta
    in omaggio, a saldo zero: la seduta è già pagata, quale che sia il prezzo
    della riga. E il «servizio omaggio» della fedeltà: vinta la manicure da 40 €
    del Centro, a Mare, dove ne costa 50, la cliente ne doveva 10 (07-09 della
    revisione del 22/12/2026). Un regalo comprato copre quanto è costato, e una
    carta da una seduta già usata in parte il saldo che le resta. Lo usano la
    caparra (`deposits.gift_covered_amount`) e il conto (`covers_line` dei regali
    della visita).
    """
    if not card.gift_service_id or card.sessions_left <= 0:
        return False
    if card.sessions_total > 1:
        return True
    return card.balance == card.initial_value and (
        card.kind != GiftCard.Kind.GIFT or card.balance == 0 or card.paid_method == LOYALTY_PAID_METHOD
    )


def _counts_sessions(card) -> bool:
    """Vero per le carte a trattamento con più sedute: lì il riscatto conta le sedute."""
    return bool(card.gift_service_id) and (card.sessions_total or 1) > 1


def redeem_gift_card(salon, code, amount, sessions=1, *, location=None):
    """Scala `amount` dal saldo della gift card `code`. Ritorna la card aggiornata.

    Sulle carte a più sedute (`gift_service` e `sessions_total` > 1) toglie
    anche `sessions` sedute: una per ogni riga del servizio coperta in questo
    conto. All'ultima seduta il saldo va a zero anche se `amount` è minore (le
    sedute erano pagate per intero: il resto non diventa denaro spendibile) e
    la carta è esaurita. Le carte a una seduta restano com'erano: si scala
    l'importo, e il residuo resta spendibile finché non arriva a zero.
    """
    amount = Decimal(amount)
    # Zero vale solo per una seduta di un trattamento regalato o in omaggio:
    # su una carta a importo non scalerebbe niente (controllo sotto).
    if amount < 0:
        raise HttpError(422, "Importo da scalare non valido")
    try:
        sessions = int(sessions or 1)
    except (TypeError, ValueError):
        raise HttpError(422, "Numero di sedute non valido") from None
    if sessions < 1:
        raise HttpError(422, "Numero di sedute non valido")
    # L'eventuale errore viene sollevato FUORI dal blocco atomico: così la marcatura
    # EXPIRED sopravvive al rollback che l'eccezione provocherebbe.
    # Attenzione: quando questa funzione gira dentro finalize_sale l'atomic qui
    # sotto è solo un savepoint, e il rollback del checkout si porta via anche la
    # marcatura. Per questo la scadenza NON è mai un'informazione autoritativa in
    # lettura: ogni elenco che mostra carte spendibili filtra `expires_at` per
    # conto suo (vedi il portafoglio della cliente e `gift_card_kpis`).
    error = None
    with transaction.atomic():
        card = (
            GiftCard.objects.select_for_update().filter(salon=salon, code=code).first()
        )
        if card is None:
            error = HttpError(404, "Gift card non trovata")
        elif amount == 0 and not card.gift_service_id:
            error = HttpError(422, "Importo da scalare non valido")
        elif card.status != GiftCard.Status.ACTIVE:
            error = HttpError(422, "Gift card non attiva")
        elif mark_expired_if_past(card):
            error = HttpError(422, "Gift card scaduta")
        elif card.payment_status != GiftCard.PaymentStatus.PAID:
            # Le carte comprate dall'app nascono "da pagare": finché il salone
            # non incassa, il saldo non è spendibile.
            error = HttpError(422, "Gift card non ancora pagata: incassala prima di usarla")
        elif card.balance < amount:
            error = HttpError(422, f"Saldo gift card insufficiente (residuo €{card.balance})")
        elif _counts_sessions(card) and card.sessions_left < sessions:
            error = HttpError(422, f"Sedute insufficienti (ne restano {card.sessions_left})")
    if error is not None:
        raise error
    with transaction.atomic():
        card = GiftCard.objects.select_for_update().get(pk=card.pk)
        if card.balance < amount:
            raise HttpError(422, f"Saldo gift card insufficiente (residuo €{card.balance})")
        fields = ["balance", "status", "sessions_left"]
        card.balance -= amount
        if _counts_sessions(card):
            # A sedute la carta finisce con l'ultima seduta, non col saldo: un
            # pacchetto in omaggio ha saldo zero dall'inizio.
            if card.sessions_left < sessions:
                raise HttpError(422, f"Sedute insufficienti (ne restano {card.sessions_left})")
            card.sessions_left -= sessions
            if card.sessions_left == 0:
                card.balance = Decimal("0.00")
                card.status = GiftCard.Status.REDEEMED
        elif card.balance == 0:
            card.status = GiftCard.Status.REDEEMED
            card.sessions_left = 0
        card.save(update_fields=fields)
        log_activity(
            salon,
            "giftcard.redeemed",
            f"Gift card {card.code}: scalati €{amount} (residuo €{card.balance})",
            location=location,
            payload={
                "gift_card_id": card.id,
                "code": card.code,
                "amount": str(amount),
                "balance": str(card.balance),
                "sessions_left": card.sessions_left,
            },
        )
    return card


def _total_of(rows, field: str):
    """La somma di `field` sulle righe di ogni carta (`gift_card`), in una sottoquery."""
    per_card = rows.filter(gift_card=OuterRef("pk")).order_by().values("gift_card")
    return Subquery(per_card.annotate(t=Sum(field)).values("t"))


def gift_card_kpis(qs) -> dict:
    """I KPI dell'elenco, sulle carte filtrate: {sold_total, redeemed_total, outstanding}."""
    # «Venduto» è il denaro davvero incassato: le carte ancora da pagare non
    # sono ricavi, e i premi fedeltà (paid_method="loyalty") non li ha pagati
    # nessuno — contarli gonfiava il KPI di soldi mai entrati in cassa.
    # Le carte annullate (create per errore) restano fuori da tutti e tre: il
    # saldo azzerato le farebbe contare per intero come «già riscattato».
    live = ~Q(status=GiftCard.Status.CANCELLED)
    paid = Q(payment_status=GiftCard.PaymentStatus.PAID) & live
    # Quanto è stato incassato lo dicono le righe di vendita della carta,
    # ricariche comprese. Si sommava il valore iniziale, che ci mette dentro
    # anche il bonus della carta VIP e le modifiche del saldo (500 € pagati
    # contavano 600), saltando per intero la carta importata dal gestionale di
    # prima: ricaricata di 500 € contava zero (03-07 della revisione del
    # 22/12/2026). Senza righe (le sedute di un pacchetto, le carte vendute
    # prima che l'incasso fosse una vendita) vale il valore di partenza.
    zero = Value(Decimal("0"), output_field=GiftCard._meta.get_field("balance"))
    qs = qs.annotate(
        _cashed=_total_of(SaleLine.objects.all(), "amount"),
        _adjusted=Coalesce(_total_of(GiftCardAdjustment.objects.all(), "delta"), zero),
    ).annotate(
        _sold=Case(
            When(_cashed__isnull=False, then=F("_cashed")),
            When(paid_method__in=NOT_CASHED_METHODS, then=zero),
            default=F("initial_value") - F("_adjusted"),
            output_field=DecimalField(max_digits=12, decimal_places=2),
        )
    )
    # «Da spendere» è il credito che il salone deve ancora onorare: solo carte
    # attive, pagate e non scadute.
    spendable = (
        Q(status=GiftCard.Status.ACTIVE)
        & Q(payment_status=GiftCard.PaymentStatus.PAID)
        & not_expired_q(timezone.now())
    )
    return qs.aggregate(
        sold_total=Coalesce(Sum("_sold", filter=paid), _ZERO),
        redeemed_total=Coalesce(
            Sum(
                F("initial_value") - F("balance"),
                output_field=DecimalField(max_digits=12, decimal_places=2),
                filter=live,
            ),
            _ZERO,
        ),
        outstanding=Coalesce(Sum("balance", filter=spendable), _ZERO),
    )


def _staff_sessions(sessions, gift_service) -> int:
    """Le sedute chieste dallo staff: un intero fra 1 e MAX_SESSIONS, e solo per un trattamento.

    `create_gift_card` legge 0 come «una seduta» (lo usa la cassa, che non le
    indica): dalla maschera uno 0 è un errore da dire, non una seduta in regalo.
    """
    if isinstance(sessions, bool) or not isinstance(sessions, int):
        raise HttpError(422, "Numero di sedute non valido")
    if not 1 <= sessions <= MAX_SESSIONS:
        raise HttpError(422, f"Le sedute vanno da 1 a {MAX_SESSIONS}")
    if sessions > 1 and gift_service is None:
        raise HttpError(422, "Le sedute si indicano solo per un trattamento")
    return sessions


def _prepaid_owner(buyer, recipient):
    """(acquirente, destinataria, nome) di un trattamento già pagato: la stessa cliente.

    «Già pagato» è il trattamento che la cliente paga oggi e farà più avanti:
    non c'è nessuno che regala. Con due schede diverse sarebbe un regalo
    dall'una all'altra, e per quello c'è «Regalo»: in agenda e in cassa i due
    casi si leggono diversi. Basta indicarne una delle due.
    """
    owner = recipient or buyer
    if owner is None:
        raise HttpError(422, "Un trattamento già pagato va intestato a una cliente")
    if buyer is not None and recipient is not None and buyer.pk != recipient.pk:
        raise HttpError(422, "Già pagato: chi paga e chi fa il trattamento sono la stessa cliente")
    return owner, owner, owner.full_name[:120]


def sell_gift_card(
    salon,
    value,
    *,
    gift_service=None,
    buyer=None,
    recipient=None,
    recipient_name="",
    paid=False,
    paid_method="",
    delivery_date=None,
    expires_at=None,
    actor=None,
    kind=GiftCard.Kind.GIFT,
    sessions=1,
    imported=False,
    location=None,
) -> GiftCard:
    """Carta venduta dallo staff: pagata subito (con la sua vendita in cassa) o da pagare.

    `location`: la sede che incassa, che è quella della vendita in cassa.

    `imported`: il credito residuo di una carta del gestionale di prima. Nasce
    pagata (`IMPORTED_PAID_METHOD`) ma senza vendita: quei soldi sono entrati
    allora, e contarli oggi gonfiava la cassa del giorno dell'importazione.

    `kind` è «gift» (un regalo) o «prepaid» (un trattamento che la cliente paga
    oggi e farà più avanti: acquirente e destinataria sono lei). Le sedute di un
    pacchetto nascono solo vendendo il pacchetto in cassa (`credits`), con la
    sua riga di vendita: qui si rifiutano.

    Con `gift_service` il valore è il prezzo di listino per `sessions` sedute
    (tre pieghe da 25 € = 75 €) e quello inviato si ignora: la carta vale
    esattamente i trattamenti che promette.
    """
    if kind == GiftCard.Kind.PACKAGE:
        raise HttpError(422, "Le sedute di un pacchetto nascono vendendo il pacchetto in cassa")
    if kind not in GiftCard.Kind.values:
        raise HttpError(422, "Tipo di gift card non valido")
    sessions = _staff_sessions(sessions, gift_service)
    if gift_service is not None:
        value = Decimal(gift_service.price) * sessions
    if kind == GiftCard.Kind.PREPAID:
        buyer, recipient, recipient_name = _prepaid_owner(buyer, recipient)
    if imported:
        if gift_service is not None:
            raise HttpError(422, "Si importa solo un credito a importo")
        paid, paid_method = True, IMPORTED_PAID_METHOD
    elif paid:
        _require_payment_method(paid_method)
        # La cliente che ha già la sua carta a importo e ne compra un'altra per
        # sé: il credito va sulla carta che ha (una ricarica, con la sua vendita
        # e il bonus VIP), non su una seconda carta. Un regalo resta una carta nuova.
        own = None if gift_service is not None else own_money_card(
            salon, _own_card_owner(buyer, recipient, recipient_name))
        if own is not None:
            with transaction.atomic():
                card = top_up_gift_card(salon, own, value, method=paid_method, actor=actor, location=location)
                _extend_expiry(card, expires_at)
            return card
    # Carta e incasso nascono insieme o non nascono: una carta «pagata» senza la
    # sua vendita è esattamente il buco che stiamo chiudendo.
    with transaction.atomic():
        card = create_gift_card(
            salon,
            value,
            gift_service=gift_service,
            buyer_client=buyer,
            recipient_client=recipient,
            recipient_name=recipient_name,
            paid=paid,
            paid_method=paid_method,
            sold_by=actor,
            kind=kind,
            sessions=sessions,
            cash_in=not imported,
            location=location,
        )
        extra = []
        if delivery_date:
            card.delivery_date = delivery_date
            extra.append("delivery_date")
        if expires_at:
            card.expires_at = expires_at
            extra.append("expires_at")
        if extra:
            card.save(update_fields=extra)
        if paid and not imported:
            # «Vendo e segno pagata subito» è il caso normale al banco (la
            # maschera manda paid=true di default), ma nasceva una carta
            # payment_status=paid senza nessuna vendita a registro: quei soldi
            # non comparivano nei ricavi né nel riepilogo di giornata, e al
            # riscatto venivano perfino sottratti dall'incasso. La carta faceva
            # SPARIRE il suo valore dai conti invece di aggiungerlo, e non c'era
            # modo di rimediare dopo (mark-paid rispondeva «già pagata»).
            # record_gift_card_cashed si difende da sola dal doppio conteggio.
            from apps.sales.services import record_gift_card_cashed  # lazy

            record_gift_card_cashed(salon, card, method=paid_method, actor=actor, location=location)
            # il bonus della carta VIP: credito in più, in cassa solo il pagato
            add_vip_bonus(salon, card, card.initial_value, actor=actor, location=location)
    return card


def cash_gift_card(salon, card, *, method: str, actor=None, location=None) -> GiftCard:
    """Incasso al banco di una carta «da pagare» (comprata dall'app): pagata e in cassa,
    in quella della sede `location`."""
    _require_payment_method(method)
    # La marcatura «scaduta» si scrive FUORI dalla transazione dell'incasso: se
    # stesse dentro, il rollback provocato dall'errore se la porterebbe via.
    if mark_expired_if_past(card):
        raise HttpError(422, "Gift card scaduta: non può essere incassata")
    # Tutto l'incasso sta in una transazione con la riga bloccata: il doppio clic
    # su «Segna come pagata» trovava la carta ancora da pagare in entrambe le
    # richieste e registrava due vendite (e due pagamenti) per gli stessi soldi.
    from apps.sales.services import record_gift_card_cashed  # lazy

    with transaction.atomic():
        card = GiftCard.objects.select_for_update().get(pk=card.pk)
        if card.payment_status == GiftCard.PaymentStatus.PAID:
            raise HttpError(422, "Gift card già pagata")
        # Una carta annullata o scaduta non si incassa: il salone prenderebbe soldi
        # per un credito che non è più spendibile.
        if card.status != GiftCard.Status.ACTIVE:
            raise HttpError(422, "Gift card non attiva: non può essere incassata")
        card.payment_status = GiftCard.PaymentStatus.PAID
        card.paid_at = timezone.now()
        card.paid_method = method
        card.save(update_fields=["payment_status", "paid_at", "paid_method"])
        amount = card.initial_value
        # L'incasso diventa una vendita, altrimenti il denaro non entra nei ricavi
        # e al riscatto viene addirittura sottratto.
        sale = record_gift_card_cashed(salon, card, method=method, actor=actor, location=location)
        log_activity(
            salon,
            "giftcard.paid",
            f"Incasso gift card {card.code}: €{amount} ({method})",
            actor=actor,
            location=location,
            payload={"gift_card_id": card.id, "amount": str(amount), "method": method},
        )
        if sale is not None:
            # Il bonus della carta VIP si perdeva pagandola dopo: la stessa carta
            # da 500 €, comprata dall'app o messa «Da pagare», valeva 500 invece
            # di 600 (03-09 della revisione del 22/12/2026).
            add_vip_bonus(salon, card, amount, actor=actor, location=location)
    return card


def top_up_gift_card(
    salon, card, amount, *, method: str, actor=None, receipt_issued=True, location=None
) -> GiftCard:
    """Ricarica una carta a importo (la «carta VIP»): il saldo sale di `amount`
    e l'importo entra in cassa come vendita al banco (della sede `location`).

    Solo carte a importo, pagate e non scadute; una carta esaurita torna attiva.
    Anche il valore iniziale sale, così «speso» (iniziale − saldo) resta giusto.
    Non la carta premio della fedeltà: il credito pagato non darebbe più punti
    (vedi `own_money_card`).
    """
    _require_payment_method(method)
    if not method:
        raise HttpError(422, "Indica come è stata pagata la ricarica")
    amount = Decimal(amount)
    if amount <= 0:
        raise HttpError(422, "Importo della ricarica non valido")
    if card.gift_service_id:
        raise HttpError(422, "Si ricaricano solo le carte a importo")
    if card.paid_method == LOYALTY_PAID_METHOD:
        raise HttpError(
            422, "È una carta premio della fedeltà e non si ricarica: vendi una gift card alla cliente"
        )
    if mark_expired_if_past(card):
        raise HttpError(422, "Gift card scaduta: non può essere ricaricata")
    from apps.sales.services import record_gift_card_top_up  # lazy

    with transaction.atomic():
        card = GiftCard.objects.select_for_update().get(pk=card.pk)
        if card.payment_status != GiftCard.PaymentStatus.PAID:
            raise HttpError(422, "Gift card non ancora pagata: incassala prima di ricaricarla")
        if card.status not in (GiftCard.Status.ACTIVE, GiftCard.Status.REDEEMED):
            raise HttpError(422, "Gift card non attiva")
        if card.balance + amount > MAX_MONEY or card.initial_value + amount > MAX_MONEY:
            raise HttpError(422, "Importo della ricarica non valido")
        card.balance += amount
        card.initial_value += amount
        card.status = GiftCard.Status.ACTIVE
        card.sessions_left = 1
        card.save(update_fields=["balance", "initial_value", "status", "sessions_left"])
        record_gift_card_top_up(
            salon, card, amount, method=method, actor=actor, receipt_issued=receipt_issued, location=location
        )
        # il bonus della carta VIP (paga 500, carica 600): dopo la vendita, che
        # resta dell'importo pagato
        add_vip_bonus(salon, card, amount, actor=actor, location=location)
        log_activity(
            salon,
            "giftcard.paid",
            f"Ricarica gift card {card.code}: +€{amount} ({method}), saldo €{card.balance}",
            actor=actor,
            location=location,
            payload={"gift_card_id": card.id, "amount": str(amount), "method": method, "top_up": True},
        )
    return card


def cancel_gift_card(salon, card, *, reason: str = "", actor=None) -> GiftCard:
    """Annulla una carta creata per errore: stato «annullata», saldo e sedute a zero.

    Una carta intestata alla cliente sbagliata (Beauty Boutique 11/2026) non si
    poteva togliere in nessun modo: DELETE e PATCH non esistono, e il credito
    restava spendibile da chi non doveva averlo. La carta non si cancella: resta
    nell'elenco e nello storico, ma non si riscatta, non si ricarica e non si
    incassa più (tutti chiedono una carta attiva o esaurita). Il saldo che aveva
    resta nel registro attività. Se era stata pagata in cassa, l'eventuale
    rimborso alla cliente si fa dalla cassa: qui non si tocca la vendita.
    """
    reason = (reason or "").strip()
    with transaction.atomic():
        card = GiftCard.objects.select_for_update().get(pk=card.pk)
        if card.status == GiftCard.Status.CANCELLED:
            raise HttpError(422, "Gift card già annullata")
        old_balance = card.balance
        card.status = GiftCard.Status.CANCELLED
        card.balance = Decimal("0.00")
        card.sessions_left = 0
        card.cancelled_at = timezone.now()
        card.cancel_reason = reason[:255]
        card.save(
            update_fields=["status", "balance", "sessions_left", "cancelled_at", "cancel_reason"]
        )
        log_activity(
            salon,
            "giftcard.cancelled",
            f"Gift card {card.code} annullata (saldo €{old_balance})"
            + (f": {card.cancel_reason}" if card.cancel_reason else ""),
            actor=actor,
            payload={
                "gift_card_id": card.id,
                "code": card.code,
                "balance": str(old_balance),
                "reason": card.cancel_reason,
            },
        )
    return card


def adjust_gift_card(salon, card, *, note: str, delta=None, new_balance=None, actor=None) -> GiftCard:
    """Modifica manuale del saldo di una carta a importo, senza incasso.

    `delta` (+/−) o `new_balance` (il saldo nuovo), uno dei due; `note` è il
    motivo, obbligatorio: resta nello storico della carta (`GiftCardAdjustment`)
    e nel registro attività. Nessuna vendita, nessun pagamento: la cassa non
    cambia. Anche il valore iniziale si sposta di `delta`, così «speso»
    (iniziale − saldo) resta quello che la cliente ha davvero speso. Solo carte
    a importo pagate, non annullate né scadute; a saldo zero la carta è esaurita.
    """
    note = (note or "").strip()
    if not note:
        raise HttpError(422, "Scrivi il motivo della modifica del saldo")
    if (delta is None) == (new_balance is None):
        raise HttpError(422, "Indica di quanto cambia il saldo oppure il saldo nuovo")
    if card.gift_service_id:
        raise HttpError(422, "Si modifica il saldo solo delle carte a importo")
    if mark_expired_if_past(card):
        raise HttpError(422, "Gift card scaduta: il saldo non si può modificare")
    with transaction.atomic():
        card = GiftCard.objects.select_for_update().get(pk=card.pk)
        if card.payment_status != GiftCard.PaymentStatus.PAID:
            raise HttpError(422, "Gift card non ancora pagata: incassala prima di modificarne il saldo")
        if card.status not in (GiftCard.Status.ACTIVE, GiftCard.Status.REDEEMED):
            raise HttpError(422, "Gift card non attiva")
        if new_balance is not None:
            delta = Decimal(str(new_balance)) - card.balance
        delta = Decimal(str(delta)).quantize(Decimal("0.01"))
        if delta == 0:
            raise HttpError(422, "Il saldo è già questo")
        balance = card.balance + delta
        if balance < 0:
            raise HttpError(422, f"Il saldo non può scendere sotto zero (oggi è € {card.balance})")
        if balance > MAX_MONEY or card.initial_value + delta > MAX_MONEY:
            raise HttpError(422, "Saldo fuori scala")
        card.balance = balance
        card.initial_value = max(card.initial_value + delta, balance)
        card.status = GiftCard.Status.ACTIVE if balance > 0 else GiftCard.Status.REDEEMED
        card.sessions_left = 1 if balance > 0 else 0
        card.save(update_fields=["balance", "initial_value", "status", "sessions_left"])
        GiftCardAdjustment.objects.create(
            salon=salon, gift_card=card, delta=delta, balance_after=balance, note=note[:255],
            created_by=actor,
        )
        log_activity(
            salon,
            "giftcard.adjusted",
            f"Saldo gift card {card.code} modificato: {'+' if delta > 0 else '−'}€{abs(delta)}, "
            f"saldo €{balance} ({note[:120]})",
            actor=actor,
            payload={"gift_card_id": card.id, "delta": str(delta), "balance": str(balance), "note": note[:255]},
        )
    return card


def gift_card_movements(card) -> list[dict]:
    """Lo storico della carta, dal più vecchio: carichi, utilizzi, modifiche, annullamento.

    - `load`: la carta venduta o ricaricata in cassa (le righe di vendita della
      carta).
    - `issued`: il valore con cui è nata, se non è passato dalla cassa (carta
      importata, premio fedeltà, creata a mano). C'è anche se poi la carta è
      stata ricaricata: con gli 80 € portati dal gestionale di prima e 500
      caricati qui, lo storico ne faceva vedere 500 e il saldo era 580.
    - `use`: i pagamenti fatti con la carta (negativi).
    - `adjust`: le modifiche manuali, col motivo.
    - `cancel`: l'annullamento, col motivo.
    `amount` è il movimento sul saldo (positivo = credito in più).
    """
    rows = []
    loads = list(
        SaleLine.objects.filter(gift_card=card).select_related("sale").order_by("sale__created_at", "id")
    )
    for line in loads:
        rows.append({"at": line.sale.created_at, "kind": "load", "amount": line.amount,
                     "note": "", "sale_id": line.sale_id})
    adjustments = list(card.adjustments.select_related("created_by"))
    issued = (
        card.initial_value
        - sum((line.amount for line in loads), Decimal("0.00"))
        - sum((a.delta for a in adjustments), Decimal("0.00"))
    )
    if issued or not loads:
        rows.append({"at": card.created_at, "kind": "issued", "amount": issued, "note": "", "sale_id": None})
    for payment in Payment.objects.filter(gift_card=card).order_by("created_at", "id"):
        rows.append({"at": payment.created_at, "kind": "use", "amount": -payment.amount,
                     "note": "", "sale_id": payment.sale_id})
    for adj in adjustments:
        who = adj.created_by.get_full_name() if adj.created_by else ""
        rows.append({"at": adj.created_at, "kind": "adjust", "amount": adj.delta,
                     "note": adj.note, "sale_id": None, "by": who or ""})
    if card.status == GiftCard.Status.CANCELLED and card.cancelled_at:
        rows.append({"at": card.cancelled_at, "kind": "cancel", "amount": None,
                     "note": card.cancel_reason, "sale_id": None})
    rows.sort(key=lambda r: r["at"])
    return rows
