// hours.js — gli orari di apertura che la Home mostra in fondo, sotto il nome
// del salone. Logica pura, senza React: la caricano anche i test con `node --test`.
//
// La Home mostrava sempre gli orari del salone (il testo del branding), anche
// quando una sede ha orari suoi (Impostazioni → Sedi): con Mare aperto la
// domenica e il Centro no, la cliente con la visita a Mare leggeva «Dom
// chiuso». Senza orari per sede la Home è quella di sempre.
import { WEEKDAYS_SHORT_EN, WEEKDAYS_SHORT_IT } from '@youty/shared';

/** Vero se la sede ha orari suoi (`opening_hours_week` di `/public/locations`;
 *  null = quelli del salone). */
export const hasOwnHours = (loc) => !!loc?.opening_hours_week && Object.keys(loc.opening_hours_week).length > 0;

const short = (hm) => {
  const [h, m] = String(hm).split(':');
  return `${Number(h)}:${m || '00'}`;
};

/** La settimana ({"0": [["09:00","13:00"],["14:00","19:00"]], …}, 0 = lunedì) in
 *  una riga: «Lun–Ven 9:00–13:00, 14:00–19:00 · Sab 9:00–13:00 · Dom chiuso»,
 *  come il riassunto del server (`core.services.opening_hours_text`), nella
 *  lingua dell'app. '' senza orari. */
export function weekText(week, lang, t) {
  if (!week || !Object.keys(week).length) return '';
  const days = lang === 'en' ? WEEKDAYS_SHORT_EN : WEEKDAYS_SHORT_IT;
  const groups = [];   // [primo giorno, ultimo giorno, orari]
  for (let d = 0; d < 7; d += 1) {
    const ranges = week[String(d)] || week[d] || [];
    const label = ranges.map(([a, b]) => `${short(a)}–${short(b)}`).join(', ') || t('chiuso', 'closed');
    const last = groups[groups.length - 1];
    if (last && last[2] === label && last[1] === d - 1) last[1] = d;
    else groups.push([d, d, label]);
  }
  return groups.map(([a, b, label]) => `${a === b ? days[a] : `${days[a]}–${days[b]}`} ${label}`).join(' · ');
}

/** Gli orari della Home, righe { name, text } (name null = senza il nome della sede).
 *  `salonText`: gli orari del salone (il testo del branding); `locations`: le
 *  sedi prenotabili online (null finché non arrivano, o senza risposta);
 *  `visitLocationId`: la sede della prossima visita della cliente.
 *  - nessuna sede prenotabile con orari suoi: quelli del salone, come sempre;
 *  - la prossima visita in una sede prenotabile: gli orari di quella sede;
 *  - una sede prenotabile sola: i suoi orari;
 *  - altrimenti ogni sede prenotabile con il suo nome.
 *  Una sede senza orari suoi ha quelli del salone. */
export function homeHours({ salonText = '', locations = null, visitLocationId = null, lang = 'it', t }) {
  const places = Array.isArray(locations) ? locations : [];
  if (!places.some(hasOwnHours)) return salonText ? [{ name: null, text: salonText }] : [];
  const row = (loc, name) => ({ name, text: hasOwnHours(loc) ? weekText(loc.opening_hours_week, lang, t) : salonText });
  const visit = visitLocationId != null ? places.find((l) => l.id === visitLocationId) : null;
  const rows = visit ? [row(visit, visit.name)]
    : places.length === 1 ? [row(places[0], null)]
      : places.map((l) => row(l, l.name));
  return rows.filter((r) => r.text);
}
