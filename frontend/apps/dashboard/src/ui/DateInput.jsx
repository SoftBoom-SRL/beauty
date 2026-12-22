// DateInput — il campo «giorno» di ciò che si ricarica a ogni data (i pannelli
// dell'agenda, «Vai a una data», la cassa, i filtri «Dal / Al»): dice un giorno
// (`onPick`) solo quando è una data piena, fra `min` e `max`.
// Scrivendo l'anno a tastiera il browser passa per 0002, 0020 e 0202, date
// valide per lui: l'agenda dietro al pannello saltava a «Dic 1902», vuota, con
// «Data non valida» a ogni cifra (09-15 della revisione del 22/12/2026).
// Quello che si sta scrivendo resta nel campo; uscendo, se non è un giorno,
// torna quello di prima. `optional`: il campo si può svuotare (`onPick('')`).
import { useState } from 'react';

/** Vero per una data da cui saltare, "YYYY-MM-DD" dal 1900 in poi (gli anni 0–99
 *  di Date sono il Novecento). */
function plausibleDate(value) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(value || ''));
  return !!m && Number(m[1]) >= 1900;
}

export default function DateInput({ value = '', min, max, optional = false, onPick, ...rest }) {
  const [draft, setDraft] = useState(null);   // ciò che si sta scrivendo, finché non è un giorno
  const change = (e) => {
    const day = e.target.value;
    // `min` e `max` nel campo sono solo un segno: da tastiera si va anche fuori
    const ok = day ? plausibleDate(day) && (!min || day >= min) && (!max || day <= max) : optional;
    setDraft(ok ? null : day);
    if (ok && day !== value) onPick(day);
  };
  return <input type="date" {...rest} value={draft ?? value} min={min} max={max} onChange={change} onBlur={() => setDraft(null)} />;
}
