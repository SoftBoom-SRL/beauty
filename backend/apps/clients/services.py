"""Aggregati e facts della cliente: quello che l'anagrafica offre alle altre app.

`client_facts` è il dizionario standard usato da `common.conditions.evaluate`
per le regole E/O (deposito in core.DepositRule, filtri delle automazioni):
l'agenda lo importa da qui e i test lo patchano qui, quindi resta in questo
modulo. Qui stanno anche le due regole di conteggio che le altre schermate
devono ripetere uguali: le visite contate per GIORNO (`visit_days`) e
l'affidabilità calcolata dai no-show e dagli annullamenti tardivi
(`reliability_basis`, `recompute_reliability`). Le letture da sales e agenda
importano i loro modelli pigramente, dentro le funzioni: clients non importa le
altre app di dominio a livello di modulo. Il resto dell'anagrafica sta nei
moduli accanto (fields, search, importer, …).
"""

import datetime as dt
from collections import defaultdict
from decimal import Decimal

from django.db.models import Count, F, Max, Min, Q, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone

from apps.core.services import log_activity
from common.days import day_bounds

from .models import Client

# Righe di vendita che da sole non fanno una visita: chi compra un buono da
# regalare o un pacchetto di sedute paga al banco, ma in poltrona non si è
# seduta. Vedi `_counter_visits`.
NOT_A_VISIT_LINES = ("gift_card", "package", "membership")

# Affidabilità: si parte da 100 e ogni giorno con un no-show negli ultimi 12
# mesi toglie 25 punti, ogni giorno con un annullamento tardivo 10. Era un
# numero scritto a mano che nessuno aggiornava: la cliente che saltava tre
# appuntamenti restava a 100 e le regole caparra («affidabilità sotto 60») non
# scattavano mai.
RELIABILITY_MONTHS = 12
NO_SHOW_PENALTY = 25
LATE_CANCEL_PENALTY = 10


# ---- Visite: un giorno, non un appuntamento ------------------------------------


def _billed_sales(client: Client):
    """Le vendite della cliente che sono spesa per servizi e prodotti.

    Dal 18/09 caparra e addebito no-show sono vendite anche loro, e venivano
    contate come tali: servizio da 100 con caparra da 30 dava 2 visite e 130 €
    spesi, la caparra rimborsata di una prenotazione annullata una visita mai
    fatta, il no-show addebitato una visita. Le due vendite restano nella cassa
    e nello storico; qui no.
    """
    from apps.sales.models import Sale  # lazy

    return _billed(Sale.objects.filter(client=client))


def _billed(sales):
    """`_billed_sales` su un insieme qualunque di vendite (di una cliente, di un salone)."""
    from apps.sales.models import Sale  # lazy

    return (
        sales
        # La vendita-caparra è l'anticipo di un conto che, al checkout, la
        # contiene già per intero (`deposit_deducted`): sommarla la conta due
        # volte. Se la visita non c'è stata, non è comunque una spesa per
        # servizi ricevuti.
        .filter(deposit_appointment__isnull=True)
        # L'addebito no-show è l'unica vendita al banco agganciata a un
        # appuntamento (sales.services._money_sale): una penale, non un conto.
        .exclude(kind=Sale.Kind.POS, appointment__isnull=False)
    )


def _counter_visits(billed):
    """I passaggi al banco (vendite senza appuntamento) che sono visite.

    Una gift card comprata al banco è un incasso, non una visita: chi regala un
    buono non si è seduto in poltrona. Contarla gonfiava le visite e con esse
    le regole caparra («sotto le N visite chiedi la caparra»), che vedevano come
    abituale chi in salone non c'era mai stata. Lo stesso vale per un pacchetto
    di sedute pagato in anticipo: le visite saranno le sedute, non l'acquisto.
    L'incasso invece resta nella spesa totale: quei soldi il salone li ha presi.

    Nemmeno l'ordine del negozio online (`apps.shop`, vendita senza
    appuntamento) è una visita: la cliente l'ha pagato da casa, e la data della
    vendita è quella del pagamento, non di un passaggio in salone. Contarlo
    toglieva il segno «Nuova» e la caparra «Prima visita» a chi in salone non
    era mai venuta.
    """
    counter = billed.filter(appointment__isnull=True, shop_order__isnull=True)
    not_visits = (
        counter.annotate(
            lines_total=Count("lines"),
            other_lines=Count("lines", filter=Q(lines__line_type__in=NOT_A_VISIT_LINES)),
        )
        .filter(lines_total__gt=0, lines_total=F("other_lines"))
        .values_list("id", flat=True)
    )
    return counter.exclude(id__in=list(not_visits))


