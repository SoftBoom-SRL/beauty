// helpers.js — clienti section utilities (pure functions, no React).
import { MONTHS_LONG_EN, MONTHS_LONG_IT, MONTHS_SHORT_EN, MONTHS_SHORT_IT, fmtTime, nameIn, salonDateParts, todayStr } from '@youty/shared';
import { composeReward } from '../fedelta/meta.js';

/* Shared input style used across the section's forms (from the prototype). */
export const inputCss = {
  border: '1px solid var(--hair)', borderRadius: 10, outline: 'none', fontSize: 14.5,
  padding: '10px 12px', fontFamily: 'var(--sans)', background: 'var(--surface)',
  width: '100%', boxSizing: 'border-box', color: 'var(--ink)',
};

/* Reliability score → color + label (thresholds from the prototype: 85 / 60). */
export function relMeta(score, t) {
  if (score >= 85) return { color: 'var(--ok)', label: t('Ottima', 'Excellent') };
  if (score >= 60) return { color: 'var(--warn)', label: t('Buona', 'Good') };
  return { color: 'var(--danger)', label: t('Da seguire', 'Watch') };
}

/* Reliability filter key → API range params. */
export function relRange(key) {
  if (key === 'good') return { reliability_min: 85 };
  if (key === 'watch') return { reliability_min: 60, reliability_max: 84 };
  if (key === 'risk') return { reliability_max: 59 };
  return {};
}

/** I parametri dell'elenco per i filtri «Nuove» e «Lista nera» del menu
 *  Categoria: solo quando sono scelti, così gli altri filtri chiedono al server
 *  esattamente quello di prima. */
export function markParams(seg) {
  if (seg === '__new') return { is_new: true };
  if (seg === '__blacklist') return { blacklisted: true };
  return {};
}

/** «In lista nera dal 3 novembre · da Sole»: la riga sotto il titolo del riquadro. */
export function blacklistSince(c, t, fmtDate) {
  if (!c?.blacklisted_at) return '';
  return t(`In lista nera dal ${fmtDate(c.blacklisted_at)}`, `Blacklisted since ${fmtDate(c.blacklisted_at)}`);
}

/** L'affidabilità non si scrive più a mano: la calcola il gestionale
 *  (clients.services.reliability_basis). Qui come lo si spiega nella scheda:
 *  la regola e i conteggi degli ultimi 12 mesi da `reliability_basis`
 *  (null se il server non li ha mandati: si dice solo la regola).
 *  → { rule, counts } */
export function reliabilityExplain(basis, t) {
  const rule = t(
    'Calcolata dal gestionale sugli ultimi 12 mesi: si parte da 100, meno 25 per ogni giorno con un no-show e 10 per ogni giorno con un annullamento tardivo.',
    'Calculated over the last 12 months: it starts at 100, minus 25 for each day with a no-show and 10 for each day with a late cancellation.',
  );
  if (!basis) return { rule, counts: '' };
  const n = Number(basis.no_shows) || 0;
  const l = Number(basis.late_cancellations) || 0;
  if (!n && !l) return { rule, counts: t('Nessun no-show né annullamento tardivo in 12 mesi', 'No no-shows or late cancellations in 12 months') };
  const parts = [];
  if (n) parts.push(t(`${n} no-show`, `${n} no-show${n === 1 ? '' : 's'}`));
  if (l) parts.push(t(`${l} annullament${l === 1 ? 'o' : 'i'} tardiv${l === 1 ? 'o' : 'i'}`, `${l} late cancellation${l === 1 ? '' : 's'}`));
  return { rule, counts: parts.join(' · ') + t(' in 12 mesi', ' in 12 months') };
}

/* ---- Telefono e «si contatta tramite» ----
 * Una scheda può non avere un numero suo (la bambina, chi riceve un regalo,
 * la seconda persona che usa lo stesso numero): i messaggi vanno al numero di
 * `contact`, se c'è (Client.contact_phone lato server). */

/** Il telefono come si legge in lista e in testata: il numero, «tramite
 *  Laura Rossi» o «senza telefono». → { kind: 'phone'|'contact'|'none', text } */
export function phoneLine(c, t) {
  if (c?.phone) return { kind: 'phone', text: c.phone };
  if (c?.contact) return { kind: 'contact', text: t(`tramite ${c.contact.full_name}`, `via ${c.contact.full_name}`) };
  return { kind: 'none', text: t('senza telefono', 'no phone') };
}

