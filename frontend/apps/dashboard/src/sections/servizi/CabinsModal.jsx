// CabinsModal.jsx — elenco delle cabine del salone (/api/catalog/cabins):
// nome e postazioni (quante visite insieme), attiva/in pausa, elimina; con più
// sedi, la sede in cui sta la cabina («Tutte le sedi» = com'era prima: ogni
// visita del salone la occupa).
import { useState } from 'react';
import { Icon, Toggle } from '@youty/shared';
import { DkModal } from '../../ui/index.js';
import { cabinsApi } from '../../api/catalog.js';

const box = { border: '1px solid var(--hair)', borderRadius: 10, background: 'var(--surface)', fontFamily: 'var(--sans)' };

export default function CabinsModal({ cabins, locations = [], canEdit, onChanged, onError, onClose, t }) {
  const multiSite = locations.length > 1;
  const [name, setName] = useState('');
  const [busy, setBusy] = useState(false);

  // ogni scrittura riletta dal server: l'elenco resta quello vero
  const run = async (fn) => {
    setBusy(true);
    try { await fn(); await onChanged(); } catch (err) { onError?.(err); } finally { setBusy(false); }
  };
  const add = () => {
    const n = name.trim();
    if (!n) return;
    run(async () => { await cabinsApi.create({ name: n, quantity: 1, active: true, order: cabins.length }); setName(''); });
  };
  const save = (c, patch) => run(() => cabinsApi.update(c.id, { name: c.name, quantity: c.quantity, active: c.active, order: c.order, ...patch }));

  return (
    <DkModal
      open onClose={onClose} width={520}
      title={t('Cabine', 'Cabins')}
      sub={t('Quante visite possono usare insieme la stessa cabina', 'How many visits can use the same cabin at once')}
      foot={<button className="dk-btn dk-btn--ghost" onClick={onClose}>{t('Chiudi', 'Close')}</button>}
    >
      {!canEdit && (
        <div className="t-sm" style={{ color: 'var(--muted-2)', marginBottom: 10 }}>{t('Richiede il permesso prezzi', 'Requires the pricing permission')}</div>
      )}
      {cabins.length === 0 && (
        <div className="t-sm" style={{ color: 'var(--muted)', marginBottom: 12 }}>
          {t('Nessuna cabina. Aggiungine una (es. «Cabina piedi») e collegala ai servizi che la usano.', 'No cabins yet. Add one (e.g. “Foot cabin”) and link it to the services that use it.')}
        </div>
      )}
      {cabins.map((c) => (
        <div key={c.id} style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '10px 0', borderTop: '1px solid var(--hair)', opacity: c.active ? 1 : 0.6 }}>
          <input defaultValue={c.name} disabled={!canEdit || busy} aria-label={t('Nome cabina', 'Cabin name')}
            onBlur={(e) => { const v = e.target.value.trim(); if (v && v !== c.name) save(c, { name: v }); else e.target.value = c.name; }}
            style={{ ...box, flex: 1, minWidth: 0, padding: '9px 12px', fontSize: 14.5, outline: 'none' }} />
          <div title={t('Postazioni', 'Stations')} style={{ ...box, display: 'inline-flex', alignItems: 'center', gap: 6, padding: '0 10px', height: 40, width: 96 }}>
            <input type="number" min={1} max={50} defaultValue={c.quantity} disabled={!canEdit || busy} aria-label={t('Postazioni', 'Stations')}
              onBlur={(e) => { const n = Math.min(50, Math.max(1, parseInt(e.target.value, 10) || 1)); e.target.value = n; if (n !== c.quantity) save(c, { quantity: n }); }}
              style={{ border: 'none', outline: 'none', background: 'transparent', fontSize: 15, fontWeight: 600, width: '100%' }} />
            <span className="t-sm" style={{ color: 'var(--muted-2)' }}>{t('posti', 'seats')}</span>
          </div>
          {multiSite && (
            <select data-cabin-location value={c.location_id ?? ''} disabled={!canEdit || busy} aria-label={t('Sede della cabina', 'Cabin location')}
              onChange={(e) => save(c, { location_id: e.target.value ? Number(e.target.value) : null })}
              style={{ ...box, padding: '8px 8px', fontSize: 13, maxWidth: 140 }}>
              <option value="">{t('Tutte le sedi', 'All locations')}</option>
              {locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
            </select>
          )}
          <Toggle on={c.active} label={t('Attiva', 'Active')} onChange={(v) => { if (canEdit && !busy) save(c, { active: v }); }} />
          {canEdit && (
            <button type="button" disabled={busy} aria-label={t('Elimina cabina', 'Delete cabin')}
              title={t('Elimina: i servizi collegati restano senza cabina', 'Delete: linked services are left without a cabin')}
              onClick={() => { if (window.confirm(t(`Eliminare «${c.name}»? I servizi collegati restano senza cabina.`, `Delete “${c.name}”? Linked services are left without a cabin.`))) run(() => cabinsApi.remove(c.id)); }}
              style={{ border: 'none', background: 'transparent', cursor: 'pointer', padding: 4 }}>
              <Icon name="x" size={16} color="var(--muted)" />
            </button>
          )}
        </div>
      ))}
      {canEdit && (
        <div style={{ display: 'flex', gap: 10, paddingTop: 12, borderTop: '1px solid var(--hair)' }}>
          <input value={name} onChange={(e) => setName(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') add(); }}
            placeholder={t('Nuova cabina, es. Cabina piedi', 'New cabin, e.g. Foot cabin')} maxLength={120}
            style={{ ...box, flex: 1, minWidth: 0, padding: '10px 12px', fontSize: 14.5, outline: 'none' }} />
          <button className="dk-btn dk-btn--clay" disabled={busy || !name.trim()} style={{ opacity: name.trim() ? 1 : 0.5 }} onClick={add}>
            <Icon name="plus" size={16} color="#fff" />{t('Aggiungi', 'Add')}
          </button>
        </div>
      )}
    </DkModal>
  );
}
