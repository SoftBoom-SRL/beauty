// helpers.js — communications: status metadata + date <-> datetime-local conversions.
// Local to this section (no shared statusMeta equivalent exists for the marketing
// `Communication.status` enum, which is draft|scheduled|sent — unrelated to
// appointment/deposit statuses in @youty/shared).
import { MONTHS_SHORT_EN, MONTHS_SHORT_IT, dateTimeLocalToIso, fmtTime, salonDateParts, toDateTimeLocal } from '@youty/shared';

export const COM_STATUS_KEYS = ['draft', 'scheduled', 'sent'];

/** status ∈ draft|scheduled|sent -> { label, color, tint } */
export function comStatusMeta(status, t) {
  switch (status) {
    case 'scheduled': return { label: t('Programmata', 'Scheduled'), color: 'var(--info)', tint: 'var(--surface-2)' };
    case 'sent': return { label: t('Inviata', 'Sent'), color: 'var(--ok)', tint: 'var(--ok-tint)' };
    case 'draft':
    default: return { label: t('Bozza', 'Draft'), color: 'var(--muted)', tint: 'var(--surface-2)' };
  }
}

/** ISO datetime -> "1 lug 2026 · 10:00" (local time, bilingual months). */
export function comWhenLabel(iso, lang) {
  if (!iso) return '';
  const p = salonDateParts(iso);
  const mon = lang === 'en' ? MONTHS_SHORT_EN : MONTHS_SHORT_IT;
  return `${p.day} ${mon[p.month - 1]} ${p.year} · ${fmtTime(iso)}`;
}

/** API ISO datetime -> valore per <input type="datetime-local">, ora del SALONE.
 *  L'invio programmato di una comunicazione si legge e si scrive sull'orologio
 *  del salone: da una postazione su un altro fuso, «lunedì alle 9» partiva a
 *  un'ora diversa da quella scritta nel campo. */
export const isoToDtLocal = toDateTimeLocal;

/** Valore di <input type="datetime-local"> -> ISO dell'istante (ora del salone). */
export const dtLocalToIso = dateTimeLocalToIso;

/** Adesso come valore di <input type="datetime-local"> (ora del salone): il
 *  `min` dei campi di programmazione. */
export const nowDtLocal = () => toDateTimeLocal(new Date());

/** La data di programmazione è già passata (o è adesso)? Una bozza con una
 *  data vecchia, programmata, restava «Programmata» per sempre con una data
 *  passata, e cosa facesse Yourang con un invio già scaduto non era detto
 *  (07-14): il server ora la rifiuta, qui lo si dice prima. */
export function isPastSchedule(dtLocal, now = Date.now()) {
  const iso = dateTimeLocalToIso(dtLocal);
  return !!iso && Date.parse(iso) <= now;
}

const clients = (n, t) => (n === 1 ? t('1 cliente', '1 client') : t(`${n} clienti`, `${n} clients`));

/** Che cosa dire dopo l'invio (o la programmazione), con quante la ricevono davvero. */
export function sentMessage(comm, t) {
  const who = clients(comm.recipients, t);
  return comm.status === 'scheduled'
    ? t(`Invio programmato per ${comWhenLabel(comm.scheduled_at, 'it')} · ${who}`, `Send scheduled for ${comWhenLabel(comm.scheduled_at, 'en')} · ${who}`)
    : t(`Comunicazione inviata a ${who}`, `Communication sent to ${who}`);
}

/** Quante la riceveranno, da dire prima dell'invio: `count` è {chosen, recipients}
 *  del server, null finché non c'è. Prima si leggeva solo il nome dell'etichetta,
 *  e una campagna a chi non aveva dato il consenso risultava inviata (11-05 della
 *  revisione del 22/12/2026). */
export function recipientsText(count, t) {
  if (!count) return t('solo clienti con consenso marketing', 'marketing-consent clients only');
  const { chosen, recipients } = count;
  if (!chosen) return t('non la riceverebbe nessuno: qui non c’è nessuna cliente attiva', 'nobody would receive it: there are no active clients here');
  if (!recipients) return t('non la riceverebbe nessuno: nessuna ha dato il consenso marketing', 'nobody would receive it: none of them gave marketing consent');
  const who = recipients === 1 ? t('la riceverà 1 cliente', '1 client will receive it') : t(`la riceveranno ${recipients} clienti`, `${recipients} clients will receive it`);
  if (recipients === chosen) return who;
  return who + t(` su ${chosen}: alle altre manca il consenso marketing`, ` out of ${chosen}: the others have not given marketing consent`);
}

/** Human summary of a communication's audience, given the salon's client categories. */
export function audienceSummary(comm, clientCategories, t) {
  const audience = comm.audience || [];
  if (!audience.length) return t('Nessuna destinataria', 'No recipients');
  if (comm.audience_type === 'clients') return clients(audience.length, t);
  const names = audience
    .map((id) => clientCategories.find((c) => c.id === id))
    .filter(Boolean)
    .map((c) => c.name);
  return names.length ? names.join(' · ') : t('Etichette selezionate', 'Selected labels');
}
