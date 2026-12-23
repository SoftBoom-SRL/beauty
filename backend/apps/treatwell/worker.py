"""Il lavoro per un collegamento finché il suo plugin è in linea: una cosa alla volta, la più urgente.

Il WebSocket (`consumers.py`) porta i messaggi; qui si decide che cosa fare e in che
ordine:

1. preparare il driver (operatrici, servizi e orari di Treatwell);
2. recuperare quello che è successo là mentre non ascoltavamo;
3. portare in agenda le novità del canale in tempo reale;
4. servire le richieste della dashboard (import, riallineamento);
5. scrivere là la coda, un'operazione per volta;
6. ogni quarto d'ora, guardare se è sfuggito qualcosa nei due versi.

In quest'ordine perché una modifica fatta qui parta da com'è l'agenda di Treatwell
adesso, e perché l'eco di ciò che si è appena scritto si legga dopo il suo esito. Un
errore ferma il giro, non il collegamento: si aspetta un po', sempre di più, e si
ricomincia dal recupero. Bastava un 500 all'avvio, o durante il recupero, e per tutta
la connessione non passava più niente nei due versi, con «in linea» acceso (06-03 e
06-04 della revisione del 22/12/2026).
"""

import asyncio
import datetime as dt
import itertools
import json
import logging

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .driver import (
    GONE_CODES,
    LOGIN_CODES,
    Driver,
    TreatwellError,
    apply_reference_changes,
    normalize_appointment,
    normalize_customer,
)
from .outbound import WAITING_CODES
from .remote import ACTIVE_STATES, as_int
from .store import Revoked, Store

logger = logging.getLogger("youty.treatwell")

# Secondi. Un avviso può andare perso: al più dopo un minuto si guarda lo stesso la coda.
IDLE = 60
CHECK_UP = 15 * 60
FIRST_REST, LONGEST_REST = 5, 5 * 60
# Le novità si applicano dopo un attimo di silenzio, tutte insieme (vedi `_apply_news`).
NEWS_PAUSE, NEWS_LIMIT = 1, 5

REFERENCE_MAX_AGE = dt.timedelta(hours=6)
# Oltre, Treatwell rifiuta di dire che cosa è cambiato e si rilegge l'agenda.
CURSOR_MAX_AGE = dt.timedelta(hours=3)
CURSOR_MARGIN = dt.timedelta(minutes=1)
# Quanti giorni si rileggono: dopo una pausa, e la prima volta o su richiesta.
RESYNC_DAYS, WIDE_DAYS = 91, 182
# Quante volte si ricomincia prima di fare a meno di un appuntamento che non si lascia
# leggere, o che non entra in agenda.
LOOKUP_FAILURES = 3
BATCH = 200
CUSTOMERS_BATCH = 500
ALIGN_BATCH = 50
# Se cambia una di queste raccolte cambia l'elenco da abbinare in dashboard.
CATALOG_KEYS = ("staff_members", "staff_member_treatments", "venue_treatments", "venue_treatment_groups")

LOGGED_OUT = {"error": "Il plugin non è più nel gestionale di questo salone", "code": "NOT_LOGGED_IN"}


