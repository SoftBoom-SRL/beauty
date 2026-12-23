// appointments.js — regole sulle visite della cliente: caparra, durata, «è la
// stessa prenotazione?» e le etichette degli elenchi.
// Logica pura, senza React: la caricano anche i test con `node --test`.
import { parseISO } from '@youty/shared';
import { inLang, svcMinutes } from './catalog.js';

/** Scadenza della caparra da versare, in ms (null se non c'è). */
export function depositDueMs(appt) {
  if (!appt || appt.deposit_status !== 'required' || !appt.deposit_due_at) return null;
  const ms = new Date(appt.deposit_due_at).getTime();
  return Number.isFinite(ms) ? ms : null;
}

/** La caparra è ancora da pagare ma il tempo per farlo è finito: l'orario
 *  non è più tenuto. Il «Paga ora» restava e apriva il link vecchio: il
 *  pagamento arrivava dopo il rilascio e finiva in un rimborso, mentre il
 *  ritorno nell'app diceva «Ci vediamo in salone» (16-05). */
export function depositExpired(appt, now = Date.now()) {
  const due = depositDueMs(appt);
  return due != null && due <= now;
}

/** Durata di un appuntamento della cliente: dall'inizio alla fine, che nel
 *  backend comprende lavoro e posa di ogni servizio (Appointment.end). La somma
 *  delle sole durate dei servizi lasciava fuori la posa (09-07). */
export function apptMinutes(appt) {
  const span = (parseISO(appt?.end) - parseISO(appt?.start)) / 60000;
  if (Number.isFinite(span) && span > 0) return Math.round(span);
  return (appt?.services || []).reduce((sum, x) => sum + svcMinutes(x), 0);
}

/** Mancano meno di `minHours` ore (`brand.cancelMinHours`): dall'app non si sposta e
 *  non si annulla più, il server risponde 400 (`client_notice_ok`) e si chiama il
 *  salone. L'app lo scriveva e offriva lo stesso «Sì, annulla» (12-10 e APP-06 della
 *  revisione del 22/12/2026). */
export function underNotice(appt, minHours, now = Date.now()) {
  return parseISO(appt.start).getTime() - now < Number(minHours) * 3600000;
}

const sortedIds = (ids) => ids.map(Number).sort((a, b) => a - b).join(',');

/** L'appuntamento `appt` (dall'elenco della cliente) è proprio quello tentato:
 *  stesso inizio E stessi servizi, e non annullato; e nella stessa sede, se si
 *  sanno tutte e due. Col solo orario, un taglio già fissato alle 10:00 passava
 *  per la manicure appena tentata alle 10:00 e compariva «Fatto!» per una
 *  prenotazione che non esisteva (16-08). */
export function sameBooking(appt, { start, serviceIds, locationId = null }) {
  if (!appt || appt.status === 'cancelled') return false;
  if (new Date(appt.start).getTime() !== new Date(start).getTime()) return false;
  if (locationId && appt.location && appt.location.id !== locationId) return false;
  const booked = (appt.services || []).map((s) => s.service_id);
  return sortedIds(booked) === sortedIds(serviceIds || []);
}

/** I servizi di un appuntamento dell'elenco, «Taglio + Piega», nella lingua dell'app. */
export function apptServiceNames(appt, lang) {
  return (appt.services || []).map((s) => inLang(s.name, s.name_en, lang)).join(' + ');
}

/** In coda a «Appuntamento confermato» e «Spostato!». La conferma su WhatsApp si promette
 *  solo se parte (`confirmation_on_whatsapp` del server): la leggeva anche chi ha
 *  spento i promemoria (12-10 della revisione del 22/12/2026). */
export function whereItIs(appt, t) {
  return appt?.confirmation_on_whatsapp
    ? t('Ti arriva la conferma su WhatsApp 💫', 'You’ll get your confirmation on WhatsApp 💫')
    : t('Lo trovi in «Prenotazioni» 💫', 'You’ll find it under “Bookings” 💫');
}

/** Dove si svolge la visita, «Mare · Lungomare 5»; '' se non lo si dice.
 *  `appt.location` arriva solo quando le sedi prenotabili online sono più di
 *  una: con una sede sola la scheda della visita resta quella di prima. Prima
 *  la sede compariva solo nel riepilogo della prenotazione, e il giorno dopo
 *  la cliente non la trovava scritta da nessuna parte (rilievo #34). */
export function apptPlaceLabel(appt) {
  const place = appt?.location;
  if (!place?.name) return '';
  return place.address ? `${place.name} · ${place.address}` : place.name;
}
