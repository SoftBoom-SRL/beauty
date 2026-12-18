// LocationStockModal.jsx — «Sedi» del magazzino, solo per il titolare
// (GET/PUT /api/inventory/location-stock): accende o spegne le giacenze per
// sede. Spente di serie: il magazzino ha una giacenza sola, come sempre.
// Accendendo, la giacenza di oggi va tutta nella sede predefinita; spegnendo
// resta il totale e si perdono le giacenze e le scorte minime delle sedi, per
// questo lo spegnimento chiede conferma.
import React, { useState } from 'react';
import { Icon, toastApiError } from '@youty/shared';
import { DkConfirm, DkModal } from '../../ui/index.js';
import { productsApi } from '../../api/inventory.js';
import { byLocationOn } from './locations.js';

export default function LocationStockModal({ settings, salonLocations, onClose, onSaved, fireToast, t }) {
  const [busy, setBusy] = useState(false);
  const [confirmOff, setConfirmOff] = useState(false);
  const on = byLocationOn(settings);
  const main = (salonLocations || []).find((l) => l.id === settings?.default_location_id)
    || (salonLocations || []).find((l) => l.is_default) || (salonLocations || [])[0];
  const canEnable = (salonLocations || []).length > 1;

  const save = async (enabled) => {
    if (busy) return;
    setBusy(true);
    try {
      const res = await productsApi.saveLocationStock({ enabled });
      fireToast({ msg: enabled ? t('Giacenze per sede attive', 'Stock by location on') : t('Giacenze per sede spente', 'Stock by location off'), icon: 'check' });
      onSaved(res);
      onClose();
    } catch (err) {
      toastApiError(err, fireToast, t);
    } finally {
      setBusy(false);
    }
  };

  return (
    <React.Fragment>
      <DkModal open onClose={() => { if (!busy) onClose(); }} title={t('Giacenze per sede', 'Stock by location')} width={500}
        sub={on ? t('Attive: ogni sede ha la sua giacenza.', 'On: each location has its own stock.') : t('Spente: una giacenza sola per tutto il salone.', 'Off: one stock for the whole salon.')}
        foot={<React.Fragment>
          <button className="dk-btn dk-btn--ghost" onClick={onClose} disabled={busy}>{t('Chiudi', 'Close')}</button>
          {on ? (
            <button className="dk-btn dk-btn--ghost" disabled={busy} onClick={() => setConfirmOff(true)} style={{ color: 'var(--danger)' }}>
              <Icon name="x" size={15} color="var(--danger)" />{t('Spegni', 'Turn off')}
            </button>
          ) : (
            <button className="dk-btn dk-btn--clay" disabled={busy || !canEnable} onClick={() => save(true)}>
              <Icon name="check" size={16} color="#fff" />{busy ? t('Attivazione…', 'Turning on…') : t('Attiva', 'Turn on')}
            </button>
          )}
        </React.Fragment>}>
        <div className="t-sm" style={{ color: 'var(--ink-2)', lineHeight: 1.55 }}>
          {on ? (
            <React.Fragment>
              <p style={{ margin: '0 0 10px' }}>{t('Carichi, scarichi e consegne chiedono la sede; le vendite scaricano dalla sede della vendita, il negozio online dalla sede predefinita. Con «Trasferimento ad altra sede» la merce passa da una sede all’altra senza cambiare il totale.', 'Loads, issues and deliveries ask for the location; sales take stock from the sale’s location, the online shop from the main location. «Transfer to another location» moves goods between locations without changing the total.')}</p>
              <p style={{ margin: 0 }}>{t('L’avviso di sotto scorta arriva anche per sede, con la scorta minima della sede (nella scheda del prodotto) o, se non c’è, con quella del prodotto.', 'Low-stock alerts also come per location, with the location’s minimum (in the product sheet) or, if not set, the product’s.')}</p>
            </React.Fragment>
          ) : (
            <React.Fragment>
              <p style={{ margin: '0 0 10px' }}>{t('Ogni sede avrà la sua giacenza, e il totale del salone resta quello di oggi.', 'Each location will have its own stock, and the salon total stays as it is today.')}</p>
              <p style={{ margin: '0 0 10px', fontWeight: 600 }}>{main
                ? t(`All’attivazione tutta la merce di oggi va in ${main.name}: sposta poi con «Trasferimento ad altra sede» quella che sta nelle altre sedi. Finché non lo fai, una vendita in un’altra sede trova la sede vuota.`, `When turned on, all of today’s stock goes to ${main.name}: then move what sits in the other locations with «Transfer to another location». Until you do, a sale in another location finds it empty.`)
                : ''}</p>
              <p style={{ margin: 0, color: 'var(--muted)' }}>{t('Chi lavora in una sola sede vedrà e muoverà solo la merce della sua sede.', 'Staff limited to one location will see and move only that location’s stock.')}</p>
              {!canEnable && (
                <div style={{ display: 'flex', gap: 7, alignItems: 'center', color: 'var(--warn)', fontWeight: 600, marginTop: 12 }}>
                  <Icon name="alert" size={14} color="var(--warn)" />
                  {t('Serve più di una sede (Impostazioni → Sedi).', 'You need more than one location (Settings → Locations).')}
                </div>
              )}
            </React.Fragment>
          )}
        </div>
      </DkModal>
      <DkConfirm open={confirmOff} busy={busy} onClose={() => setConfirmOff(false)} onConfirm={() => save(false)}
        title={t('Spegnere le giacenze per sede?', 'Turn off stock by location?')}
        message={t('Resta la giacenza totale di ogni prodotto.', 'Each product keeps its total stock.')}
        detail={t('Si perdono la divisione della merce fra le sedi e le scorte minime delle sedi. Lo storico dei movimenti resta con la sua sede.', 'The split of goods between locations and the per-location minimums are lost. The movement history keeps its location.')}
        confirmLabel={t('Spegni', 'Turn off')} cancelLabel={t('Annulla', 'Cancel')} />
    </React.Fragment>
  );
}