/** Il numero a cui scrivere o telefonare: il suo, altrimenti quello del contatto ('' se nessuno). */
export function reachPhone(c) {
  return c?.phone || c?.contact?.phone || '';
}

/** Dall'errore della creazione o della modifica, chi ha già il numero scritto:
 *  al «telefono già registrato» il server aggiunge `phone_holder_id`, il nome
 *  e `contact_allowed`. Madre e figlia, coppie: invece del solo rifiuto si
 *  propone di usare quel numero come contatto.
 *  → { id, name, allowed } (allowed = può fare da contatto) oppure null. */
export function phoneHolderOf(err) {
  const d = err?.data;
  if (err?.status !== 400 || !d?.phone_holder_id) return null;
  return { id: d.phone_holder_id, name: d.phone_holder_name || '', allowed: !!d.contact_allowed };
}

/** Archiviare chi fa da contatto scollega chi passa da lei (il server lo fa e
 *  lo dice): la conferma lo avvisa prima. `deps` = `dependents` della scheda.
 *  → la frase, o '' se nessuna scheda passa da lei. */
export function dependentsNotice(deps, t) {
  const names = (deps || []).map((d) => d.full_name).filter(Boolean);
  if (!names.length) return '';
  const list = names.join(', ');
  return names.length === 1
    ? t(`${list} si contatta tramite questa scheda: archiviandola perde il collegamento e resta senza numero di contatto.`, `${list} is contacted via this profile: archiving it removes the link, leaving no contact number.`)
    : t(`${list} si contattano tramite questa scheda: archiviandola perdono il collegamento e restano senza numero di contatto.`, `${list} are contacted via this profile: archiving it removes the link, leaving them with no contact number.`);
}

/** Archiviare chi ha appuntamenti da fare non li disdice, e i messaggi WhatsApp
 *  automatici (conferme, promemoria) a una scheda archiviata non partono: la
 *  conferma non ne parlava. `n` = `upcoming_visits` della scheda. → la frase, o ''. */
export function upcomingNotice(n, t) {
  if (!n) return '';
  return n === 1
    ? t('C’è ancora un appuntamento da fare: resta in agenda, ma senza più conferme e promemoria WhatsApp.', 'There is still one appointment to come: it stays in the calendar, but without WhatsApp confirmations and reminders.')
    : t(`Ci sono ancora ${n} appuntamenti da fare: restano in agenda, ma senza più conferme e promemoria WhatsApp.`, `There are still ${n} appointments to come: they stay in the calendar, but without WhatsApp confirmations and reminders.`);
}

/** Quanto la cliente deve ancora (sales.dues), in euro; null se niente o se
 *  il dato è nascosto (senza il permesso «vendite» arriva null, mai 0). */
export function amountDue(c) {
  const v = Number(c?.amount_due);
  return Number.isFinite(v) && Math.round(v * 100) > 0 ? v : null;
}

/* ---- «Cancella i dati personali» (ErasureBox) ---- */

/** Che cosa è ancora in sospeso con la cliente (`blockers` di GET …/erasure),
 *  una riga l'uno con quello che c'è da fare; `eur` scrive l'importo. */
export function erasureBlocks(blockers, t, eur) {
  const say = {
    visits: (n) => (n === 1
      ? t('un appuntamento in agenda, da disdire o chiudere', 'one appointment in the agenda, to cancel or close')
      : t(`${n} appuntamenti in agenda, da disdire o chiudere`, `${n} appointments in the agenda, to cancel or close`)),
    due: (n, amount) => t(`${eur(Number(amount))} da saldare in cassa`, `${eur(Number(amount))} to settle at the till`),
    refunds: (n) => (n === 1 ? t('una caparra da rimborsare', 'one deposit to refund') : t(`${n} caparre da rimborsare`, `${n} deposits to refund`)),
    orders: (n) => (n === 1 ? t('un ordine online da concludere', 'one online order to complete') : t(`${n} ordini online da concludere`, `${n} online orders to complete`)),
  };
  return (blockers || []).map((b) => say[b.code](b.count, b.amount));
}

/** Quello che resta sulla scheda senza nome: «12 visite e 10 vendite, per i conti del salone». */
export function erasureKeeps({ visits, sales }, t) {
  const v = visits === 1 ? t('una visita', 'one visit') : t(`${visits} visite`, `${visits} visits`);
  const s = sales === 1 ? t('una vendita', 'one sale') : t(`${sales} vendite`, `${sales} sales`);
  const kept = [visits ? v : '', sales ? s : ''].filter(Boolean);
  return kept.length
    ? t(`${kept.join(' e ')}, per i conti del salone.`, `${kept.join(' and ')}, for the salon’s books.`)
    : t('niente, non è mai venuta.', 'nothing, she has never visited.');
}

