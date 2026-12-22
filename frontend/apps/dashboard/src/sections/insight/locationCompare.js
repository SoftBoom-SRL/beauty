// insight/locationCompare.js — il «Confronto sedi» di Analisi dati, la parte
// che si prova senza DOM (test/sedi-accessi.test.js).
//
// GET /api/insights/by-location dà una riga per sede con i KPI principali; ogni
// riga è quello che si vede in Analisi scegliendo quella sede (i suoi dati più
// quelli senza sede), e `unassigned` dice quanto pesano questi ultimi.

const num = (v) => Number(v || 0);

/** Le righe del confronto, con la quota del venduto rispetto alla sede che
 *  vende di più (0–100, per la barretta) e la sede migliore segnata. */
export function compareRows(data) {
  const rows = (data?.locations || []).map((r) => ({
    id: r.location_id,
    name: r.name,
    closed: !!r.closed,
    revenue: num(r.revenue),
    cashIn: num(r.cash_in),
    sales: num(r.sales_count),
    avgTicket: num(r.avg_ticket),
    visits: num(r.appointments_count),
    occupancy: num(r.occupancy_pct),
    noShowPct: Math.round(num(r.noshow_rate) * 1000) / 10,
    newClients: num(r.new_clients),
  }));
  const top = Math.max(0, ...rows.map((r) => r.revenue));
  return rows.map((r) => ({
    ...r,
    share: top > 0 ? Math.round((r.revenue / top) * 100) : 0,
    best: top > 0 && r.revenue === top,
  }));
}

/** La nota sotto la tabella quando ci sono vendite o visite senza sede, che
 *  compaiono in ogni riga; null se non ce ne sono. */
export function unassignedNote(unassigned, eur, t) {
  const revenue = num(unassigned?.revenue);
  const visits = num(unassigned?.appointments_count);
  if (!revenue && !visits) return null;
  const parts = [];
  if (revenue) parts.push(t(`${eur(revenue)} di vendite`, `${eur(revenue)} of sales`));
  if (visits) parts.push(visits === 1 ? t('1 visita', '1 visit') : t(`${visits} visite`, `${visits} visits`));
  return t(
    `Senza sede (contate in ogni riga): ${parts.join(' e ')}.`,
    `Without a location (counted in every row): ${parts.join(' and ')}.`,
  );
}

/** Che cosa disegna il riquadro del confronto, aperto: 'loading' (scheletro),
 *  'error' (messaggio e «Riprova»), 'data' (la tabella) o 'none' (niente da
 *  mostrare). Prima un errore del server lasciava il riquadro vuoto: il
 *  pulsante diceva «Chiudi confronto» e non compariva niente (rilievo 39). */
export function compareView({ loading, data, error }) {
  if (loading && !data) return 'loading';
  if (error) return 'error';
  if (data) return 'data';
  return 'none';
}
