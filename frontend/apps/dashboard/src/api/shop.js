// api/shop.js — endpoint del negozio online (/api/shop): impostazioni, vetrina
// (prodotti del magazzino in vendita online) e ordini delle clienti.
// (Regole comuni ai moduli di api/: vedi l'intestazione di core.js.)
import { api } from '@youty/shared';

export const shopApi = {
  settings: () => api.get('/api/shop/settings'),
  // solo i campi mandati; accendere il negozio senza Stripe attivo → 400
  saveSettings: (body) => api.put('/api/shop/settings', body),
  // gli id dei prodotti in vetrina: il segno «in vetrina online» del Magazzino
  showcase: () => api.get('/api/shop/showcase'),
  listings: () => api.get('/api/shop/listings'),
  addListing: (body) => api.post('/api/shop/listings', body),
  updateListing: (id, body) => api.put(`/api/shop/listings/${id}`, body),
  removeListing: (id) => api.del(`/api/shop/listings/${id}`),
  uploadImage: (id, file) => api.postForm(`/api/shop/listings/${id}/image`, { image: file }),
  removeImage: (id) => api.del(`/api/shop/listings/${id}/image`),
  // { status?: stato o gruppo (open, pending, done, closed), q?, limit?, offset? } → { items, count, open_count }
  orders: (params) => api.get('/api/shop/orders', { params }),
  order: (id) => api.get(`/api/shop/orders/${id}`),
  // { status: ready | shipped | completed, tracking? }
  setStatus: (id, body) => api.post(`/api/shop/orders/${id}/status`, body),
  // non pagato: annulla; pagato: rimborso su Stripe (solo il titolare)
  cancel: (id) => api.post(`/api/shop/orders/${id}/cancel`),
};