/** L'avviso dopo la cancellazione: chi si contattava tramite lei resta senza
 *  numero, e la carta può essere rimasta su Stripe (si riprova dalla scheda). */
export function erasureToast({ unlinked_dependents: unlinked, card_left: cardLeft }, t) {
  const names = (unlinked || []).map((d) => d.full_name).join(', ');
  const parts = [t('Dati personali cancellati', 'Personal data erased')];
  if (names) parts.push(t(`senza più un numero di contatto: ${names}`, `no contact number any more: ${names}`));
  if (cardLeft) parts.push(t('la carta salvata è ancora su Stripe: riprova dalla scheda', 'the saved card is still on Stripe: try again from the profile'));
  return { msg: parts.join(' · '), icon: cardLeft ? 'alert' : 'check' };
}

/** Segnalazioni `client.reactivation_requested` ancora da gestire, una per
 *  scheda, dalla più recente. Gli eventi del feed arrivano dal più recente:
 *  una riattivazione successiva (`client.updated` con `is_active` fra i
 *  `fields`) chiude le segnalazioni precedenti della stessa scheda. */
export function reactivationRequests(events, dismissed = new Set()) {
  const handled = new Set(), out = [];
  for (const e of events || []) {
    const id = e.payload?.client_id;
    if (!id) continue;
    if (e.type === 'client.updated' && (e.payload.fields || []).includes('is_active')) { handled.add(id); continue; }
    if (e.type !== 'client.reactivation_requested' || handled.has(id) || dismissed.has(e.id)) continue;
    handled.add(id);
    out.push(e);
  }
  return out;
}

export function initialsOf(name) {
  return String(name || '')
    .split(/\s+/).filter(Boolean).map((w) => w[0]).slice(0, 2).join('').toUpperCase() || '?';
}

/* Il PUT della scheda porta SOLO i campi cambiati (contratto C15).
 *
 * Prima ogni salvataggio — un'etichetta, la lingua, «Rimuovi caparra» —
 * rimandava tutta la copia letta all'apertura della scheda, consensi compresi:
 * se nel frattempo la cliente aveva revocato il marketing dall'app, un clic
 * della reception glielo ridava e cancellava la data della revoca (14-05); lo
 * stesso per lingua, email e promemoria cambiati dall'app (06-10). Il server
 * applica solo i campi presenti nel corpo: quello che l'operatrice non ha
 * toccato non si manda.
 *
 * Gli identificativi Stripe non si mandano mai: li scrive il server quando la
 * carta viene registrata davvero (accettarli dal client permetteva di copiare
 * la carta della cliente A sulla scheda B). */

/* Campi del modulo «Modifica cliente», letti dalla scheda come il modulo li
 * mostra (stesso «vuoto»), così un campo non toccato risulta uguale. */
const EDITABLE = {
  first_name: (c) => c.first_name || '',
  last_name: (c) => c.last_name || '',
  phone: (c) => c.phone || '',
  // «si contatta tramite»: l'id della scheda, null se nessuna (null scollega)
  contact_client_id: (c) => c.contact?.id ?? null,
  wa: (c) => !!c.wa,
  email: (c) => c.email || '',
  lang: (c) => c.lang || 'it',
  category_ids: (c) => (c.categories || []).map((x) => x.id),
  gender: (c) => c.gender || '',
  birthday: (c) => c.birthday || null,   // 'YYYY-MM-DD' | '--MM-DD' | null
  origin: (c) => c.origin || '',
  since: (c) => c.since || null,
  deposit_always: (c) => !!c.deposit_always,
  whatsapp_reminders: (c) => !!c.whatsapp_reminders,
};

const sameIds = (a, b) => a.length === b.length && [...a].sort().join(',') === [...b].sort().join(',');

/** Scheda letta all'apertura + valori del modulo → solo le chiavi cambiate.
 *  Le chiavi sconosciute del modulo si ignorano (non sono campi della scheda). */
export function clientChanges(orig, next) {
  const out = {};
  for (const [k, v] of Object.entries(next)) {
    const read = EDITABLE[k];
    if (!read) continue;
    const before = read(orig || {});
    const same = Array.isArray(before) ? sameIds(before, v || []) : before === v;
    if (!same) out[k] = v;
  }
  return out;
}

