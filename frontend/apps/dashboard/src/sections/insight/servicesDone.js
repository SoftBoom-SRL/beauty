// insight/servicesDone.js — il riquadro «Servizi svolti» di Analisi dati, la
// parte che si prova senza DOM (test/insight.test.js).
//
// GET /api/insights/services dà i servizi svolti nel periodo (righe di visite
// chiuse, anche senza incasso: sedute di pacchetto, omaggi; senza gli
// aggiuntivi) per operatrice e per servizio, con il venduto delle righe
// servizio delle vendite del periodo.

const num = (v) => Number(v || 0);

/** Le righe della tabella, per operatrice (`mode` 'operator') o per servizio
 *  ('service'), dal più svolto come le manda il server, con la quota sul più
 *  svolto per la barretta (0–100). */
export function servicesRows(data, mode, lang) {
  const raw = mode === 'service' ? data?.by_service || [] : data?.by_operator || [];
  const rows = raw.map((r) => (mode === 'service'
    ? {
      id: r.service_id,
      name: (lang === 'en' && r.name_en) || r.name_it,
      sub: r.category || '',
      count: num(r.count),
      revenue: num(r.revenue),
    }
    : { id: r.operator_id, name: r.name, sub: '', count: num(r.count), revenue: num(r.revenue) }));
  const top = Math.max(0, ...rows.map((r) => r.count));
  return rows.map((r) => ({ ...r, share: top > 0 ? Math.round((r.count / top) * 100) : 0 }));
}

/** «1 servizio» / «N servizi». */
export function servicesCountLabel(n, t) {
  return n === 1 ? t('1 servizio', '1 service') : t(`${n} servizi`, `${n} services`);
}
