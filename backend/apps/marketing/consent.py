"""Consenso marketing: registrarlo quando la cliente lo dà o lo revoca, e farlo valere sugli invii.

La revoca vale anche per quello che è già in coda (GDPR art. 7.3): la
cliente esce dagli invii non ancora partiti e Yourang riceve CONSENT_EVENT per
quelli che ha già in mano. La scheda cliente (clients) chiama
`marketing_consent_changed` e `drop_from_pending_sends` da qui, cercandole a
ogni salvataggio (`clients.profiles.notify_marketing`). Stava in services.py
e, per la registrazione dall'app, dentro l'endpoint di api.py.
"""

from django.db import transaction
from django.utils import timezone

from apps.clients.models import Client
from apps.core.models import OutboxEvent
from apps.core.services import emit_event, log_activity

from .communications import SEND_EVENT

# Consenso marketing cambiato: {client_id, phone, lang, marketing}. Con
# marketing=false Yourang toglie la cliente anche dagli invii che ha già.
CONSENT_EVENT = "client.marketing_consent"


def drop_from_pending_sends(client) -> int:
    """Toglie la cliente dagli invii marketing non ancora consegnati (07-03).

    I destinatari si fissano quando si preme «Programma»: la cliente che
    revocava il consenso il martedì riceveva comunque il sabato la promozione
    programmata il lunedì (GDPR art. 7.3). Si riscrivono tutti gli invii
    ancora in coda, anche quelli in attesa di un ritentativo: se il primo
    tentativo era arrivato, Yourang scarta il ritentativo per la sua
    Idempotency-Key e togliere un destinatario non cambia niente; se non era
    arrivato, parte senza di lei. Quello che Yourang ha già in mano lo copre
    CONSENT_EVENT. Ritorna quanti invii sono stati toccati.
    """
    touched = 0
    with transaction.atomic():
        # Sotto lock: il worker che prende in carico l'evento aspetta la
        # riscrittura, oppure l'ha già preso e qui non compare più.
        events = OutboxEvent.objects.select_for_update().filter(
            salon_id=client.salon_id,
            event_type=SEND_EVENT,
            status=OutboxEvent.Status.PENDING,
        )
        for event in events:
            payload = dict(event.payload or {})
            ids = payload.get("client_ids") or []
            if client.id not in ids:
                continue
            payload["client_ids"] = [cid for cid in ids if cid != client.id]
            langs = dict(payload.get("langs") or {})
            langs.pop(str(client.id), None)
            payload["langs"] = langs
            event.payload = payload
            event.save(update_fields=["payload"])
            touched += 1
    return touched


def consent_payload(client, accepted: bool) -> dict:
    """Il payload di CONSENT_EVENT: {client_id, phone, lang, marketing} (+ channels).

    `channels` ({whatsapp, email, sms, phone}: bool) c'è solo per chi ha
    scelto almeno un canale (apps.consents): per tutte le altre clienti
    l'evento resta identico a prima. Yourang combina: un canale vale se
    `marketing` è vero e il canale non è spento.
    """
    payload = {
        "client_id": client.id,
        "phone": client.phone,
        "lang": client.lang,
        "marketing": bool(accepted),
    }
    from apps.consents.preferences import stored_channels  # lazy: evita cicli

    channels = stored_channels(client)
    if channels is not None:
        payload["channels"] = channels
    return payload


def _record_event(client, accepted: bool, *, source: str, actor, ip) -> None:
    """Il cambio del consenso principale nel registro dei consensi (apps.consents)."""
    from apps.consents.preferences import record_event  # lazy: evita cicli

    record_event(client, "marketing", accepted, source=source, actor=actor, ip=ip)


def marketing_consent_changed(client, accepted: bool, *, source: str = "", actor=None, ip=None) -> None:
    """Da chiamare dopo aver salvato il consenso marketing di una cliente.

    La revoca vale anche per ciò che è già in coda: la cliente esce dagli invii
    non ancora partiti, e Yourang riceve CONSENT_EVENT per quelli che ha già in
    mano. Anche il consenso ridato si notifica, così Yourang toglie il blocco.
    Il cambio finisce anche nel registro dei consensi; `source` dice da dove
    arriva (vuoto: dalla scheda cliente o dal modulo contatti, che non lo
    dicono).
    """
    if not accepted:
        drop_from_pending_sends(client)
    _record_event(client, accepted, source=source, actor=actor, ip=ip)
    # Una scheda senza numero e mai collegata a Yourang là non esiste: un
    # evento con il telefono vuoto non saprebbe a chi togliere o ridare il
    # blocco. Se invece il contatto c'era (numero tolto dopo), l'evento parte:
    # Yourang lo ritrova dal suo id.
    if not client.phone and not client.yourang_contact_id:
        return
    emit_event(client.salon, CONSENT_EVENT, consent_payload(client, accepted))


def channels_changed(client) -> None:
    """Preferenze per canale cambiate (apps.consents): Yourang riceve lo stesso evento del consenso.

    Il consenso principale non cambia e la cliente non esce dagli invii in
    coda: le comunicazioni non hanno un canale proprio, e il canale lo sceglie
    Yourang, che con `channels` sa quali sono spenti.
    """
    if not client.phone and not client.yourang_contact_id:
        return
    accepted = bool((client.consents or {}).get("marketing"))
    emit_event(client.salon, CONSENT_EVENT, consent_payload(client, accepted))


def record_marketing_consent(salon, client, accepted: bool, *, source: str = "app", actor=None, ip=None) -> None:
    """La cliente dà o revoca il consenso marketing: lo si scrive con la data e lo si notifica.

    Di serie dall'app; la sezione consensi (apps.consents) la chiama anche per
    lo staff e per la firma di un modulo marketing, con la sua `source`.
    """
    now = timezone.now().isoformat()
    with transaction.atomic():
        # Gli altri consensi si rileggono sotto lock: la scheda di `client` è
        # quella dell'inizio della richiesta, e riscrivendoli tutti da lì
        # tornava l'autorizzazione all'addebito che la reception aveva tolto
        # un istante prima (07-12 della revisione del 22/12/2026).
        stored = Client.objects.select_for_update().values_list("consents", flat=True).get(pk=client.pk)
        consents = dict(stored or {})
        was_accepted = bool(consents.get("marketing"))
        consents["marketing"] = bool(accepted)
        # Si tiene traccia di QUANDO: il consenso va dimostrato, e la revoca pure.
        if accepted:
            consents["marketing_at"] = now
            consents.pop("marketing_revoked_at", None)
        else:
            consents["marketing_revoked_at"] = now
            consents["marketing_at"] = ""
        client.consents = consents
        client.save(update_fields=["consents"])
        # La revoca vale anche per le campagne già programmate o in coda (07-03):
        # si ripete a ogni revoca, perché la cliente può essere finita in un invio
        # anche quando il consenso era stato tolto da un'altra parte.
        if not accepted or not was_accepted:
            marketing_consent_changed(client, bool(accepted), source=source, actor=actor, ip=ip)
        log_activity(
            salon,
            "client.consent_updated",
            f"{client.full_name}: consenso marketing "
            + ("concesso" if accepted else "revocato"),
            actor=actor,
            payload={"client_id": client.id, "marketing": bool(accepted)},
        )
