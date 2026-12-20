"""Preferenze marketing per canale e registro dei consensi (ConsentEvent).

La regola: `Client.consents.marketing` resta il cancello, i canali
restringono. Un canale è ammesso se il consenso principale c'è e la cliente
non l'ha spento; senza preferenze registrate (tutti i saloni di oggi) ogni
canale segue il consenso principale, come prima.

Il consenso principale si cambia sempre da `apps.marketing.consent`, che
toglie la cliente dagli invii in coda e avvisa Yourang: da qui lo si chiama,
non lo si riscrive. Le preferenze per canale viaggiano verso Yourang dentro lo
stesso evento del consenso (`client.marketing_consent`, campo `channels`).
"""

import ipaddress

from django.db import transaction
from ninja.errors import HttpError

from apps.clients.models import Client
from apps.core.services import log_activity

from .models import ConsentEvent, MarketingChannel, MarketingPreference

CHANNELS = tuple(MarketingChannel.values)
CHANNEL_LABELS = {
    MarketingChannel.WHATSAPP: "WhatsApp",
    MarketingChannel.EMAIL: "email",
    MarketingChannel.SMS: "SMS",
    MarketingChannel.PHONE: "telefono",
}


def clean_ip(value) -> str | None:
    """L'IP se è un indirizzo vero, altrimenti None.

    `ratelimit.client_ip` può dare «unknown» (nessun REMOTE_ADDR): nella colonna
    inet di PostgreSQL farebbe fallire il salvataggio, e con lui il modulo
    contatti, che deve rispondere sempre allo stesso modo.
    """
    try:
        return str(ipaddress.ip_address((value or "").strip()))
    except ValueError:
        return None


def record_event(client, kind: str, granted: bool, *, channel: str = "", document=None,
                 source: str = "", actor=None, ip=None, note: str = "") -> ConsentEvent:
    """Una riga del registro dei consensi. Append-only: nessuno la modifica dopo.

    `kind`: marketing | channel | document | privacy | reminders; `source` da
    dove arriva il cambio (dashboard, app, signature, import, form).
    """
    return ConsentEvent.objects.create(
        salon_id=client.salon_id,
        client=client,
        kind=kind,
        channel=channel,
        document=document,
        granted=bool(granted),
        source=source or "",
        actor=actor if (actor and getattr(actor, "pk", None)) else None,
        ip=clean_ip(ip),
        note=(note or "")[:300],
    )


def stored_channels(client) -> dict | None:
    """Le preferenze registrate, con i canali mancanti ammessi; None se non ce n'è nessuna.

    None distingue la cliente che non ha mai scelto (il comportamento di
    sempre) da quella che li ha lasciati tutti accesi: la prima non cambia il
    formato dell'evento verso Yourang.
    """
    rows = dict(
        MarketingPreference.objects.filter(client=client).values_list("channel", "allowed")
    )
    if not rows:
        return None
    return {channel: bool(rows.get(channel, True)) for channel in CHANNELS}


def main_marketing(client) -> bool:
    return bool((client.consents or {}).get("marketing"))


def channel_allowed(client, channel: str) -> bool:
    """La cliente può ricevere marketing su questo canale? Il consenso principale prima di tutto."""
    if not main_marketing(client):
        return False
    pref = MarketingPreference.objects.filter(client=client, channel=channel).first()
    return pref is None or pref.allowed


