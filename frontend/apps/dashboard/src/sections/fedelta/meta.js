// meta.js — local metadata for the marketing enums this section renders
// (coupon.origin/status, gift-card.status/payment_status, loyalty enums). These are
// section-specific, not shared across the app, so they live here rather than in @youty/shared.

export const COUPON_ORIGIN_META = {
  manual: { it: 'Manuale', en: 'Manual', color: 'var(--ink-2)', bg: 'var(--paper-2)', icon: 'coupon' },
  auto: { it: 'Automatico', en: 'Automatic', color: 'var(--ok)', bg: 'var(--ok-tint)', icon: 'bolt' },
  loyalty: { it: 'Fedeltà', en: 'Loyalty', color: 'var(--clay-ink)', bg: 'var(--clay-tint)', icon: 'star' },
};

export const COUPON_STATUS_META = {
  active: { it: 'Attivo', en: 'Active', color: 'var(--ok)', bg: 'var(--ok-tint)' },
  redeemed: { it: 'Utilizzato', en: 'Redeemed', color: 'var(--muted)', bg: 'var(--paper-2)' },
  expired: { it: 'Scaduto', en: 'Expired', color: 'var(--danger)', bg: 'var(--danger-tint)' },
};

export const GC_PAYMENT_META = {
  paid: { it: 'Pagata', en: 'Paid', color: 'var(--ok)', bg: 'var(--ok-tint)' },
  unpaid: { it: 'Da pagare', en: 'Payment due', color: 'var(--warn)', bg: 'var(--warn-tint)' },
};

export const GC_STATUS_META = {
  active: { it: 'Attiva', en: 'Active', color: 'var(--ok)', bg: 'var(--ok-tint)' },
  redeemed: { it: 'Esaurita', en: 'Redeemed', color: 'var(--muted)', bg: 'var(--paper-2)' },
  expired: { it: 'Scaduta', en: 'Expired', color: 'var(--danger)', bg: 'var(--danger-tint)' },
  // creata per errore e annullata: senza questa voce si leggeva «Attiva»
  cancelled: { it: 'Annullata', en: 'Cancelled', color: 'var(--muted)', bg: 'var(--paper-2)' },
};

export const LOYALTY_TYPES = [
  { k: 'points', it: 'A punti', en: 'Points', icon: 'star', hint: { it: 'Punti per € speso, visita o servizio', en: 'Points per € spent, visit or service' } },
  { k: 'stamps', it: 'A timbri', en: 'Stamps', icon: 'check', hint: { it: 'Un timbro per visita/servizio', en: 'A stamp per visit/service' } },
  { k: 'tiers', it: 'A livelli', en: 'Tiers', icon: 'sparkle', hint: { it: 'Livelli con vantaggi crescenti', en: 'Tiers with rising perks' } },
  { k: 'membership', it: 'Membership', en: 'Membership', icon: 'heart', hint: { it: 'Iscrizione con vantaggi riservati', en: 'Membership with member perks' } },
];

export const EARN_METRICS = [
  { k: 'per_euro', it: '€ speso', en: '€ spent' },
  { k: 'per_visit', it: 'Visita', en: 'Visit' },
  { k: 'per_service', it: 'Servizio', en: 'Service' },
];

/* Tessera «A timbri»: un timbro per visita o per servizio, mai per euro.
 * Il modello vuoto della dashboard nasce `per_euro` (giusto per i punti) e per
 * i timbri il selettore era nascosto: la metrica restava nel payload e il
 * server dava un timbro per ogni euro — una piega da 45 € emetteva quattro
 * premi «10 timbri = piega omaggio» a ogni scontrino (07-01, 14-01). Ora il
 * server rifiuta timbri + per_euro (contratto C18); qui i timbri partono da
 * «per visita» e mostrano il selettore visita/servizio. */
export const STAMP_METRICS = ['per_visit', 'per_service'];

/** Metriche offerte per un tipo di programma. */
export const earnMetricsFor = (type) => (type === 'stamps'
  ? EARN_METRICS.filter((m) => STAMP_METRICS.includes(m.k))
  : EARN_METRICS);

/** Metrica e rapporto da mostrare e da spedire: per i timbri una metrica non
 *  ammessa (il `per_euro` del modello vuoto o di un programma vecchio) diventa
 *  «per visita», e il rapporto è 1 — «un timbro per visita/servizio», come
 *  dice la scheda (un rapporto rimasto dai punti, 0,5 per esempio, non dava
 *  nessun timbro). Il tipo si può cambiare avanti e indietro: la bozza tiene
 *  la metrica scelta, la correzione vale solo per quello che parte. */
export function earnFields(type, metric, ratio) {
  if (type === 'stamps') {
    return { earn_metric: STAMP_METRICS.includes(metric) ? metric : 'per_visit', earn_ratio: '1.00' };
  }
  return { earn_metric: metric || 'per_euro', earn_ratio: Number(ratio || 1).toFixed(2) };
}

/* Codici di coupon e gift card: chi non ha i permessi marketing o vendite li
 * riceve mascherati («••••1234», contratto C21). Non vanno offerti come
 * codici da usare (QR, pagamento). */
