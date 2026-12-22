// usePrenota.js — lo stato e le azioni della prenotazione (schermo Prenota):
// la sede (con più sedi), servizi scelti, operatrici idonee, orari del giorno
// con la guardia sulle risposte superate, regali già pagati, il codice via SMS
// di chi non ha la sessione e la prenotazione, mandata una volta sola (bookOnce.js).
import React from 'react';
import { ApiError, SALON_SLUG, isPlausiblePhone, leftUnknown, toDateStr, toastApiError } from '@youty/shared';
import { getAvailability, getPublicAvailability, getWallet } from '../../api/client.js';
import { useOtpFlow } from '../../hooks/useOtpFlow.js';
import { usePublicLocations, usePublicOperators, usePublicServices } from '../../hooks/usePublicCatalog.js';
import { useTodayKey } from '../../hooks/useTodayKey.js';
import { visitMinutes } from '../../lib/catalog.js';
import { nextDays } from '../../lib/dates.js';
import { toastSlotTaken } from '../../lib/errors.js';
import { hasLocationChoice, pickLocation, recallLocation, rememberLocation, withLocation } from '../../lib/locations.js';
import { giftServiceCards } from '../../lib/wallet.js';
import { addonsOf, bookingItems, keepOffered, toggleAddon as toggleAddonIn, toggleMain } from './addons.js';
import { bookOnce, findSent, isUnknown } from './bookOnce.js';
import { bookingBody } from './note.js';
import { STEP } from './steps.js';

/** `app`: t, lang, brand, session e fireToast dal contesto. Restituisce quello che
 *  disegnano i passi (vedi index.jsx). */
