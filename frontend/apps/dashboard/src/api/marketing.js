// api/marketing.js — endpoint del marketing (/api/marketing): coupon, gift
// card, programmi fedeltà con le iscritte, comunicazioni.
// (Regole comuni ai moduli di api/: vedi l'intestazione di core.js.)
import { api } from '@youty/shared';
import { sendOnce } from './sendOnce.js';

export const couponsApi = {
  list: (params) => api.get('/api/marketing/coupons', { params }),
  create: (body) => api.post('/api/marketing/coupons', body),
  update: (id, body) => api.put(`/api/marketing/coupons/${id}`, body),
  remove: (id) => api.del(`/api/marketing/coupons/${id}`),
  redeem: (id) => api.post(`/api/marketing/coupons/${id}/redeem`, {}),
};

export const giftCardsApi = {
  list: (params) => api.get('/api/marketing/gift-cards', { params }),
  create: (body) => sendOnce('gift-card', (request_key) => api.post('/api/marketing/gift-cards', { ...body, request_key })),
  markPaid: (id, body) => api.post(`/api/marketing/gift-cards/${id}/mark-paid`, body),
  topUp: (id, body) => sendOnce('top-up:' + id, (request_key) => api.post(`/api/marketing/gift-cards/${id}/top-up`, { ...body, request_key })),
  // carta creata per errore: resta nello storico, saldo a zero, non più spendibile
  cancel: (id, body) => api.post(`/api/marketing/gift-cards/${id}/cancel`, body),
  // saldo cambiato a mano, senza incasso: { amount (+/−) | new_balance, note }
  adjust: (id, body) => api.post(`/api/marketing/gift-cards/${id}/adjust`, body),
  movements: (id) => api.get(`/api/marketing/gift-cards/${id}/movements`),
};

// Exclusive Card: iscrizione annuale a pagamento (quote e sconto in Impostazioni)
export const exclusiveApi = {
  // { status: 'active' | 'expiring' | 'expired', days, client_id }
  list: (params) => api.get('/api/marketing/exclusive-cards', { params }),
  // { renewal, amount, expires_on, membership | null }
  ofClient: (clientId) => api.get(`/api/marketing/exclusive-cards/client/${clientId}`),
  // { method, receipt_issued, amount, expires_on }: iscrive o rinnova e incassa la quota
  // (409 se intanto quota o nuova scadenza non sono più quelle mostrate)
  subscribe: (clientId, body) => sendOnce('exclusive:' + clientId, (request_key) => api.post(`/api/marketing/exclusive-cards/client/${clientId}/subscribe`, { ...body, request_key })),
};

export const loyaltyApi = {
  list: (params) => api.get('/api/marketing/loyalty-programs', { params }),
  create: (body) => api.post('/api/marketing/loyalty-programs', body),
  update: (id, body) => api.put(`/api/marketing/loyalty-programs/${id}`, body),
  remove: (id) => api.del(`/api/marketing/loyalty-programs/${id}`),
  accounts: (programId, params) => api.get(`/api/marketing/loyalty-programs/${programId}/accounts`, { params }),
  /* iscrizione a mano a un programma senza iscrizione automatica (C16) */
  enroll: (programId, body) => api.post(`/api/marketing/loyalty-programs/${programId}/accounts`, body),
};

export const communicationsApi = {
  list: (params) => api.get('/api/marketing/communications', { params }),
  create: (body) => api.post('/api/marketing/communications', body),
  update: (id, body) => api.put(`/api/marketing/communications/${id}`, body),
  remove: (id) => api.del(`/api/marketing/communications/${id}`),
  /** {chosen, recipients}: quante clienti sono scelte, e quante la riceverebbero. */
  recipients: (audience) => api.post('/api/marketing/communications/recipients', audience),
  /** {scheduled_at, edits?}: con `edits` le modifiche si salvano insieme all'invio. */
  send: (id, body) => api.post(`/api/marketing/communications/${id}/send`, body),
};