def _days(queryset, field: str) -> tuple[set, dt.datetime | None]:
    """I giorni (nel fuso del salone) di `field` e l'istante più recente, in una query."""
    rows = (
        queryset.order_by()
        .annotate(day=TruncDate(field))
        .values("day")
        .annotate(last=Max(field))
    )
    days, last = set(), None
    for row in rows:
        days.add(row["day"])
        if last is None or row["last"] > last:
            last = row["last"]
    return days, last


def visit_days(client: Client, *, counter_sales: bool = True) -> tuple[set, dt.datetime | None]:
    """I giorni in cui la cliente è venuta in salone, e l'ultima volta che c'è stata.

    Un giorno conta se ha almeno una visita chiusa (la cliente è passata in
    poltrona e il conto è chiuso; valgono anche quelle arrivate chiuse da
    Yourang, che una vendita non ce l'hanno) o un passaggio al banco. Si
    contano i GIORNI, non gli appuntamenti: mani e piedi in contemporanea con
    due operatrici sono due appuntamenti ma una visita sola, e contarli a parte
    raddoppiava le visite di chi prenota più servizi insieme — con le regole
    caparra («sotto le 3 visite») che la davano per abituale dopo un pomeriggio.

    `counter_sales=False` lascia fuori le vendite al banco: lo storico di chi
    non ha il permesso «vendite» non le mostra, e il conteggio resta quello
    delle visite che vede.
    """
    from apps.agenda.models import Appointment  # lazy

    closed = Appointment.objects.filter(client=client, status=Appointment.Status.CLOSED)
    days, last = _days(closed, "start")
    if counter_sales:
        counter_days, counter_last = _days(_counter_visits(_billed_sales(client)), "created_at")
        days |= counter_days
        if counter_last is not None and (last is None or counter_last > last):
            last = counter_last
    return days, last


def new_client_badge_on(salon) -> bool:
    """Il titolare ha acceso il segno «Nuova» (`SalonSettings.new_client_badge`)?

    Spento di serie: la regola delle visite conta quelle chiuse in cassa e i
    passaggi al banco, e un salone che usa solo l'agenda (o che ha importato la
    rubrica) vedrebbe «Nuova» su tutte le clienti di sempre.
    """
    from apps.core.models import SalonSettings  # lazy

    return bool(SalonSettings.objects.filter(salon=salon).values_list("new_client_badge", flat=True).first())


def first_visit_days(salon, client_ids) -> dict[int, dt.date]:
    """{cliente: il primo giorno in cui è venuta in salone}, per tante clienti in due query.

    La stessa regola di `visit_days` (e quindi di `client_stats`, della regola
    caparra «Prima visita» e di `integrations.voice.is_new_client`): conta un
    giorno con una visita chiusa o con un passaggio al banco che sia una visita.
    Chi non compare non è mai venuta. Serve al segno «Nuova» dell'agenda e
    dell'elenco clienti, che lo chiedono per una pagina intera di righe:
    `visit_days` per ognuna farebbe due query a riga.
    """
    from apps.agenda.models import Appointment  # lazy
    from apps.sales.models import Sale  # lazy

    ids = {cid for cid in client_ids if cid}
    if not ids:
        return {}
    firsts: dict[int, dt.datetime] = {}
    closed = (
        Appointment.objects.filter(salon=salon, client_id__in=ids, status=Appointment.Status.CLOSED)
        .order_by()
        .values("client_id")
        .annotate(first=Min("start"))
    )
    counter = (
        _counter_visits(_billed(Sale.objects.filter(salon=salon, client_id__in=ids)))
        .order_by()
        .values("client_id")
        .annotate(first=Min("created_at"))
    )
    for row in list(closed) + list(counter):
        when = row["first"]
        if when is not None and (row["client_id"] not in firsts or when < firsts[row["client_id"]]):
            firsts[row["client_id"]] = when
    return {cid: timezone.localdate(when) for cid, when in firsts.items()}


def never_visited(salon):
    """Q delle clienti mai venute in salone (`first_visit_days` vuoto): il filtro «Nuove»."""
    from apps.agenda.models import Appointment  # lazy
    from apps.sales.models import Sale  # lazy

    closed = Appointment.objects.filter(salon=salon, status=Appointment.Status.CLOSED).values("client_id")
    counter = _counter_visits(_billed(Sale.objects.filter(salon=salon, client__isnull=False))).values(
        "client_id"
    )
    return ~Q(id__in=closed) & ~Q(id__in=counter)


