// locationHours.js — gli orari di apertura propri di una sede (Impostazioni →
// Sedi), logica pura provata con node --test. Gli orari erano gli stessi in
// tutte le sedi: se Mare apre la domenica e il Centro no, la domenica era
// chiusa ovunque o aperta ovunque. Si scrivono come testo per giorno,
// «9–13, 14–19» (vuoto = chiuso), e si mandano nel formato degli orari del
// salone ({"0": [["09:00","13:00"],["14:00","19:00"]], …}).
import { WEEKDAYS as DAYS, fmtRange, parseRange } from '../staff/lib.js';

const hm = (min) => `${String(Math.floor(min / 60)).padStart(2, '0')}:${String(min % 60).padStart(2, '0')}`;
const toMin = (s) => { const [h, m] = String(s).split(':').map(Number); return h * 60 + (m || 0); };

/** La scelta «come il salone / propri» serve solo con più di una sede (anche
 *  quella che si sta creando); resta se la sede ha già orari suoi, per poterli
 *  togliere. */
export function showLocationHours(locations, edit) {
  if (edit?.opening_hours_week) return true;
  return (locations || []).length + (edit?.id ? 0 : 1) > 1;
}

/** Orari della settimana → sette testi «9–13, 14–19» ('' = chiuso). */
export function hoursTexts(week) {
  return DAYS.map((_, d) => ((week?.[String(d)] || week?.[d] || [])
    .map(([a, b]) => fmtRange(toMin(a), toMin(b)))
    .join(', ')));
}

/** Sette testi → orari della settimana. Errore con il giorno e il motivo se un
 *  testo non si legge o due fasce si sovrappongono. */
export function weekFromTexts(texts, t) {
  const week = {};
  DAYS.forEach((day, d) => {
    const label = t(...day);
    const ranges = [];
    for (const part of String(texts?.[d] || '').split(/[,;]/).map((p) => p.trim()).filter(Boolean)) {
      if (/^(chius|closed)/i.test(part)) continue;   // «chiuso» come il giorno vuoto
      const range = parseRange(part);
      if (range === undefined) throw new Error(t(`Orario non valido (${label})`, `Invalid hours (${label})`));
      if (range) ranges.push(range);
    }
    ranges.sort((x, y) => x[0] - y[0]);
    ranges.forEach((r, i) => {
      if (ranges[i + 1] && ranges[i + 1][0] < r[1]) throw new Error(t(`Fasce sovrapposte (${label})`, `Overlapping ranges (${label})`));
    });
    week[String(d)] = ranges.map(([a, b]) => [hm(a), hm(b)]);
  });
  return week;
}

/** Il valore di `opening_hours_week` da mandare: null = come il salone. */
export function locationHoursPayload(mode, texts, t) {
  return mode === 'own' ? weekFromTexts(texts, t) : null;
}