/* ---- Consensi: le date le scrive il server (C15) ----
 * Quando un flag cambia il server segna `<flag>_at` (dato) o
 * `<flag>_revoked_at` (revocato). Qui si mostra solo quello che c'è davvero:
 * la scheda prometteva di conservare «la data di raccolta» che nessuno
 * scriveva (14-14). */
const isStamp = (v) => typeof v === 'string' && v !== '' && !Number.isNaN(Date.parse(v));

/** → { kind: 'given' | 'revoked', at: ISO } oppure null se la data non c'è. */
export function consentStamp(consents, key) {
  const cs = consents || {};
  if (cs[key]) return isStamp(cs[`${key}_at`]) ? { kind: 'given', at: cs[`${key}_at`] } : null;
  return isStamp(cs[`${key}_revoked_at`]) ? { kind: 'revoked', at: cs[`${key}_revoked_at`] } : null;
}

const monthShort = (m, lang) => (lang === 'en' ? MONTHS_SHORT_EN : MONTHS_SHORT_IT)[m - 1];

/* "12 mar 2026 · 15:30" from an ISO datetime, localized. */
export function dateTimeLabel(iso, lang) {
  if (!iso) return '';
  // Ora del salone, non del dispositivo (vedi shared/format.js).
  const p = salonDateParts(iso);
  return `${p.day} ${monthShort(p.month, lang)} ${p.year} · ${fmtTime(iso)}`;
}

/* "12 mar 2026" from an ISO date/datetime. */
export function dateLabel(iso, lang) {
  if (!iso) return '';
  // Una data pura («cliente dal» 2021-05-10) è già un giorno del calendario:
  // letta come istante (mezzanotte UTC) e riportata sul fuso del salone,
  // in un salone a ovest di Greenwich diventava il giorno prima.
  const d = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(iso));
  if (d) return `${Number(d[3])} ${monthShort(Number(d[2]), lang)} ${d[1]}`;
  return dateTimeLabel(iso, lang).split(' · ')[0];
}

/** Giorno e mese della timeline dello storico, sul calendario del SALONE:
 *  `new Date(iso).getDate()` era il giorno del dispositivo, e da una postazione
 *  su un altro fuso le visite serali cambiavano giorno (14-13, 06-18).
 *  → { day, month: 'mar', year: '' | '25' } (anno solo se non è quello in corso). */
export function timelineDate(iso, lang, today = todayStr()) {
  const p = salonDateParts(iso);
  return {
    day: p.day,
    month: monthShort(p.month, lang),
    year: p.year === Number(String(today).slice(0, 4)) ? '' : String(p.year).slice(2),
  };
}

/** Lo stato d'incasso di una visita nello storico: 'paid' (ha la sua vendita),
 *  'due' (la vendita c'è ma resta qualcosa da saldare, `sale.amount_due`),
 *  'shared' (incassata nel conto unico di un'altra visita della stessa cliente,
 *  `covered_by_sale`), 'expected' (deve ancora venire) o 'unpaid'. La visita
 *  chiusa nel conto dell'altra risultava «non incassato», e quella con un
 *  resto da pagare «incassato». */
export function visitPaidState(entry, upcoming) {
  if (entry?.sale) return Number(entry.sale.amount_due || 0) > 0 ? 'due' : 'paid';
  if (entry?.covered_by_sale) return 'shared';
  return upcoming ? 'expected' : 'unpaid';
}

/** Caparra di una visita come va mostrata nello storico, o null se non c'è.
 *  Prima si guardava solo «pagata» e se ne mostrava l'intero `deposit_amount`:
 *  dopo un rimborso parziale di 10 € su 30 la scheda diceva 30 €, e una
 *  caparra da restituire o in rimborso non compariva affatto (14-25).
 *  → { kind: 'paid'|'refund_due'|'refunding'|'refunded'|'forfeited', amount, refunded } */
export function depositBadge(a) {
  const amount = Number(a?.deposit_amount || 0);
  const refunded = Number(a?.deposit_refunded_amount || 0);
  // in centesimi interi: gli importi arrivano come stringhe decimali del server
  const left = Math.max(0, Math.round(amount * 100) - Math.round(refunded * 100)) / 100;
  switch (a?.deposit_status) {
    case 'paid': {
      // quello che resta in cassa e si detrae al conto (deposit_credit)
      const credit = a.deposit_credit != null ? Number(a.deposit_credit) : left;
      return credit > 0
        ? { kind: 'paid', amount: credit, refunded }
        : { kind: 'refunded', amount: refunded || amount, refunded };
    }
    case 'refund_due': return { kind: 'refund_due', amount: left, refunded };
    case 'refunding': return { kind: 'refunding', amount: left, refunded };
    case 'refunded': return { kind: 'refunded', amount: refunded || amount, refunded };
    case 'forfeited': return { kind: 'forfeited', amount: left, refunded };
    default: return null;   // nessuna caparra, o richiesta e non ancora pagata
  }
}

