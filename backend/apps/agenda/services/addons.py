"""Aggiuntivi: le voci senza tempo che si appoggiano al servizio prima di loro.

Nei saloni di unghie molti trattamenti si fanno DENTRO il tempo di un altro: la
nail art durante la manicure, la rimozione del gel prima del colore, il
massaggio ai piedi durante la pedicure. Nel listino sono servizi con
`is_addon`; nella visita la loro voce dura 0 minuti, senza posa. Aggiunge il
prezzo (al conto, alla caparra, al margine) ma non il tempo, e non occupa
nessuno slot. Prima ogni servizio allungava l'appuntamento: manicure 30' più
nail art 15' teneva la cliente tre quarti d'ora, e la colonna di Giulia
risultava occupata per un quarto d'ora in cui Giulia era libera.

Le regole, le stesse in creazione, modifica, ricerca degli orari, conferma,
spostamento, stacco e «torna indietro»:

- una voce è un aggiuntivo quando non ha tempo (`duration_min` e `soak_min` a
  0). Le voci nuove lo sono se il loro servizio è un aggiuntivo; quelle già
  sulla visita restano come sono state concordate (vedi
  `resolution.resolve_items_edit`): la nail art prenotata a 15' prima che il
  salone la segnasse come aggiuntivo non si accorcia da sola alla prima
  modifica della visita;
- un aggiuntivo si appoggia al servizio PRIMA di lui nella catena: non può
  essere la prima voce, e una visita non può essere fatta di soli aggiuntivi
  (422, mai superabile forzando: non è una questione di orario);
- lo fa chi fa il servizio a cui si appoggia, se lo sa fare, altrimenti la
  prima idonea (`addon_operator`). Non occupa tempo, quindi non c'è libertà da
  verificare né turno da rispettare;
- si stacca insieme al suo servizio, mai da solo (`with_addons` e
  `appointments.split_appointment`).

Aggiuntivi che allungano (`Service.addon_adds_time`): le varianti come
«Capelli lunghi +15'» della piega. Si appoggiano al servizio prima di loro con
le stesse regole della catena (mai da soli né in testa), ma la loro voce NUOVA
ha la durata del listino (della sede) e la visita si allunga: la fa, subito
dopo, chi fa il servizio a cui si appoggia, se lo sa fare
(`extension_candidates`), e ricerca e conferma la cercano libera per quel
tempo. Una volta sulla visita la voce ha tempo, e da lì in poi è una voce come
le altre (spostamento, stacco, modifica). Gli aggiuntivi di sempre (falso, di
serie) non cambiano.

Aggiuntivi legati ai loro servizi (`Service.addon_for`): un aggiuntivo che
il titolare lega ad alcuni servizi si appoggia solo a loro (422 altrove,
`check_addon_targets`), in prenotazione, ricerca degli orari e voci nuove di
una modifica. Senza servizi legati (di serie) si appoggia a tutti, come prima.
"""

from ninja.errors import HttpError

ADDON_ALONE_MESSAGE = "Un aggiuntivo va insieme a un servizio"
ADDON_FIRST_MESSAGE = "Un aggiuntivo va dopo il servizio a cui si appoggia"
ADDON_SPLIT_MESSAGE = "Un aggiuntivo non si stacca da solo: stacca il servizio a cui si appoggia"
ADDON_TARGET_MESSAGE = "«{addon}» non si aggiunge a «{service}»"


def is_timeless(duration_min, soak_min) -> bool:
    """Vero per una voce senza tempo, cioè un aggiuntivo: né lavoro né posa."""
    return not duration_min and not soak_min


def check_chain(addon_flags) -> None:
    """422 se la catena è fatta di soli aggiuntivi o comincia con uno.

    `addon_flags`: per ogni voce, in ordine, se è un aggiuntivo. Si chiama a
    servizi già risolti (404 e 400 prima) e prima di guardare gli orari (409
    dopo): il banco riprova forzando solo i 409, e questo non lo è.
    """
    flags = list(addon_flags)
    if flags and all(flags):
        raise HttpError(422, ADDON_ALONE_MESSAGE)
    if flags and flags[0]:
        raise HttpError(422, ADDON_FIRST_MESSAGE)


def check_addon_targets(services, checked=None) -> None:
    """422 se un aggiuntivo è appoggiato a un servizio a cui non si applica (`Service.addon_for`).

    `services` sono i servizi delle voci in ordine di catena; un aggiuntivo
    (`is_addon`) si appoggia all'ultimo servizio non aggiuntivo prima di lui.
    Scenario: «Capelli lunghi +15'» sotto la manicure passava, e dava a una
    parrucchiera un quarto d'ora dopo la manicure. Un aggiuntivo senza servizi
    legati va bene sotto tutti, come prima. `checked` (modifica): per ogni
    voce, se va controllata; quelle già sulla visita restano come sono state
    concordate. Si chiama dopo `check_chain` e prima di guardare gli orari:
    forzando (solo i 409) non si supera.
    """
    parent = None
    for index, service in enumerate(services):
        if not service.is_addon:
            parent = service
            continue
        if parent is None or (checked is not None and not checked[index]):
            continue
        allowed = {target.id for target in service.addon_for.all()}
        if allowed and parent.id not in allowed:
            raise HttpError(422, ADDON_TARGET_MESSAGE.format(addon=service.name_it, service=parent.name_it))


def addon_operator(eligible, parent):
    """Chi fa un aggiuntivo per cui non è stata indicata nessuna.

    L'operatrice del servizio a cui si appoggia (`parent`), se fra le idonee:
    la nail art la fa chi sta facendo la manicure. Altrimenti la prima idonea,
    senza guardare se è libera: l'aggiuntivo non le prende tempo. None se non
    ce n'è nessuna (chi chiama ha già risposto 400 in quel caso).
    """
    if parent is not None:
        same = next((op for op in eligible if op.id == parent.id), None)
        if same is not None:
            return same
    return eligible[0] if eligible else None


def extension_candidates(eligible, parent) -> list:
    """Fra chi cercare un aggiuntivo che allunga (`addon_adds_time`) senza operatrice indicata.

    Solo chi fa il servizio a cui si appoggia (`parent`), se fra le idonee: i
    quindici minuti in più dei capelli lunghi sono la stessa piega, e
    assegnarli alla prima collega libera avrebbe spezzato il lavoro su due
    persone. Se non lo sa fare, le idonee come per ogni servizio. Ricerca e
    conferma usano questa stessa lista: l'orario proposto è quello che la
    conferma applica.
    """
    if parent is not None:
        same = [op for op in eligible if op.id == parent.id]
        if same:
            return same
    return list(eligible)


def with_addons(items: list, item) -> list:
    """La voce `item` con gli aggiuntivi che le vengono subito dietro, in ordine.

    `items` sono le righe della visita in ordine di catena. È il «pezzo» che si
    stacca: la manicure con la sua nail art. Va chiamata su una voce con tempo:
    un aggiuntivo da solo non si stacca (`ADDON_SPLIT_MESSAGE`).
    """
    index = items.index(item)
    group = [item]
    for following in items[index + 1:]:
        if not is_timeless(following.duration_min, following.soak_min):
            break
        group.append(following)
    return group
