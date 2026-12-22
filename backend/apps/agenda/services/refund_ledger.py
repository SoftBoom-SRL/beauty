"""Conti dei rimborsi Stripe: stati e somme in centesimi.

Funzioni pure sul dizionario dei rimborsi di un pagamento, una voce per id di
rimborso: `Appointment.deposit_refunds` per la caparra, `ShopOrder.stripe_refunds`
per un ordine del negozio online. Euro e centesimi si convertono con
`common.money`. Le usa anche sales per sapere quanta caparra resta in cassa
(`deposit_retained`) e quanto esce dall'incasso del giorno
(`sync_deposit_refunds`), e il negozio per lo stato dei suoi ordini
(`shop.orders.record_refund`).
"""


# Stati Stripe di un rimborso: solo «succeeded» è denaro tornato alla cliente.
REFUND_DONE = "succeeded"
REFUND_IN_FLIGHT = ("pending", "requires_action")
# Rimborsi che non restituiranno niente: il denaro resta (o torna) al salone.
REFUND_GONE = ("failed", "canceled")
# Voce del dizionario con il totale restituito dichiarato da
# `charge.refunded`, che non porta l'id del singolo rimborso: vale come
# soglia minima. Prima non si salvava, e l'evento successivo la dimenticava.
REFUND_FLOOR_KEY = "charge.refunded"
# Un aggiornamento non può riportare indietro un rimborso: Stripe non garantisce
# l'ordine degli eventi, e un `refund.created` «pending» arrivato in ritardo
# faceva tornare «in corso» un rimborso già riuscito (05-14). Da riuscito si
# può ancora passare a fallito: Stripe lo fa, di rado.
_REFUND_STATUS_RANK = {"pending": 0, "requires_action": 0, "succeeded": 1, "failed": 2, "canceled": 2}


def _with_refund(
    refunds: dict, *, refund_id: str = "", cents: int = 0, status: str = REFUND_DONE, floor_cents: int = 0
) -> tuple[dict, bool]:
    """I rimborsi registrati più quello che dice un evento: (dizionario nuovo, evento già superato).

    Una voce per id: lo stesso evento ripetuto non conta due volte e un
    aggiornamento (pending → succeeded, oppure → failed) corregge quello di
    prima, ma non lo riporta indietro (vedi `_REFUND_STATUS_RANK`): in quel
    caso il secondo valore è True. `floor_cents` è il totale di `charge.refunded`,
    che non porta l'id del singolo rimborso: si conserva il massimo visto.
    """
    refunds = dict(refunds or {})
    outdated = False
    if refund_id:
        known = refunds.get(refund_id) or {}
        rank = _REFUND_STATUS_RANK.get(status or "", 0)
        if known and _REFUND_STATUS_RANK.get(known.get("status") or "", 0) > rank:
            outdated = True
        else:
            refunds[refund_id] = {**known, "amount_cents": int(cents or 0), "status": status}
    if floor_cents:
        floor = refunds.get(REFUND_FLOOR_KEY) or {}
        if int(floor_cents) > int(floor.get("amount_cents") or 0):
            refunds[REFUND_FLOOR_KEY] = {"amount_cents": int(floor_cents), "status": "floor"}
    return refunds, outdated


def _refund_sums(refunds: dict) -> tuple[int, int, int, int]:
    """Centesimi dei rimborsi registrati: (riusciti, in volo, falliti, pavimento)."""
    done = in_flight = gone = 0
    for key, row in (refunds or {}).items():
        if key == REFUND_FLOOR_KEY:
            continue
        cents = int(row.get("amount_cents") or 0)
        status = row.get("status") or ""
        if status == REFUND_DONE:
            done += cents
        elif status in REFUND_IN_FLIGHT:
            in_flight += cents
        elif status in REFUND_GONE:
            gone += cents
    floor = int(((refunds or {}).get(REFUND_FLOOR_KEY) or {}).get("amount_cents") or 0)
    return done, in_flight, gone, floor


def _refunds_done_cents(refunds: dict) -> int:
    """Centesimi davvero tornati alla cliente.

    Dei rimborsi con id contano i riusciti. Il totale dichiarato da
    `charge.refunded` (`REFUND_FLOOR_KEY`) copre anche quelli fatti dalla
    dashboard Stripe, che arrivano solo da lì; ma non si sa se Stripe ci conti
    anche i rimborsi ancora in volo, e resta il massimo visto anche dopo un
    rimborso fallito. Al pavimento si tolgono quindi quelli in volo e quelli
    falliti che hanno un id: contati come riusciti nel pavimento e poi di
    nuovo come in volo, un rimborso di dieci euro ancora in corso faceva
    detrarre alla cassa dieci euro invece di venti; e un rimborso fallito dopo
    il pavimento lasciava la caparra «rimborsata» con i soldi al salone.
    Con una riga per ogni rimborso (Stripe manda sempre refund.created e
    refund.updated) il conto torna in tutti e due i casi.
    """
    done, in_flight, gone, floor = _refund_sums(refunds)
    return max(done, floor - in_flight - gone)


def _refunds_committed_cents(refunds: dict) -> int:
    """Centesimi restituiti o in via di restituzione (vedi `_refunds_done_cents`)."""
    done, in_flight, gone, floor = _refund_sums(refunds)
    return max(done + in_flight, floor - gone)


def _refund_moves(refunds: dict) -> dict[str, int]:
    """Centesimi usciti dalla cassa, uno per rimborso riuscito: {id: centesimi}.

    La parte del pavimento non spiegata dalle righe riuscite, al netto dei
    rimborsi ancora in volo o falliti (`_refunds_done_cents`), sta sotto
    `REFUND_FLOOR_KEY`: un rimborso in corso non esce dalla cassa prima di
    essere avvenuto.
    """
    moves = {}
    for key, row in (refunds or {}).items():
        if key == REFUND_FLOOR_KEY or (row.get("status") or "") != REFUND_DONE:
            continue
        cents = int(row.get("amount_cents") or 0)
        if cents > 0:
            moves[key] = cents
    unexplained = _refunds_done_cents(refunds) - sum(moves.values())
    if unexplained > 0:
        moves[REFUND_FLOOR_KEY] = unexplained
    return moves


def _failed_refunds(refunds: dict) -> int:
    """Quanti tentativi di rimborso non sono riusciti: fa parte della chiave di quello dopo."""
    return sum(1 for row in (refunds or {}).values() if (row.get("status") or "") in REFUND_GONE)