/** Premio di un programma fedeltà per il Wallet della scheda: la stessa
 *  etichetta della sezione Fedeltà (composeReward). La versione locale
 *  cercava 'percent'/'amount' dentro 'discount_pct'/'gift_card' e scriveva
 *  «Premio: 10.00» (14-21, 07-16). */
export function rewardLabel(p, services, lang) {
  const s = p.reward_type === 'free_service' ? (services || []).find((x) => x.id === p.reward_service_id) : null;
  const name = s ? nameIn(s, lang) : '';
  return composeReward(p.reward_type, p.reward_value, name, lang);
}

/* wa.me link from a phone number (digits only, keeps leading country code). */
export function waHref(phone) {
  const digits = String(phone || '').replace(/[^\d]/g, '');
  return digits ? `https://wa.me/${digits}` : null;
}

/* Technical sheet fields — prototype TECH_FIELDS mapped onto the API's flat
 * TechnicalSheetIn/Out columns. `params` is a JSON object on the API: the
 * prototype's single free-text field is stored as { text: "…" }. */
export const TECH_FIELDS = (t) => ([
  { k: 'treatment', label: t('Trattamento eseguito', 'Treatment performed'), type: 'text', required: true, ph: t('es. Gel, Balayage, Pulizia viso…', 'e.g. Gel, Balayage, Facial…') },
  { k: 'zone', label: t('Zona / area trattata', 'Area treated'), type: 'text', ph: t('es. mani, viso, capelli, gambe', 'e.g. hands, face, hair, legs') },
  { k: 'products', label: t('Prodotti utilizzati', 'Products used'), type: 'text', ph: t('marca, linea, tonalità…', 'brand, line, shade…') },
  { k: 'params', label: t('Parametri / impostazioni', 'Parameters / settings'), type: 'text', ph: t('es. formula, vol., tempo di posa, potenza', 'e.g. formula, vol., processing, intensity') },
  { k: 'outcome', label: t('Esito', 'Outcome'), type: 'select', opts: [t('Ottimo', 'Excellent'), t('Buono', 'Good'), t('Da monitorare', 'To monitor'), t('Reazione / problema', 'Reaction / issue')] },
  { k: 'duration_hold', label: t('Durata / tenuta', 'Duration / hold'), type: 'text', ph: t('es. 90 min · tenuta 3 settimane', 'e.g. 90 min · holds 3 weeks') },
  { k: 'advice', label: t('Consigli post-trattamento', 'Aftercare advice'), type: 'textarea' },
  { k: 'protocol', label: t('Note di protocollo', 'Protocol notes'), type: 'textarea' },
  { k: 'next_step', label: t('Prossimo step consigliato', 'Recommended next step'), type: 'text', ph: t('es. richiamo a 4 settimane', 'e.g. follow-up in 4 weeks') },
]);

/* Read a sheet field for display; `params` object → its text / joined pairs. */
export function sheetVal(sheet, key) {
  const v = sheet[key];
  if (key === 'params') {
    if (!v || typeof v !== 'object') return v || '';
    if (typeof v.text === 'string') return v.text;
    return Object.entries(v).map(([k, x]) => `${k}: ${x}`).join(' · ');
  }
  return v || '';
}

/* ---- Genere: definizione condivisa in ui/GenderPicker.jsx ----
 * Si importa da lì, non da qui: ri-esportarla tirava un .jsx dentro questo
 * modulo di funzioni pure, che così non si poteva provare con `npm test`. */

/* ---- Compleanno: 'YYYY-MM-DD' (anno noto) oppure '--MM-DD' (solo giorno e mese) ----
 * Alcune clienti non vogliono dire l'età ma dicono volentieri quando festeggiano:
 * l'API accetta e restituisce il formato ISO 8601 senza anno.
 * I mesi italiani sono minuscoli, come dentro una data («15 marzo»); gli
 * inglesi con la maiuscola («March 15»). */
export const MONTHS_IT = MONTHS_LONG_IT.map((m) => m.toLowerCase());
export const MONTHS_EN = MONTHS_LONG_EN;

