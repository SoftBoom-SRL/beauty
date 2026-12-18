// api/insights.js — endpoint dell'analisi dati (/api/insights): KPI, serie dei
// ricavi, ricavi per categoria, occupazione per giorno, domande all'assistente.
// (Regole comuni ai moduli di api/: vedi l'intestazione di core.js.)
import { api } from '@youty/shared';

export const insightsApi = {
  kpis: (params) => api.get('/api/insights/kpis', { params }),
  revenueSeries: (params) => api.get('/api/insights/revenue-series', { params }),
  revenueByCategory: (params) => api.get('/api/insights/revenue-by-category', { params }),
  occupancyByWeekday: (params) => api.get('/api/insights/occupancy-by-weekday', { params }),
  // i KPI principali sede per sede (Confronto sedi)
  byLocation: (params) => api.get('/api/insights/by-location', { params }),
  // servizi svolti nel periodo per operatrice e per servizio
  services: (params) => api.get('/api/insights/services', { params }),
  // incassi del periodo per metodo di pagamento (la regola della Cassa del giorno)
  paymentMethods: (params) => api.get('/api/insights/payment-methods', { params }),
  ask: (body) => api.post('/api/insights/ask', body),
};
