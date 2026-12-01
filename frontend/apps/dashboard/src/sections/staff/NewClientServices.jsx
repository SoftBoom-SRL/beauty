// NewClientServices.jsx — nella linguetta «Anagrafica» della scheda (StaffPage):
// quali dei suoi servizi l'assistente Yourang assegna a lei quando prenota una
// cliente NUOVA (mai venuta in salone). Il salone voleva le manicure delle
// clienti nuove a una collega, per lasciare libera chi fa i trattamenti
// avanzati, e poterlo cambiare da sé quando cambia il carico di lavoro.
import { nameIn } from '@youty/shared';
import { svcLabel } from './lib.js';

export default function NewClientServices({ services, categories, form, setForm, canTeam, t, lang }) {
  const mine = services.filter((s) => s.active !== false && form.service_ids.includes(s.id));
  const selected = form.new_client_service_ids || [];
  const toggle = (ids, on) => canTeam && setForm((f) => {
    const cur = f.new_client_service_ids || [];
    return { ...f, new_client_service_ids: on ? [...new Set([...cur, ...ids])] : cur.filter((x) => !ids.includes(x)) };
  });
  const groups = [...(categories || [])].sort((a, b) => a.order - b.order)
    .map((c) => ({ cat: c, items: mine.filter((s) => s.category_id === c.id) }))
    .filter((g) => g.items.length);
  const orphan = mine.filter((s) => !(categories || []).some((c) => c.id === s.category_id));
  if (orphan.length) groups.push({ cat: { id: 'none', name_it: t('Altro', 'Other'), name_en: 'Other' }, items: orphan });

  return (
    <div data-new-client-services>
      <div className="t-meta" style={{ marginBottom: 6 }}>{t('Clienti nuove (assistente Yourang)', 'New clients (Yourang assistant)')}</div>
      <div className="t-sm" style={{ color: 'var(--muted)', marginBottom: 12, lineHeight: 1.45 }}>
        {t('Quando una cliente mai venuta in salone prenota al telefono o in chat uno di questi servizi, l’assistente lo dà solo a lei (o alle colleghe che hanno spuntato lo stesso servizio). Le clienti abituali restano come sempre. Un servizio non spuntato da nessuna va a chiunque lo sappia fare.',
          'When a client who has never been to the salon books one of these services by phone or chat, the assistant gives it only to her (or to colleagues who ticked the same service). Regular clients stay as always. A service nobody ticked goes to anyone who can do it.')}
      </div>
      {groups.length === 0 && (
        <div className="t-sm" style={{ color: 'var(--muted-2)' }}>{t('Prima abilita i suoi servizi qui sotto.', 'Enable her services below first.')}</div>
      )}
      {groups.map(({ cat, items }) => {
        const ids = items.map((s) => s.id);
        const all = ids.every((id) => selected.includes(id));
        return (
          <div key={cat.id} style={{ marginBottom: 10 }}>
            <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontWeight: 700, fontSize: 13, marginBottom: 4, cursor: canTeam ? 'pointer' : 'default' }}>
              <input type="checkbox" checked={all} disabled={!canTeam} onChange={() => toggle(ids, !all)} />
              {nameIn(cat, lang)}
            </label>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: '4px 16px', paddingLeft: 24 }}>
              {items.map((s) => (
                <label key={s.id} style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 13.5, cursor: canTeam ? 'pointer' : 'default' }}>
                  <input type="checkbox" checked={selected.includes(s.id)} disabled={!canTeam} onChange={(e) => toggle([s.id], e.target.checked)} />
                  {svcLabel(s, lang)}
                </label>
              ))}
            </div>
          </div>
        );
      })}
    </div>
  );
}
