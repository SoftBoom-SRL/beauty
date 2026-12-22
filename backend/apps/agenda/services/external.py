"""Una visita cambiata su un altro gestionale (Treatwell): qui segue, senza scrivere alla cliente.

L'avvisa chi l'ha cambiata, quindi niente messaggi e niente «torna indietro»
sulla postazione, che non ha fatto niente; il registro lo scrive chi chiama, che
sa dove è successo. Tutto il resto è quello di un gesto del salone
(`transitions`, `appointments.move_appointment`): caparra e suo link di
pagamento, affidabilità, posti liberati per la lista d'attesa. E un messaggio di
qui ancora trattenuto non deve raccontare la visita di prima: partiva la conferma
per le 10 di una visita spostata là alle 15, o già annullata (06-30 della
revisione del 22/12/2026).

Da chiamare dentro la transazione, col lock del salone e la visita appena riletta.
"""

import datetime as dt

from django.db import transaction
from django.utils import timezone

from apps.core.services import held_events, supersede_events

from ..models import Appointment, AppointmentService
from .deposit_holds import realign_deposit_due, schedule_deposit_hold
from .deposits import close_deposit_link_after_commit, send_deposit_link, shrink_deposit_to_total
from .freed_slots import _appointment_spans, _slot_knowledge, _sync_freed_slots
from .messages import _CLIENT_EVENTS, _withdraw_deposit_messages, appointment_event_key, emit_appointment_event
from .refunds import settle_deposit_refund

Status = Appointment.Status
Deposit = Appointment.DepositStatus


def _held_messages(appointment: Appointment) -> list:
    held = held_events(appointment.salon, appointment_event_key(appointment.id), lock=True)
    return [event for event in held if event.event_type in _CLIENT_EVENTS]


def _refresh_reliability(appointment: Appointment) -> None:
    from apps.clients.services import recompute_reliability  # lazy: è dell'anagrafica

    recompute_reliability(appointment.client)


def _close(appointment: Appointment, status: str, reason: str, *, paid_deposit: str) -> None:
    before = _appointment_spans(appointment)
    knowledge = _slot_knowledge(appointment, before)
    appointment.status = status
    appointment.cancel_reason = reason
    fields = ["status", "cancel_reason", "updated_at"]
    if appointment.deposit_status == Deposit.PAID:
        appointment.deposit_status = paid_deposit
        fields.append("deposit_status")
    appointment.save(update_fields=fields)
    supersede_events(_held_messages(appointment))
    if appointment.deposit_status == Deposit.REQUIRED:
        # Restava pagabile, per una visita che non c'è più.
        _withdraw_deposit_messages(appointment)
        close_deposit_link_after_commit(appointment)
    _sync_freed_slots(appointment, before, {}, knowledge)


def cancelled_elsewhere(appointment: Appointment, *, reason: str) -> None:
    """Annullata là. Non sappiamo chi ha annullato: la caparra pagata si rimborsa, senza penale."""
    _close(appointment, Status.CANCELLED, reason, paid_deposit=Deposit.REFUND_DUE)
    if appointment.deposit_status == Deposit.REFUND_DUE:
        # Come per una visita annullata qui: il rimborso si tenta subito, a lock
        # rilasciato perché è una chiamata a Stripe, e se non riesce il registro lo
        # dice. Restava «da rimborsare» senza che nessuno ci provasse (02-06).
        transaction.on_commit(lambda: settle_deposit_refund(appointment), robust=True)


def no_show_elsewhere(appointment: Appointment, *, reason: str) -> None:
    """Segnata là come no-show: caparra trattenuta e affidabilità, come in `transitions.mark_no_show`."""
    _close(appointment, Status.NO_SHOW, reason, paid_deposit=Deposit.FORFEITED)
    _refresh_reliability(appointment)


def restored_elsewhere(appointment: Appointment) -> None:
    """Annullata (o segnata no-show) là per sbaglio, e rimessa: torna com'era prima di quel gesto."""
    was_no_show = appointment.status == Status.NO_SHOW
    appointment.status = Status.CONFIRMED
    appointment.cancel_reason = ""
    # Una caparra già rimborsata resta rimborsata.
    if appointment.deposit_status == (Deposit.FORFEITED if was_no_show else Deposit.REFUND_DUE):
        appointment.deposit_status = Deposit.PAID
    unpaid = appointment.deposit_status == Deposit.REQUIRED
    if unpaid:
        # Il link di prima è chiuso: senza, la cliente non può più pagare e il
        # posto si libererebbe da solo (vedi `deposit_holds.restore_released`).
        appointment.deposit_payment_link = ""
    appointment.save(
        update_fields=["status", "cancel_reason", "deposit_status", "deposit_payment_link", "updated_at"]
    )
    if was_no_show:
        _refresh_reliability(appointment)
    if unpaid and appointment.start > timezone.now():
        schedule_deposit_hold(appointment)
        transaction.on_commit(lambda: send_deposit_link(appointment))
    # L'orario è di nuovo occupato: l'annuncio alla lista d'attesa non deve partire.
    _sync_freed_slots(appointment, {}, _appointment_spans(appointment))


def changed_elsewhere(appointment: Appointment, *, start: dt.datetime, items: list[AppointmentService]) -> None:
    """Orario, operatrici, servizi e durate com'è adesso là.

    `items`: tutte le righe della visita, nell'ordine, con i valori nuovi non
    ancora salvati.
    """
    stored = {item.pk: item for item in appointment.items.all()}
    before = _appointment_spans(appointment)
    services_before = [item.service_id for item in stored.values()]
    total_before = appointment.total_price
    knowledge = _slot_knowledge(appointment, before)
    for item in items:
        was = stored[item.pk]
        changed = [
            name for name in ("service_id", "operator_id", "duration_min", "soak_min", "price")
            if getattr(item, name) != getattr(was, name)
        ]
        if changed:
            item.save(update_fields=[name.removesuffix("_id") for name in changed])
    appointment.start = start
    appointment.operator = items[0].operator  # la principale è quella del primo servizio
    fields = ["start", "operator", "updated_at"]
    if realign_deposit_due(appointment):
        fields.append("deposit_due_at")
    appointment.save(update_fields=fields)
    shrink_deposit_to_total(appointment, total_before=total_before)
    if _held_messages(appointment):
        # La cliente non ha ancora saputo niente di prima: riceve un messaggio solo, giusto.
        emit_appointment_event(appointment, "appointment.updated")
    _sync_freed_slots(
        appointment, before, _appointment_spans(appointment), knowledge, services_before=services_before
    )
