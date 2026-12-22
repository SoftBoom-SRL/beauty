// @youty/shared — raw ESM, consumed directly by Vite (no build step).

export { api, qs, mediaUrl, API_URL, setTokenProvider, setOnUnauthorized } from './api.js';
// L'errore dell'API e il testo o il toast che se ne mostra (logica pura).
//   catch (err) { toastApiError(err, fireToast, t); }  ·  setErr(apiErrorText(err, t))
export { ApiError, apiErrorText, toastApiError } from './apiErrors.js';
// Una richiesta mandata due volte si registra una volta sola: la chiave degli incassi
// e delle prenotazioni, e gli invii di cui non si sa ancora l'esito (logica pura).
export { forgetSent, leftUnknown, sendOnce, unanswered } from './sendOnce.js';
// Copia negli appunti che dice se è riuscita (logica pura):
//   fireToast(await copyText(link) ? { msg: 'Copiato', … } : { msg: 'Copia non riuscita', … })
export { copyText } from './clipboard.js';
// Il testo sopra il colore del brand, bianco o inchiostro (logica pura).
export { onColor } from './brandColor.js';

// Auth stores are namespaced (both expose login/logout/getSession/subscribe):
//   import { staffAuth, clientAuth } from '@youty/shared';
//   staffAuth.hasScope('agenda'); clientAuth.requestOtp(slug, phone);
export * as staffAuth from './staffAuth.js';
export * as clientAuth from './clientAuth.js';

export { SALON_SLUG, resolveSalonSlug } from './salon.js';

export { LangProvider, useT, makeT, storedLang } from './i18n.jsx';

export {
  fmtNumber, fmtEur, fmtEurNoFree, fmtEurOrZero, timeLabel, fmtDur,
  todayStr, toDateStr, parseISO, minutesOfDay, addDays, fmtDate,
  // Fuso del salone: le app lo impostano al boot dal payload del server.
  setSalonTz, salonTz, nowMinutes, isoAtMin,
  salonDateParts, salonTzOpts, fmtTime, toDateTimeLocal, dateTimeLocalToIso,
} from './format.js';

// Importi scritti a mano, con le migliaia («1.250,50»): che cosa resta nel campo
// mentre si scrive, il testo per Number e per il server, il valore nel campo
// (logica pura; NumInput li usa già):
//   onChange={(e) => setAmt(cleanAmount(e.target.value, lang))} … amountText(amt)
export { amountText, cleanAmount, numberField } from './amount.js';

// La dichiarazione di salute mentre la si scrive (logica pura): la bozza, che cosa
// salvare, e che cosa fare se nel frattempo è cambiata altrove.
export { healthBody, healthDraft, healthForm, rebaseHealth, writeHealth } from './health.js';

// Etichette bilingui (logica pura): nameIn(servizio, lang) → name_en o name_it;
// nomi di mesi (0 = gennaio) e giorni (0 = lunedì, come l'API).
export {
  nameIn,
  MONTHS_LONG_IT, MONTHS_LONG_EN, MONTHS_SHORT_IT, MONTHS_SHORT_EN, WEEKDAYS_SHORT_IT, WEEKDAYS_SHORT_EN,
} from './labels.js';

// Telefoni: elenco prefissi + conversioni da/verso E.164 (logica pura).
export {
  COUNTRIES, DEFAULT_ISO2, countryOf,
  splitPhone, joinPhone, formatNational, normalizePhone, isPlausiblePhone,
} from './phone.js';

export * from './ui/index.js';
