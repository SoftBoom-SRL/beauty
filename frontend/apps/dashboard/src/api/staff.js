// api/staff.js — endpoint delle operatrici (/api/staff): elenco e scheda,
// turni, colore in agenda, prestazioni, clienti servite, assenze. Turni e
// assenze che lasciano fuori visite già prenotate rispondono 409 dicendo quali:
// si riprova con `force: true` dopo aver chiesto (ui/ConflictBox.jsx).
// (Regole comuni ai moduli di api/: vedi l'intestazione di core.js.)
import { api } from '@youty/shared';

export const staffApi = {
  list: (params) => api.get('/api/staff/', { params }),
  create: (body) => api.post('/api/staff/', body),
  get: (id) => api.get(`/api/staff/${id}`),
  update: (id, body) => api.put(`/api/staff/${id}`, body),
  setColor: (id, color) => api.patch(`/api/staff/${id}/color`, { color }),
  updateShifts: (id, body) => api.put(`/api/staff/${id}/shifts`, body),
  // { deleted }: falso se aveva appuntamenti o vendite (resta archiviata, non attiva)
  remove: (id) => api.del(`/api/staff/${id}`),
  performance: (id, params) => api.get(`/api/staff/${id}/performance`, { params }),
  clients: (id, params) => api.get(`/api/staff/${id}/clients`, { params }),
  /** I turni del team giorno per giorno: { start, days, location_id? }. */
  roster: (params) => api.get('/api/staff/roster', { params }),
};

export const absencesApi = {
  list: (operatorId) => api.get(`/api/staff/${operatorId}/absences`),
  create: (operatorId, body) => api.post(`/api/staff/${operatorId}/absences`, body),
  update: (operatorId, id, body) => api.put(`/api/staff/${operatorId}/absences/${id}`, body),
  remove: (operatorId, id) => api.del(`/api/staff/${operatorId}/absences/${id}`),
};

/* L'orario di un giorno, dall'agenda (permesso team): cosa vale quel giorno,
 * cambiarlo solo per quel giorno (`windows: []` = riposo), ripristinare il
 * turno, segnarla assente tutto il giorno. PUT e POST rispondono 409 se
 * restano visite fuori orario: si riprova con `force: true`.
 * `params` facoltativo: { location_id } = la sede dell'agenda, per vedere
 * turni e orari di quella sede. */
export const staffDaysApi = {
  get: (operatorId, date, params) => api.get(`/api/staff/${operatorId}/days/${date}`, { params }),
  set: (operatorId, date, body, params) => api.put(`/api/staff/${operatorId}/days/${date}`, body, { params }),
  clear: (operatorId, date, params) => api.del(`/api/staff/${operatorId}/days/${date}`, { params }),
  absence: (operatorId, date, body, params) => api.post(`/api/staff/${operatorId}/days/${date}/absence`, body, { params }),
};

/* Area HR della scheda (permesso team, come il costo orario): riepilogo
 * dell'anno, monte ferie e permessi, contratti col loro documento. */
export const hrApi = {
  summary: (operatorId, params) => api.get(`/api/staff/${operatorId}/hr-summary`, { params }),
  setAllowance: (operatorId, year, body) => api.put(`/api/staff/${operatorId}/leave-allowance/${year}`, body),
  /** Conta l'assenza col turno di adesso, non con quello di allora. */
  recount: (operatorId, absenceId) => api.post(`/api/staff/${operatorId}/absences/${absenceId}/recount`),
  contracts: (operatorId) => api.get(`/api/staff/${operatorId}/contracts`),
  createContract: (operatorId, body) => api.post(`/api/staff/${operatorId}/contracts`, body),
  updateContract: (operatorId, id, body) => api.put(`/api/staff/${operatorId}/contracts/${id}`, body),
  removeContract: (operatorId, id) => api.del(`/api/staff/${operatorId}/contracts/${id}`),
  uploadDocument: (operatorId, id, file) => api.postForm(`/api/staff/${operatorId}/contracts/${id}/document`, { file }),
  removeDocument: (operatorId, id) => api.del(`/api/staff/${operatorId}/contracts/${id}/document`),
};