/* Utilizzi di un coupon (`max_uses`: 1, N o null = senza limite; `uses` quelli
 * fatti). Ogni buono era monouso: un codice promozionale per tutte le clienti
 * andava creato una volta per cliente (Beauty Boutique, 11/2026). */
/** La scelta della maschera: 'one' | 'many' | 'unlimited'. */
export const usesMode = (maxUses) => (maxUses == null ? 'unlimited' : Number(maxUses) > 1 ? 'many' : 'one');
/** `max_uses` da mandare per la scelta fatta: N almeno 2 nella scelta «più volte». */
export const maxUsesFor = (mode, n) => (mode === 'unlimited' ? null : mode === 'many' ? Math.max(2, Math.trunc(Number(n)) || 2) : 1);
/** «Usato 2/5», «Usato 3 volte · senza limite»; null per un monouso (lo dice già lo stato). */
export function couponUsesLabel(c, t) {
  const uses = Number(c?.uses) || 0;
  if (c?.max_uses == null) return t(`Usato ${uses} ${uses === 1 ? 'volta' : 'volte'} · senza limite`, `Used ${uses}× · unlimited`);
  if (Number(c.max_uses) > 1) return t(`Usato ${uses}/${c.max_uses}`, `Used ${uses}/${c.max_uses}`);
  return null;
}

export const isMaskedCode = (code) => typeof code === 'string' && code.includes('•');

/** Stato di un coupon o di una gift card come va mostrato: «attivo» ma oltre
 *  la scadenza è «scaduto». EXPIRED a database lo scrive solo un tentativo di
 *  riscatto, così le viste staff mostravano attive carte scadute da mesi
 *  (07-07). Il server ora lo calcola già (C21): qui resta la stessa regola,
 *  per le risposte che non la portano. */
export function effectiveStatus(item, now = Date.now()) {
  if (item?.status === 'active' && item.expires_at && Date.parse(item.expires_at) < now) return 'expired';
  return item?.status;
}

export const REWARD_TYPES = [
  { k: 'coupon_amount', it: 'Buono €', en: '€ coupon', suffix: '€' },
  { k: 'discount_pct', it: 'Sconto %', en: '% discount', suffix: '%' },
  { k: 'free_service', it: 'Servizio omaggio', en: 'Free service', suffix: '' },
  // «Prodotto omaggio» non c'è: non esiste un buono legato a un articolo di
  // magazzino, e il banco non saprebbe riscattarlo. Offrirlo qui faceva
  // promettere alla cliente un premio che nessuna cassa poteva onorare.
  { k: 'gift_card', it: 'Gift card', en: 'Gift card', suffix: '€' },
];

export const ENROLLMENTS = [
  { k: 'auto', it: 'Automatica', en: 'Automatic' },
  { k: 'request', it: 'Su richiesta', en: 'Opt-in' },
  { k: 'paid', it: 'A pagamento', en: 'Paid' },
];

export const BONUS_KEYS = [
  { k: 'birthday', it: 'Compleanno', en: 'Birthday' },
  { k: 'referral', it: 'Porta un’amica', en: 'Referral' },
  { k: 'prebook', it: 'Pre-prenotazione', en: 'Pre-booking' },
  { k: 'review', it: 'Recensione / social', en: 'Review / social' },
  { k: 'doubleday', it: 'Giorni doppi punti', en: 'Double-point days' },
];

/** Il saldo di una cliente rispetto al premio: { pct, reached, left }. Può stare
 *  sotto zero, quando il conto che le aveva dato un premio è stato annullato: il
 *  premio resta suo e i punti si rifanno con le spese dopo. */
export function loyaltyProgress(points, threshold) {
  const val = Number(points) || 0;
  const goal = Math.max(1, Number(threshold) || 0);
  return {
    pct: Math.max(0, Math.min(100, Math.round((val * 100) / goal))),
    reached: val >= goal,
    left: Math.max(0, goal - val),
  };
}

export const LOYALTY_COLORS = ['#6366F1', '#B26A4F', '#6FB89A', '#5FAEC9', '#9B86E0', '#E0A85A', '#E08B9A'];

/** Compose a human label for a loyalty reward from the REAL API fields
 * (reward_type/reward_value/reward_service_id) — the prototype's free-text `reward{it,en}`
 * has no API equivalent, so the label is always derived, not editable free text. */
export function composeReward(rewardType, rewardValue, serviceName, lang) {
  const v = Number(rewardValue) || 0;
  switch (rewardType) {
    case 'discount_pct': return lang === 'en' ? `${v}% discount` : `Sconto ${v}%`;
    case 'free_service': return serviceName || (lang === 'en' ? 'Free service' : 'Servizio omaggio');
    // Non si può più scegliere (né qui né dall'API: il banco non saprebbe
    // riscattarlo), ma un programma salvato prima resta da etichettare.
    case 'free_product': return lang === 'en' ? 'Free product' : 'Prodotto omaggio';
    case 'gift_card': return lang === 'en' ? `€${v} gift card` : `Gift card da €${v}`;
    case 'coupon_amount':
    default: return lang === 'en' ? `€${v} coupon` : `Buono da €${v}`;
  }
}