export function usePrenota({ t, lang, brand, session, fireToast }) {
  /* La sede: solo con più sedi, e allora listino, operatrici, orari e
   * prenotazione sono quelli della sede scelta. Finché resta null le chiamate
   * sono quelle di sempre e il backend usa la sede principale: con una sede
   * sola non cambia niente. */
  const [locationId, setLocationId] = React.useState(null);
  const { cats, error: catError, reload: reloadCats } = usePublicServices(SALON_SLUG, locationId);
  const { operators, error: operatorsError, reload: reloadOperators } = usePublicOperators(SALON_SLUG, locationId);
  const { locations, error: locationsError, reload: reloadLocations } = usePublicLocations(SALON_SLUG);
  const [step, setStep] = React.useState(STEP.CHOICE);  // vedi steps.js
  const [locationConfirmed, setLocationConfirmed] = React.useState(false);
  // Finché l'elenco non arriva lo dice il branding: con più sedi senza elenco non
  // si va avanti. Prima, se la chiamata non riusciva, il passo spariva e la visita
  // nasceva nella principale senza che nessuno schermo lo dicesse (12-04 della
  // revisione del 22/12/2026).
  const multiLocation = locations ? hasLocationChoice(locations) : brand.multiLocation;
  // Proposta: quella dell'ultima volta su questo telefono, o la principale.
  React.useEffect(() => {
    if (multiLocation && locationId === null) setLocationId(pickLocation(locations, recallLocation(SALON_SLUG)));
  }, [locations]); // eslint-disable-line react-hooks/exhaustive-deps -- si propone una volta, quando arrivano
  const location = (multiLocation && locations?.find((l) => l.id === locationId)) || null;
  const chooseLocation = (id) => setLocationId(id);
  const confirmLocation = () => {
    if (location) rememberLocation(SALON_SLUG, location.id);
    setLocationConfirmed(true);
    setStep(STEP.SERVICE);
  };
  // «Prenota nell'app» porta alla sede solo con più sedi: con una sede sola si va
  // ai servizi come sempre. Se si scopre che sono più d'una quando la cliente è già
  // più avanti (l'app era aperta da prima), si torna a chiedergliela: listino, orari
  // e orario scelto erano della principale. E se intanto ne è rimasta una, si passa.
  const startBooking = () => setStep(multiLocation ? STEP.LOCATION : STEP.SERVICE);
  React.useEffect(() => {
    if (multiLocation && !locationConfirmed && step >= STEP.SERVICE && step < STEP.DONE) setStep(STEP.LOCATION);
    else if (!multiLocation && step === STEP.LOCATION) setStep(STEP.SERVICE);
  }, [multiLocation, locationConfirmed, step]);
  const [serviceIds, setServiceIds] = React.useState([]);
  const [dayIdx, setDayIdx] = React.useState(0);
  const [operatorId, setOperatorId] = React.useState(null); // null = "prima disponibile"
  const [slot, setSlot] = React.useState(null);         // SlotOut {start, assignment}
  const [slots, setSlots] = React.useState(null);       // null = loading
  const [slotsFailed, setSlotsFailed] = React.useState(false);
  const [booking, setBooking] = React.useState(false);
  const [booked, setBooked] = React.useState(null);     // AppointmentOut on success
  const [alreadyBooked, setAlreadyBooked] = React.useState(false);  // `booked` è di un invio di prima
  const [ident, setIdent] = React.useState({ first_name: '', last_name: '', phone: '' });
  const [clientNote, setClientNote] = React.useState('');  // «Note per il salone», facoltative
  const [otp, setOtp] = React.useState('');
  // Il codice via SMS di chi prenota senza sessione: i rifiuti noti sotto il
  // campo, gli altri errori nel toast (vedi useOtpFlow).
  const otpFlow = useOtpFlow({ phone: ident.phone, t, fireToast, otherErrors: 'toast' });
  const { error: otpErr, setError: setOtpErr, codeSurelySent } = otpFlow;
  const [blocked, setBlocked] = React.useState(false);  // numero già in anagrafica: vedi registerAndOtp
  const todayKey = useTodayKey();
  // ricalcolata quando cambia il giorno: vedi useTodayKey
  // eslint-disable-next-line react-hooks/exhaustive-deps -- todayKey è il motivo del ricalcolo
  const days = React.useMemo(() => nextDays(14), [todayKey]);

  React.useEffect(() => { if (catError) toastApiError(catError, fireToast, t); }, [catError]); // eslint-disable-line react-hooks/exhaustive-deps

  /* Gift card «a trattamento» già pagate: il servizio regalato si prenota senza
   * pagare nulla, e va detto prima di scegliere, non alla cassa. */
  const [giftCards, setGiftCards] = React.useState([]);
  React.useEffect(() => {
    if (!session) { setGiftCards([]); return undefined; }
    let alive = true;
    getWallet()
      // Solo le carte che la cassa applica a lei (isSpendable, la regola di
      // gift_index): quella che ho COMPRATO per un'altra persona non è un mio
      // regalo, mentre quella «a trattamento» comprata per me senza
      // destinataria sì — filtrando su `received` qui mancava, e la cassa
      // poi la applicava (16-07).
      .then((w) => { if (alive) setGiftCards(giftServiceCards(w.gift_cards)); })
      .catch(() => { if (alive) setGiftCards([]); });
    return () => { alive = false; };
  }, [session]);
  const giftFor = (serviceId) => giftCards.find((g) => g.gift_service_id === serviceId) || null;
  // Le etichette («Regalo di …», «Già pagato», «Pacchetto · …») le scrivono i
  // passi con lib/wallet.js (`coveredLabel`, `coveredSummary`): «Regalo di»
  // solo se gliel'ha regalato un'altra persona (`giftFromName`).
  const giftedSelected = serviceIds.map(giftFor).filter(Boolean);

  const allSvcs = React.useMemo(
    () => (cats || []).flatMap((c) => c.services.map((s) => ({ ...s, catName: c.name_it }))),
    [cats],
  );
  const svcs = serviceIds.map((id) => allSvcs.find((s) => s.id === id)).filter(Boolean);
  const s = svcs[0];
  /* Aggiuntivi (nail art durante la manicure): da soli non si prenotano, si
   * offrono sotto il servizio scelto e non ne allungano il tempo (tranne
   * quelli che la allungano, `addon_adds_time`). `serviceIds` è la fila della
   * richiesta: ogni servizio seguito dai suoi (addons.js). */
  const isAddon = (id) => !!allSvcs.find((sv) => sv.id === id)?.is_addon;
  const addonSvcs = allSvcs.filter((sv) => sv.is_addon);
  const mainIds = serviceIds.filter((id) => !isAddon(id));
  /* Cambiata la sede arriva il suo listino: i servizi scelti che lì non si
   * prenotano si tolgono, e la cliente lo legge. Chi è un aggiuntivo si
   * ricorda dai listini già visti: quello nuovo non ha più i servizi tolti. */
  const knownAddons = React.useRef(new Set());
  React.useEffect(() => {
    if (!cats) return;
    allSvcs.forEach((sv) => { if (sv.is_addon) knownAddons.current.add(sv.id); });
    if (!serviceIds.length) return;
    const kept = keepOffered(serviceIds, (id) => allSvcs.some((sv) => sv.id === id), (id) => knownAddons.current.has(id));
    if (kept.length === serviceIds.length) return;
    setServiceIds(kept);
    fireToast({ msg: t('Alcuni servizi scelti non si prenotano in questa sede: li abbiamo tolti', 'Some chosen services cannot be booked at this location: we removed them'), icon: 'info' });
  }, [allSvcs]); // eslint-disable-line react-hooks/exhaustive-deps -- si controlla quando arriva un listino
  // Lavoro + posa: è il tempo che la cliente passa in salone (C4, 09-07).
  const dur = svcs.reduce((sum, sv) => sum + visitMinutes(sv), 0);
  const price = svcs.reduce((sum, sv) => sum + Number(sv.price || 0), 0);
  const toggleSvc = (id) => setServiceIds((l) => toggleMain(l, id, isAddon));
  const toggleAddon = (mainId, addonId) => setServiceIds((l) => toggleAddonIn(l, mainId, addonId, isAddon));
  const addonsFor = (mainId) => addonsOf(serviceIds, mainId, isAddon);
  const items = bookingItems(serviceIds, operatorId, isAddon);

  /* ---- stylist picker (step 1): solo chi può svolgere TUTTI i servizi scelti ----
   * `items` manda la stessa operatrice su ogni voce, quindi chi ne sa fare solo
   * una non può prendere la visita: il ripiego «chi sa fare il primo servizio»
   * la proponeva lo stesso e il backend rispondeva con una lista vuota, senza
   * spiegazioni. Risultato: quattordici chip di fila con «Nessun orario libero»
   * e nessun modo di capire perché. */
  // Contano i servizi: chi non fa la nail art può fare la manicure, e la nail
  // art la prende un'altra abilitata (`bookingItems`).
  const eligibleOperators = React.useMemo(() => {
    const mains = serviceIds.filter((id) => !allSvcs.find((sv) => sv.id === id)?.is_addon);
    if (!operators || !mains.length) return [];
    return operators.filter((op) => mains.every((id) => op.service_ids.includes(id)));
  }, [operators, serviceIds, allSvcs]);
  // Nessuna le fa tutte: si prenota solo con «Prima disponibile», che il
  // backend assegna servizio per servizio. Va detto, non lasciato indovinare.
  const splitVisit = Boolean(operators && mainIds.length > 1 && !eligibleOperators.length);
  const selectedOperator = eligibleOperators.find((op) => op.id === operatorId) || null;
  // Aggiungendo un servizio dopo aver scelto l'operatrice, quella scelta poteva
  // non essere più valida: restava selezionata e svuotava tutti i giorni.
  React.useEffect(() => {
    if (operatorId !== null && !eligibleOperators.some((op) => op.id === operatorId)) setOperatorId(null);
  }, [eligibleOperators, operatorId]);

  /* ---- availability fetch (step 1) ----
   * Ogni richiesta ha un numero di sequenza: se l'utente cambia giorno prima
   * che la risposta arrivi, la risposta superata viene ignorata (altrimenti
   * con due risposte fuori ordine comparivano gli orari del giorno precedente). */
  const slotsReq = React.useRef(0);
  const loadSlots = React.useCallback(async (dIdx) => {
    const seq = ++slotsReq.current;
    setSlots(null);
    setSlotsFailed(false);
    setSlot(null);
    try {
      // Da loggata si passa dall'endpoint personale: quello pubblico è limitato
      // a 120 richieste l'ora per (salone, IP), e dietro il wi-fi del salone o
      // un CGNAT la griglia si svuotava per tutte insieme. Stessa risposta,
      // senza il contatore condiviso.
      const list = session
        ? await getAvailability(withLocation({ date: toDateStr(days[dIdx]), items }, locationId))
        : await getPublicAvailability(withLocation({ salon: SALON_SLUG, date: toDateStr(days[dIdx]), items }, locationId));
      if (seq !== slotsReq.current) return;
      setSlots(list);
    } catch (err) {
      if (seq !== slotsReq.current) return;
      setSlotsFailed(true);
      toastApiError(err, fireToast, t);
    }
  }, [days, session, locationId, JSON.stringify(items)]); // eslint-disable-line react-hooks/exhaustive-deps
  React.useEffect(() => { if (step === STEP.TIME) loadSlots(dayIdx); }, [step, dayIdx, loadSlots]);
  // «Riprova»: tutto quello che non è arrivato, perché di solito manca insieme.
  const retry = () => {
    if (locationsError) reloadLocations();
    if (catError) reloadCats();
    if (operatorsError) reloadOperators();
    if (slotsFailed) loadSlots(dayIdx);
  };

  const request = slot && withLocation(bookingBody(items, slot.start, clientNote), locationId);
  // Mandata e rimasta senza risposta: lo dicono i passi con «Conferma» (NoAnswerNotice).
  const noAnswer = !booking && !!request && isUnknown(request);
  const finish = (visit, already = false) => {
    setBooked(visit);
    setAlreadyBooked(already);
    setStep(STEP.DONE);
  };
  // Tornata agli orari dopo una risposta persa: se la visita c'è, il suo orario
  // non è più libero proprio perché è suo. Senza elenco si guarda alla conferma.
  React.useEffect(() => {
    if (step !== STEP.TIME || !session) return undefined;
    let alive = true;
    findSent().then((visit) => { if (alive && visit) finish(visit, true); }).catch(() => {});
    return () => { alive = false; };
  }, [step, session]);

  /* La prenotazione, uguale da «Conferma» con la sessione e dopo il codice
   * via SMS: il 409 vuol dire che l'orario l'ha appena preso un'altra, e si
   * torna agli orari, ricaricati. La richiesta la fa l'effetto del passo
   * TIME, che riparte col cambio di passo (qui si arriva dal riepilogo o dal
   * codice): chiamare anche loadSlots faceva due richieste, la prima scartata
   * dal numero di sequenza, e senza sessione pesava sul tetto dell'endpoint
   * pubblico, 120 l'ora per salone e IP (voce 35). Orario e orari si tolgono
   * subito, come faceva loadSlots: l'orario preso non resta scelto nemmeno
   * per un disegno. */
  const book = async () => {
    try {
      const before = await findSent(request);
      if (before) { finish(before, true); return; }
    } catch {
      // Un'altra prenotazione è partita e non si sa com'è andata: mandarne una
      // seconda alla cieca è proprio il modo di averne due.
      fireToast({ msg: t('Non sappiamo ancora se la prenotazione di prima è passata: controlla la connessione e riprova', 'We still don’t know if your previous booking went through: check your connection and try again'), icon: 'alert' });
      return;
    }
    try {
      finish(await bookOnce(request));
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        toastSlotTaken(fireToast, t);
        setSlot(null);
        setSlots(null);
        setStep(STEP.TIME);
        return;
      }
      const made = leftUnknown(err) ? await findSent().catch(() => null) : null;
      if (made) finish(made);
      else toastApiError(err, fireToast, t);
    }
  };

  /* ---- confirm booking ---- */
  const confirm = async () => {
    if (booking || !slot) return;
    setBooking(true);
    try {
      await book();
    } finally {
      setBooking(false);
    }
  };

  /* Invio del codice. `request-otp` risponde 200 anche sui numeri sconosciuti —
   * e deve farlo: il 404 di prima era un oracolo, bastava ciclare i numeri per
   * farsi la rubrica del salone. Quindi da qui non si capisce se la cliente è
   * nuova: si va sempre al passo del codice, e chi non ha ancora un profilo se
   * lo crea da lì con `registerAndOtp`, senza perdere la prenotazione scelta. */
  const sendBookingOtp = async () => {
    setOtpErr(null);
    setBlocked(false);
    setOtp('');   // il codice vecchio è già invalido: lasciarlo nel campo faceva
                  // fallire la conferma subito dopo il «Reinvia codice»
    const phone = ident.phone.trim();
    if (!ident.first_name.trim() || !ident.last_name.trim() || !isPlausiblePhone(phone)) {
      setOtpErr(t('Controlla il numero di telefono', 'Check the phone number'));
      return;
    }
    setBooking(true);
    try {
      if (await otpFlow.request()) setStep(STEP.OTP);
    } finally { setBooking(false); }
  };

  /* «È la prima volta? Registrati» del passo del codice: nome e cognome li
   * abbiamo già dal passo precedente, quindi qui non si chiede niente in più. */
  const registerAndOtp = async () => {
    setOtpErr(null);
    setBlocked(false);
    setOtp('');
    setBooking(true);
    try {
      const res = await otpFlow.register({
        first_name: ident.first_name.trim(),
        last_name: ident.last_name.trim(),
        phone: ident.phone.trim(),
        lang,
      });
      // «Numero già registrato»: o la scheda c'è ed è attiva (il codice
      // chiesto poco fa è davvero partito) oppure è disattivata e da qui non
      // si entra. Si dicono entrambe le cose, e la prenotazione resta dov'è.
      if (res === 'blocked') setBlocked(true);
    } finally { setBooking(false); }
  };

  /* verifica OTP → sessione → crea appuntamento */
  const verifyAndBook = async () => {
    setOtpErr(null);
    if (otp.length !== 6 || booking) return;
    setBooking(true);
    // 1) verifica OTP → crea la sessione. Il codice è monouso: se la sessione
    // c'è già (prenotazione fallita al primo tentativo) non si riverifica,
    // altrimenti il secondo tocco direbbe «codice non valido».
    if (!session && !(await otpFlow.verify(otp))) {
      setBooking(false);
      return;
    }
    // 2) sessione creata → crea l'appuntamento
    try {
      await book();
    } finally { setBooking(false); }
  };

  return {
    step, setStep, startBooking, locations, locationsFailed: !locations && !!locationsError, multiLocation, location, chooseLocation, confirmLocation,
    cats, catsFailed: !cats && !!catError, retry, serviceIds, toggleSvc, addonSvcs, toggleAddon, addonsFor, mainIds,
    dayIdx, setDayIdx, operatorId, setOperatorId, slot, setSlot, slots, slotsFailed, operatorsFailed: !operators && !!operatorsError,
    booking, noAnswer, booked, alreadyBooked, ident, setIdent, otp, setOtp, otpErr, codeSurelySent, blocked, days, clientNote, setClientNote,
    giftFor, giftedSelected, svcs, s, dur, price, eligibleOperators, splitVisit, selectedOperator,
    confirm, sendBookingOtp, registerAndOtp, verifyAndBook,
  };
}
