// links.js — i collegamenti verso fuori dall'app: le indicazioni per il salone
// e l'appuntamento da aggiungere al calendario del telefono.
// Logica pura (downloadIcs tocca il DOM solo quando la si chiama): la caricano
// anche i test con `node --test`.
import { parseISO } from '@youty/shared';
import { apptMinutes, apptServiceNames } from './appointments.js';
import { inLang } from './catalog.js';

/** Google Maps: cerca il salone per nome. Con la sede della visita (`place`,
 *  l'`appt.location` che arriva solo con più sedi prenotabili) cerca il salone
 *  in quella sede, con l'indirizzo: «Indicazioni» portava al nome del salone,
 *  cioè di solito alla sede principale, anche per una visita nell'altra. */
export function mapsUrl(brand, place = null) {
  const query = place?.name
    ? [brand?.name, place.name, place.address].filter(Boolean).join(', ')
    : (brand?.name || '');
  return 'https://www.google.com/maps/search/?api=1&query=' + encodeURIComponent(query);
}

/** Il LOCATION dell'evento: il salone e, se la visita la dice, la sua sede con
 *  l'indirizzo. Virgole, punti e virgola e a capo diventano spazi. */
function icsLocation(appt, brandName) {
  const place = appt?.location;
  const parts = place?.name ? [brandName, place.name, place.address] : [brandName];
  return parts.filter(Boolean).map((p) => p.replace(/[\n,;]/g, ' ')).join(' - ');
}

/** Build an .ics data URL for an appointment (client-side add-to-calendar). */
export function icsDataUrl(appt, brandName, lang) {
  // Orari in UTC (la Z finale): un .ics con l'ora "fluttuante" veniva
  // interpretato dal calendario nel fuso del telefono, e un appuntamento preso
  // dall'estero finiva in agenda all'ora sbagliata.
  const pad = (n) => String(n).padStart(2, '0');
  const fmt = (d) => `${d.getUTCFullYear()}${pad(d.getUTCMonth() + 1)}${pad(d.getUTCDate())}T${pad(d.getUTCHours())}${pad(d.getUTCMinutes())}00Z`;
  const start = parseISO(appt.start);
  const end = appt.end ? parseISO(appt.end) : new Date(start.getTime() + apptMinutes(appt) * 60000);
  const summary = (apptServiceNames(appt, lang) || inLang('Appuntamento', 'Appointment', lang)) + (brandName ? ' — ' + brandName : '');
  const where = icsLocation(appt, brandName);
  const ics = [
    'BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//youty//client-app//IT', 'BEGIN:VEVENT',
    `UID:appt-${appt.id}@youty`, `DTSTAMP:${fmt(new Date())}`, `DTSTART:${fmt(start)}`, `DTEND:${fmt(end)}`,
    `SUMMARY:${summary.replace(/[\n,;]/g, ' ')}`, where ? `LOCATION:${where}` : null,
    'END:VEVENT', 'END:VCALENDAR',
  ].filter(Boolean).join('\r\n');
  return 'data:text/calendar;charset=utf-8,' + encodeURIComponent(ics);
}

export function downloadIcs(appt, brandName, lang) {
  const a = document.createElement('a');
  a.href = icsDataUrl(appt, brandName, lang);
  a.download = 'appuntamento.ics';
  document.body.appendChild(a);
  a.click();
  a.remove();
}