def channel_fields(clients) -> dict:
    """I canali marketing di più clienti per gli strumenti esterni (n8n, Make), in una query.

    {client_id: {"marketing_channels": {canale: bool}, "marketing_whatsapp": bool, …}}.
    `marketing_channels` è la scelta della cliente (tutti true se non ha mai
    scelto: il comportamento di sempre); `marketing_<canale>` è pronto da usare:
    consenso principale E canale ammesso, la stessa regola di
    `channel_allowed` e delle automazioni WhatsApp interne. Senza, il flusso
    esterno vedeva `marketing: true` e scriveva su WhatsApp a chi l'aveva
    spento (rilievo 25).
    """
    clients = list(clients)
    stored = {}
    rows = MarketingPreference.objects.filter(client_id__in=[c.id for c in clients]).values_list(
        "client_id", "channel", "allowed"
    )
    for client_id, channel, allowed in rows:
        stored.setdefault(client_id, {})[channel] = bool(allowed)
    out = {}
    for client in clients:
        prefs = stored.get(client.id, {})
        channels = {channel: prefs.get(channel, True) for channel in CHANNELS}
        main = main_marketing(client)
        fields = {"marketing_channels": channels}
        fields.update({f"marketing_{channel}": main and channels[channel] for channel in CHANNELS})
        out[client.id] = fields
    return out


def preferences_out(client) -> dict:
    stored = {
        p.channel: p
        for p in MarketingPreference.objects.filter(client=client)
    }
    main = main_marketing(client)
    channels = []
    for channel in CHANNELS:
        pref = stored.get(channel)
        allowed = pref.allowed if pref else True
        channels.append({
            "channel": channel,
            "allowed": allowed,
            "effective": main and allowed,
            "updated_at": pref.updated_at if pref else None,
        })
    consents = client.consents or {}
    return {
        "marketing": main,
        "marketing_at": consents.get("marketing_at") or None,
        "marketing_revoked_at": consents.get("marketing_revoked_at") or None,
        "channels": channels,
    }


def set_channels(salon, client: Client, channels: dict, *, source: str, actor=None, ip=None) -> list[str]:
    """Scrive le preferenze per canale; ritorna i canali cambiati.

    Ogni cambio va nel registro; se qualcosa è cambiato Yourang riceve
    l'evento del consenso con le preferenze aggiornate.
    """
    unknown = [c for c in channels if c not in CHANNELS]
    if unknown:
        raise HttpError(400, f"Canale non valido: {unknown[0]} (whatsapp, email, sms, phone)")
    changed = []
    with transaction.atomic():
        # Lock sulla scheda: due postazioni che cambiano lo stesso canale non
        # devono scrivere due righe (vincolo client+canale) né due eventi.
        Client.objects.select_for_update().filter(pk=client.pk).first()
        stored = {p.channel: p for p in MarketingPreference.objects.filter(client=client)}
        for channel, allowed in channels.items():
            allowed = bool(allowed)
            pref = stored.get(channel)
            before = pref.allowed if pref else True
            if pref is None:
                if allowed:
                    # Acceso e mai toccato: è già così, niente riga e niente evento.
                    continue
                MarketingPreference.objects.create(
                    salon=salon, client=client, channel=channel, allowed=False
                )
            elif before != allowed:
                pref.allowed = allowed
                pref.save(update_fields=["allowed", "updated_at"])
            else:
                continue
            changed.append(channel)
            record_event(
                client,
                ConsentEvent.Kind.CHANNEL,
                allowed,
                channel=channel,
                source=source,
                actor=actor,
                ip=ip,
            )
    if changed:
        from apps.marketing.consent import channels_changed  # lazy: i test lo sostituiscono

        channels_changed(client)
        labels = ", ".join(
            f"{CHANNEL_LABELS.get(c, c)} {'attivato' if channels[c] else 'revocato'}" for c in changed
        )
        log_activity(
            salon,
            "client.consent_updated",
            f"{client.full_name}: marketing {labels}",
            actor=actor,
            payload={"client_id": client.id, "channels": {c: bool(channels[c]) for c in changed}},
        )
    return changed


def set_main_marketing(salon, client: Client, accepted: bool, *, source: str, actor=None, ip=None) -> None:
    """Il consenso marketing principale, dalla sezione consensi: passa dal marketing."""
    from apps.marketing.consent import record_marketing_consent  # lazy

    record_marketing_consent(salon, client, accepted, source=source, actor=actor, ip=ip)


def events_of(client, limit: int = 100):
    return (
        ConsentEvent.objects.filter(client=client)
        .select_related("actor", "document")
        .order_by("-at", "-id")[:limit]
    )