def visits_ahead(client: Client):
    """Gli appuntamenti ancora da fare della cliente, da oggi in poi (queryset)."""
    from apps.agenda.models import Appointment  # lazy

    return Appointment.objects.filter(
        client=client, status__in=Appointment.OPEN_STATUSES, start__gte=day_bounds(timezone.localdate())[0]
    )


def client_stats(client: Client) -> dict:
    """Aggregati della cliente: visite, spesa totale, ultima visita.

    Visite = giorni con una visita chiusa o un passaggio al banco
    (`visit_days`). Spesa = conti delle visite e vendite al banco, senza
    caparre né penali no-show (`_billed_sales`). Le regole caparra leggono
    questi numeri (`client_facts`): «Prima visita» (visite < 1) smetteva di
    chiedere la caparra dopo la prima caparra pagata, a chi in salone non era
    ancora venuta.

    La spesa è denaro: quello che si paga con una carta era già contato quando
    la carta è stata comprata o caricata. Il pacchetto da 450 € e le sue dieci
    sedute davano 900 €, e la regola «speso sotto 500 €» smetteva di chiedere la
    caparra a chi ne aveva dati 300. Un buono ricevuto in regalo o vinto con la
    fedeltà non è denaro suo, e non lo è l'abbuono (07-02 della revisione del
    22/12/2026). Un conto lasciato da saldare invece conta: quanto manca lo
    dice «Da saldare», accanto.
    """
    from apps.sales.models import Payment, SaleRefund  # lazy

    billed = _billed_sales(client)
    days, last = visit_days(client)
    sums = billed.aggregate(total=Sum("total"), written_off=Sum("written_off"))
    by_card = Payment.objects.filter(
        sale__in=billed, method=Payment.Method.GIFT_CARD
    ).aggregate(total=Sum("amount"))["total"]
    # Un ordine online rimborsato in un giorno successivo resta una vendita (la
    # cassa del giorno del pagamento non cambia), ma i soldi la cliente li ha
    # riavuti: prima la vendita si cancellava e la spesa scendeva da sola.
    zero = Decimal("0")
    refunded = SaleRefund.objects.filter(sale__in=billed).aggregate(total=Sum("amount"))["total"] or zero
    return {
        "visits": len(days),
        "total_spent": (sums["total"] or zero) - (sums["written_off"] or zero) - (by_card or zero) - refunded,
        "last_visit": last,
    }


# ---- Affidabilità: calcolata, non scritta a mano -----------------------------


def reliability_since(today: dt.date | None = None) -> dt.date:
    """Il primo giorno che conta per l'affidabilità: lo stesso giorno di un anno fa."""
    today = today or timezone.localdate()
    try:
        return today.replace(year=today.year - 1)
    except ValueError:  # 29 febbraio
        return today.replace(year=today.year - 1, day=28)


def reliability_score(no_shows: int, late_cancellations: int) -> int:
    """100 − 25 per ogni no-show − 10 per ogni annullamento tardivo, fra 0 e 100."""
    score = 100 - NO_SHOW_PENALTY * no_shows - LATE_CANCEL_PENALTY * late_cancellations
    return max(0, min(100, score))


def _penalty_rows(appointments):
    """(cliente, giorno, stato) di no-show e annullamenti tardivi: il giorno nel fuso del salone."""
    from apps.agenda.models import Appointment  # lazy

    return (
        appointments.filter(
            Q(status=Appointment.Status.NO_SHOW)
            | Q(status=Appointment.Status.CANCELLED, cancelled_late=True)
        )
        .order_by()
        .annotate(day=TruncDate("start"))
        .values_list("client_id", "day", "status")
    )


def penalty_days(rows, since: dt.date | None = None) -> tuple[set, set]:
    """(giorni con un no-show, giorni con un annullamento tardivo) da `_penalty_rows`.

    Ogni giorno conta una volta, come le visite: la cliente che salta mani e
    piedi prenotati in contemporanea con due operatrici ha mancato UN
    appuntamento con il salone, non due. E un giorno con un no-show non pesa
    anche come annullamento tardivo, se uno dei due servizi era stato disdetto
    all'ultimo. `since` lascia fuori i giorni prima di quella data.
    """
    no_show, late = set(), set()
    for _client_id, day, status in rows:
        if since is not None and day < since:
            continue
        (no_show if status == "no_show" else late).add(day)
    return no_show, late - no_show