class Worker:
    """`call`: la chiamata che esegue il plugin (vedi `driver.py`); `store`: il database."""

    def __init__(self, call, store: Store):
        self._call, self.store = call, store
        self.driver: Driver | None = None
        self._venue: int | None = None   # la venue del login di Treatwell; None senza login
        self._held = False
        self._stopping = asyncio.Event()
        self._woken = asyncio.Event()
        self._behind = True   # là può essere successo qualcosa che qui non si è letto
        self._news: list[dict] = []
        self._news_at = 0.0
        self._failures = 0
        self._rest_until = 0.0
        self._well = False
        self._checked_at: dt.datetime | None = None
        self._next_check_up = 0.0

    # ---- quello che dice il WebSocket ------------------------------------------------

    def login(self, venue_id: int) -> None:
        """Il plugin è entrato in Treatwell, o il canale in tempo reale è tornato: può essere sfuggito qualcosa."""
        self._venue = venue_id
        self._behind = True
        self._rest_until = 0.0
        self._woken.set()

    def logout(self) -> None:
        self._venue = None

    def hold(self, on: bool) -> None:
        """In disparte finché c'è una connessione più nuova dello stesso plugin (vedi `listener.py`)."""
        self._held = on
        self._behind = True
        self._woken.set()

    def tell(self, payload) -> None:
        """Una novità dal canale in tempo reale."""
        if not self._can_work():
            return
        try:
            body = json.loads(payload) if isinstance(payload, str) else payload
        except ValueError:
            return
        data = body.get("data") or body if isinstance(body, dict) else None
        if isinstance(data, dict):
            self._news.append(data)
            self._news_at = _now()
            self._woken.set()

    def wake(self) -> None:
        """La coda o le richieste del salone sono cambiate."""
        self._woken.set()

    def stop(self) -> None:
        """Il plugin non c'è più: si finisce il passo in corso e basta."""
        self._stopping.set()
        self._woken.set()

    # ---- il ciclo ----------------------------------------------------------------------

    def _can_work(self) -> bool:
        return self._venue is not None and not self._held and not self._stopping.is_set()

    async def _ask_plugin(self, method, path, query=None, body=None) -> dict:
        """Una chiamata del driver, finché il login è quello giusto.

        Il login può cambiare fra il momento in cui un'operazione si prende dalla
        coda e la sua prima chiamata, o a metà: partiva lo stesso, verso un salone
        che non è il suo, e la visita ci rimetteva un tentativo.
        """
        if self._venue is None:
            return LOGGED_OUT
        return await self._call(method, path, query=query, body=body)

    async def run(self) -> None:
        """Gira fino a `stop`; solleva `Revoked` quando la chiave del plugin non vale più."""
        while not self._stopping.is_set():
            rest = self._rest_until - _now()
            await _wait(self._woken, rest if rest > 0 else IDLE)
            self._woken.clear()
            if not self._can_work() or _now() < self._rest_until:
                continue
            try:
                await self._round()
            except Revoked:
                raise
            except Exception as exc:  # noqa: BLE001 — un errore ferma il giro, non il collegamento
                await self._failed(exc)

    async def _round(self) -> None:
        while self._can_work():
            if self.driver is None:
                await self._start()
            elif self._behind:
                await self._catch_up()
            elif self._news:
                await self._apply_news()
            elif (ask := await self.store.take_request()) is not None:
                await self._serve(ask)
            elif (op := await self.store.claim()) is not None:
                await self._execute(op)
            elif _now() >= self._next_check_up:
                await self._check_up()
            else:
                if self._failures or not self._well:
                    self._failures, self._well = 0, True
                    await self.store.all_well()
                return

    async def _failed(self, exc: Exception) -> None:
        """Si riprova fra un po', da capo: quello che è rimasto a metà si rilegge."""
        known = isinstance(exc, TreatwellError)
        if not self._can_work():
            if not known:
                logger.error("Treatwell: errore del salone %s mentre il plugin se ne andava", self.store.salon_id, exc_info=exc)
            return
        self._behind = True
        rest = min(FIRST_REST * 2 ** min(self._failures, 10), LONGEST_REST)
        self._failures += 1
        self._rest_until = _now() + rest
        logger.warning(
            "Treatwell: lavoro del salone %s interrotto, riprovo fra %s s: %s", self.store.salon_id, rest, exc,
            exc_info=None if known else exc,
        )
        try:
            await self.store.trouble(
                str(exc) if known else "Errore inatteso del portale: si riprova da solo",
                login_lost=known and exc.code in LOGIN_CODES,
            )
        except Revoked:
            raise
        except Exception:  # noqa: BLE001 — il database non risponde: lo si dirà la prossima volta
            logger.exception("Treatwell: errore del salone %s non salvato", self.store.salon_id)

    # ---- da Treatwell --------------------------------------------------------------------

    async def _start(self) -> None:
        venue = self._venue   # letta adesso: dopo l'attesa il login può non esserci più
        conn = await self.store.load()
        driver = Driver(self._ask_plugin, venue, conn.reference)
        loaded = _loaded_at(driver)
        if loaded is None or timezone.now() - loaded > REFERENCE_MAX_AGE:
            await self._load_reference(driver)
        elif not conn.catalog:
            await self.store.save_catalog(driver.catalog())
        self.driver = driver

    async def _load_reference(self, driver: Driver) -> None:
        await driver.load_reference()
        await self.store.save(reference=driver.ref)
        await self.store.save_catalog(driver.catalog())

    async def _catch_up(self, days: int | None = None) -> None:
        """Quello che è cambiato là dall'ultima lettura. `days`: si rilegge per intero, per quei giorni.

        «L'ultima lettura» è il cursore, e lo spostano solo le letture: lo spostava
        anche una novità in tempo reale, e ciò che era successo a canale caduto
        restava indietro per sempre (06-03 della revisione del 22/12/2026).
        """
        self._behind = False
        self._news.clear()   # quello che è arrivato fin qui è nella lettura che comincia adesso
        try:
            conn = await self.store.load()
            started, cursor = timezone.now(), parse_datetime(conn.cursor or "")
            data = None
            if days is None and cursor and started - cursor < CURSOR_MAX_AGE:
                data = await self._changes_since(conn.cursor)
            if data is None:
                loaded = _loaded_at(self.driver)
                if loaded is None or (cursor and loaded < cursor):
                    # Anche i turni e i servizi possono essere cambiati in ciò che non si è letto.
                    await self._load_reference(self.driver)
                data = {"appointments": await self._whole_agenda(days or (RESYNC_DAYS if cursor else WIDE_DAYS))}
            await self._take(data)
            await self.store.save(cursor=(started - CURSOR_MARGIN).isoformat())
        except BaseException:
            self._behind = True
            raise

    async def _changes_since(self, cursor: str) -> dict | None:
        """Le modifiche dopo `cursor`; None se Treatwell non le dà (finestra troppo lunga, o un suo errore)."""
        try:
            return await self.driver.changes_since(cursor)
        except TreatwellError as exc:
            if exc.code in GONE_CODES:
                raise
            return None

    async def _whole_agenda(self, days: int) -> list[dict]:
        """L'agenda di Treatwell da ieri in avanti, compreso ciò che là non c'è più.

        Un appuntamento che qui risulta vivo e nella rilettura manca si chiede da
        solo: se Treatwell non elenca i disdetti, dopo una pausa di qualche ora la
        visita restava in agenda.
        """
        first = timezone.localdate() - dt.timedelta(days=1)
        rows = await self.driver.window(first, days)
        for link in await self.store.missing({row.get("id") for row in rows}, first, first + dt.timedelta(days=days - 1)):
            try:
                rows.append(await self.driver.lookup(link["id"]) or {**link, "state": "deleted"})
            except TreatwellError as exc:
                # Può essere un inciampo di adesso, e si ricomincia; ma se quello non si
                # lascia leggere mai, gli altri entrano lo stesso.
                if exc.code in GONE_CODES or self._failures < LOOKUP_FAILURES:
                    raise
                logger.warning("Treatwell: appuntamento %s del salone %s non letto: %s", link["id"], self.store.salon_id, exc)
        return rows

    async def _apply_news(self) -> None:
        """Le novità in tempo reale, tutte insieme dopo un attimo di silenzio.

        Un gesto là può fare più annunci: lo spostamento a un altro giorno toglie un
        appuntamento e ne crea uno, una visita con due servizi ne sposta due.
        """
        limit = _now() + NEWS_LIMIT
        while (pause := min(self._news_at + NEWS_PAUSE, limit) - _now()) > 0 and self._can_work():
            await _wait(self._stopping, pause)
        news, self._news = self._news, []
        await self._take(*news)

    async def _take(self, *packets: dict) -> None:
        """Porta qui le modifiche di Treatwell: dati di riferimento, clienti, appuntamenti.

        Se uno non entra (un inciampo del database) il lavoro si interrompe dopo gli
        altri, e il recupero lo ritrova: il cursore non avanza. Prima avanzava, la
        prenotazione restava fuori e il suo orario si rivendeva (n. 3 della revisione
        del 23/12/2026). Se non entra mai se ne fa a meno, e lo si dice al salone.
        """
        def every(key):
            return [row for data in packets for row in data.get(key) or []]

        if any([apply_reference_changes(self.driver.ref, data) for data in packets]):
            await self.store.save(reference=self.driver.ref)
            if any(every(key) for key in CATALOG_KEYS):
                # La collega nuova si può abbinare subito, senza chiedere l'elenco (06-14).
                await self.store.save_catalog(self.driver.catalog())
        self.driver.remember_customers(every("customers"))
        rows = [row for row in map(self._normalized, every("appointments")) if row is not None]
        if not rows:
            return
        theirs = {row["customer_id"] for row in rows if row["customer_id"] and row["state"] in ACTIVE_STATES}
        cards = await self.driver.customers(await self.store.unknown_customers(theirs)) if theirs else []
        failed = set()
        for chunk in _chunks(rows):
            report = await self.store.apply(chunk, [normalize_customer(card) for card in cards])
            failed.update(report["failed"])
        if not failed:
            return
        if self._failures < LOOKUP_FAILURES:
            raise TreatwellError("Una prenotazione non è entrata in agenda: si riprova da solo", code="NOT_APPLIED")
        await self.store.not_applied([row for row in rows if as_int(row["id"]) in failed])

    def _normalized(self, appointment) -> dict | None:
        try:
            return normalize_appointment(appointment, self.driver.ref)
        except Exception:  # noqa: BLE001 — uno illeggibile non ferma gli altri, né il recupero
            logger.exception("Treatwell: appuntamento del salone %s non leggibile", self.store.salon_id)
            return None

    # ---- verso Treatwell -------------------------------------------------------------------

    async def _execute(self, op: dict) -> None:
        result = await self.driver.execute(op)
        await self.store.apply_result(result)
        if not result["ok"] and result["code"] not in ("API_ERROR", "UNEXPECTED"):
            # Non è l'operazione: è il plugin che non entra, non risponde o non c'è più. Le
            # altre farebbero la stessa fine, consumando un tentativo dopo l'altro (06-21).
            raise TreatwellError(result["error"], code=result["code"])

    async def _align(self, appointment_ids: list[int], *, retry_failed: bool) -> None:
        for i in range(0, len(appointment_ids), ALIGN_BATCH):
            await self.store.align(appointment_ids[i:i + ALIGN_BATCH], retry_failed=retry_failed)

    async def _check_up(self) -> None:
        """Ogni quarto d'ora: è sfuggito qualcosa?

        Il canale in tempo reale può spegnersi senza dirlo (fino al plugin 3.1.0
        bastava ricaricare la scheda di Treatwell), e l'avviso di una visita
        cambiata qui può perdersi. È una chiamata sola: che cosa è cambiato
        dall'ultima lettura.
        """
        started = timezone.now()
        if self._checked_at is not None:   # la prima volta il recupero si è appena fatto
            await self._catch_up()
        since = self._checked_at or started - dt.timedelta(days=1)
        await self._align(await self.store.touched_since(since), retry_failed=False)
        self._checked_at, self._next_check_up = started, _now() + CHECK_UP

    # ---- le richieste della dashboard --------------------------------------------------------

    async def _serve(self, ask: dict) -> None:
        """Una richiesta si toglie dall'elenco solo quando è servita, e quella che non riesce non ferma la coda."""
        try:
            await getattr(self, f"_serve_{ask['what']}")()
        except Revoked:
            raise
        except Exception as exc:  # noqa: BLE001
            code = getattr(exc, "code", None)
            if not isinstance(exc, TreatwellError):
                logger.exception("Treatwell: richiesta «%s» del salone %s non riuscita", ask["what"], self.store.salon_id)
            await self.store.request_not_done(
                ask, str(exc) if code else "errore inatteso del portale", waiting=code in WAITING_CODES
            )
            if code in WAITING_CODES:
                raise
        else:
            await self.store.request_done(ask)

    async def _serve_import(self) -> None:
        await self._load_reference(self.driver)
        await self.store.import_catalog(self.driver.catalog())
        rows = await self.driver.all_customers()
        for i in range(0, len(rows), CUSTOMERS_BATCH):
            await self.store.import_customers([normalize_customer(row) for row in rows[i:i + CUSTOMERS_BATCH]])
        await self._catch_up(WIDE_DAYS)
        await self.store.save(imported_at=timezone.now())

    async def _serve_catalog(self) -> None:
        await self._load_reference(self.driver)
        await self.store.match_catalog(self.driver.catalog())

    async def _serve_reread(self) -> None:
        await self._catch_up(WIDE_DAYS)

    async def _serve_resync(self) -> None:
        """Prima si legge l'agenda di là: una visita che c'è già si riconosce, e non si prenota due volte."""
        await self._catch_up(WIDE_DAYS)
        await self._align(await self.store.not_there_yet(), retry_failed=True)


def _now() -> float:
    return asyncio.get_running_loop().time()


async def _wait(event: asyncio.Event, seconds: float) -> None:
    try:
        await asyncio.wait_for(event.wait(), timeout=seconds)
    except asyncio.TimeoutError:
        pass


def _loaded_at(driver: Driver) -> dt.datetime | None:
    return parse_datetime(driver.ref.get("loaded_at") or "")


def _chunks(rows: list[dict]) -> list[list[dict]]:
    """Gli appuntamenti a blocchi, con quelli della stessa cliente nello stesso.

    Chi si sposta a un altro giorno è uno che sparisce e uno che nasce: letti in due
    momenti sarebbero una disdetta e una prenotazione nuova (06-13).
    """
    def whose(row):
        customer_id = as_int(row["customer_id"])
        return (customer_id, 0) if customer_id else (0, as_int(row["id"]) or 0)

    out: list[list[dict]] = [[]]
    for _, hers in itertools.groupby(sorted(rows, key=whose), key=whose):
        hers = list(hers)
        if out[-1] and len(out[-1]) + len(hers) > BATCH:
            out.append([])
        out[-1] += hers
    return out