/** → { d, m, y } (y = null se l'anno non è noto) oppure null */
export function parseBirthday(v) {
  if (!v) return null;
  let m = /^--(\d{2})-(\d{2})$/.exec(v);
  if (m) return { d: Number(m[2]), m: Number(m[1]), y: null };
  m = /^(\d{4})-(\d{2})-(\d{2})/.exec(v);
  if (m) return { d: Number(m[3]), m: Number(m[2]), y: Number(m[1]) };
  return null;
}
/** { d, m, y } → stringa API ('' se incompleto) */
export function buildBirthday({ d, m, y }) {
  if (!d || !m) return '';
  const pad = (n) => String(n).padStart(2, '0');
  return y ? `${y}-${pad(m)}-${pad(d)}` : `--${pad(m)}-${pad(d)}`;
}
/** Giorni del mese; col calendario vero se l'anno (4 cifre) c'è, altrimenti
 *  un anno bisestile (senza anno il 29 febbraio è un compleanno valido). */
export function daysInMonth(m, y) {
  if (!m) return 31;
  const year = /^\d{4}$/.test(String(y || '')) ? Number(y) : 2000;
  return new Date(Date.UTC(year, Number(m), 0)).getUTCDate();
}

/** Selettori del compleanno ({ d, m, y } come stringhe) + modifica →
 *  { part, value }: lo stato dei selettori e la stringa API da salvare.
 *  - un giorno che il nuovo mese (o anno) non ha si toglie: «31» e poi
 *    aprile spariva a video ma restava nel valore, «--04-31», e il salvataggio
 *    rispondeva 400 (14-23);
 *  - senza giorno o mese il compleanno è '' (da cancellare): prima non si
 *    emetteva niente e al salvataggio restava quello vecchio;
 *  - un anno a metà (meno di 4 cifre) non conta ancora. */
export function birthdayEdit(part, patch) {
  const next = { ...part, ...patch };
  if (next.d && next.m && Number(next.d) > daysInMonth(next.m, next.y)) next.d = '';
  const year = /^\d{4}$/.test(next.y || '') ? Number(next.y) : null;
  const value = next.d && next.m ? buildBirthday({ d: Number(next.d), m: Number(next.m), y: year }) : '';
  return { part: next, value };
}

/** "15 marzo" · "15 marzo 1990" */
export function formatBirthday(v, lang) {
  const b = parseBirthday(v);
  if (!b) return '';
  const months = lang === 'en' ? MONTHS_EN : MONTHS_IT;
  const base = lang === 'en' ? `${months[b.m - 1]} ${b.d}` : `${b.d} ${months[b.m - 1]}`;
  return b.y ? `${base} ${b.y}` : base;
}
/** giorni al prossimo compleanno (0 = oggi), null se non impostato.
 *  «Oggi» è quello del SALONE (todayStr): con la mezzanotte del dispositivo
 *  una postazione su un altro fuso annunciava il compleanno il giorno sbagliato.
 *  Aritmetica in UTC: niente ore saltate col cambio dell'ora. */
export function daysToBirthday(v, today = todayStr()) {
  const b = parseBirthday(v);
  if (!b) return null;
  const [y, m, d] = String(today).split('-').map(Number);
  const t0 = Date.UTC(y, m - 1, d);
  let next = Date.UTC(y, b.m - 1, b.d);
  if (next < t0) next = Date.UTC(y + 1, b.m - 1, b.d);
  return Math.round((next - t0) / 86400000);
}

/** La Exclusive Card nella testata della scheda: la scadenza si leggeva solo
 *  aprendo il Portafoglio, e in reception non la vedeva nessuno (Beauty
 *  Boutique, 11/2026). `m` è `membership` di GET …/exclusive-cards/client/{id};
 *  → null senza iscrizione, altrimenti { tone: 'ok' | 'warn' | 'off', text }.
 *  Entro 30 giorni dalla scadenza il segno si fa arancione, per proporre il
 *  rinnovo anticipato. */
export function exclusiveBadge(m, t, lang) {
  if (!m || !m.expires_on) return null;
  const day = dateLabel(m.expires_on, lang);
  if (!m.active) return { tone: 'off', text: t(`Exclusive Card scaduta il ${day}`, `Exclusive Card expired on ${day}`) };
  if (m.days_left != null && m.days_left <= 30) return { tone: 'warn', text: t(`Exclusive Card scade il ${day}`, `Exclusive Card expires on ${day}`) };
  return { tone: 'ok', text: t(`Exclusive Card fino al ${day}`, `Exclusive Card until ${day}`) };
}