def reliability_basis(client: Client, today: dt.date | None = None) -> dict:
    """L'affidabilità della cliente e da dove viene.

    → {"score", "no_shows", "late_cancellations", "since"}: i due conteggi sono
    i GIORNI degli ultimi 12 mesi (da `since`), quelli che tolgono punti.
    """
    from apps.agenda.models import Appointment  # lazy

    since = reliability_since(today)
    rows = _penalty_rows(Appointment.objects.filter(client=client))
    no_show, late = penalty_days(rows, since)
    return {
        "score": reliability_score(len(no_show), len(late)),
        "no_shows": len(no_show),
        "late_cancellations": len(late),
        "since": since,
    }


def recompute_reliability(client: Client, *, actor=None, log: bool = True) -> int:
    """Ricalcola e salva l'affidabilità della cliente; ritorna il punteggio.

    Si chiama quando una visita diventa no-show o annullata in ritardo, e
    quando torna indietro da quegli stati (agenda: transizioni e «torna
    indietro»; sync Yourang). Scrive solo se il valore cambia, con un UPDATE
    della sola colonna: il salvataggio completo riscriverebbe la scheda letta
    prima, magari vecchia. Con `log` un punteggio cambiato finisce nel registro
    come `client.updated`: la scheda aperta su un'altra postazione si rilegge e
    non resta col numero di prima.
    """
    score = reliability_basis(client)["score"]
    changed = Client.objects.filter(pk=client.pk).exclude(reliability=score).update(reliability=score)
    client.reliability = score
    if changed and log:
        log_activity(
            client.salon,
            "client.updated",
            f"Affidabilità di {client.full_name}: {score}/100",
            actor=actor,
            payload={"client_id": client.id, "fields": ["reliability"], "reliability": score},
        )
    return score


def recompute_salon_reliability(salon, today: dt.date | None = None) -> int:
    """Ricalcola l'affidabilità di tutte le schede del salone; ritorna quante sono cambiate.

    Serve dopo un import (no-show e annullamenti arrivati da un altro
    gestionale) e una volta al giorno: un no-show di tredici mesi fa non conta
    più, ma nessun gesto lo dice alla scheda. Una query per i no-show del
    salone e un UPDATE per ogni punteggio diverso: non una scrittura per
    cliente.
    """
    from apps.agenda.models import Appointment  # lazy

    since = reliability_since(today)
    rows = _penalty_rows(Appointment.objects.filter(salon=salon)).filter(day__gte=since)
    by_client: dict[int, list] = defaultdict(list)
    for row in rows:
        by_client[row[0]].append(row)
    by_score: dict[int, list[int]] = defaultdict(list)
    for client_id, client_rows in by_client.items():
        no_show, late = penalty_days(client_rows)
        by_score[reliability_score(len(no_show), len(late))].append(client_id)

    clients = Client.objects.filter(salon=salon)
    changed = clients.exclude(id__in=list(by_client)).exclude(reliability=100).update(reliability=100)
    for score, ids in by_score.items():
        changed += clients.filter(id__in=ids).exclude(reliability=score).update(reliability=score)
    if changed:
        cards = "1 scheda aggiornata" if changed == 1 else f"{changed} schede aggiornate"
        log_activity(
            salon,
            "client.reliability_recomputed",
            f"Affidabilità ricalcolata: {cards}",
            payload={"changed": changed},
        )
    return changed


# ---- Facts per le condizioni E/O ---------------------------------------------


def client_facts(client: Client) -> dict:
    """Facts standard per `common.conditions.evaluate` (regole deposito, automazioni).

    `reliability` è quella calcolata ora, non la colonna: un no-show uscito
    dalla finestra dei 12 mesi non deve far chiedere la caparra finché qualcuno
    non ricalcola. `noshow_count` e `latecancel_count` contano i giorni di
    sempre, con la stessa regola dell'affidabilità (un giorno, un no-show).
    Nessun dato → 0/[].
    """
    from apps.agenda.models import Appointment  # lazy

    stats = client_stats(client)
    rows = list(_penalty_rows(Appointment.objects.filter(client=client)))
    no_show_ever, late_ever = penalty_days(rows)
    no_show, late = penalty_days(rows, reliability_since())
    return {
        "reliability": reliability_score(len(no_show), len(late)),
        "categories": list(
            client.categories.order_by("order", "id").values_list("name", flat=True)
        ),
        "total_spent": stats["total_spent"],
        "visits": stats["visits"],
        "noshow_count": len(no_show_ever),
        "latecancel_count": len(late_ever),
        "deposit_always": client.deposit_always,
    }
