// Sidebar.jsx — logo, main/manage nav with inline sub-tabs, location switcher
// (e, per chi entra in più saloni, il passaggio da un salone all'altro).
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Icon, staffAuth, toastApiError } from '@youty/shared';
import { useDash } from '../ctx.jsx';
import { useClickAway } from '../hooks/useClickAway.js';
import { staffAccountApi } from '../api/team.js';
import { hasManySalons, switchSalonBody } from '../app/locationAccess.js';
import { needsShopState, shopNavVisible } from '../app/shopNav.js';
import { shopApi } from '../api/shop.js';

/** Il negozio è acceso? null finché non si sa, o quando non serve saperlo
 *  (vedi app/shopNav.js). Un errore vale «spento»: la voce non compare. */
function useShopEnabled(ask) {
  const [enabled, setEnabled] = useState(null);
  useEffect(() => {
    if (!ask) return undefined;
    let alive = true;
    shopApi.settings()
      .then((s) => { if (alive) setEnabled(!!s?.enabled); })
      .catch(() => { if (alive) setEnabled(false); });
    return () => { alive = false; };
  }, [ask]);
  return enabled;
}

export default function Sidebar({ collapsed, onToggleCollapse }) {
  const { t, tab, setTab, subTab, hasScope, session } = useDash();
  const who = { isOwner: !!session?.is_owner, canSell: hasScope('sales') };
  const shopEnabled = useShopEnabled(needsShopState(who));

  const SECTION_SUBTABS = {
    magazzino: [['prodotti', t('Prodotti', 'Products')], ['ordini', t('Ordini', 'Orders')], ['fornitori', t('Fornitori', 'Suppliers')], ['storico', t('Storico', 'History')]],
    servizi: [['servizi', t('Servizi', 'Services')], ['pacchetti', t('Pacchetti', 'Packages')]],
    pos: [['products', t('Prodotti', 'Products')], ['register', t('Cassa', 'Register')], ['history', t('Storico', 'History')], ['notes', t('Note vendite', 'Sales notes')]],
    fedelta: [['coupon', t('Coupon', 'Coupons')], ['fedelta', t('Fedeltà', 'Loyalty')], ['gift', t('Gift card', 'Gift cards')]],
    negozio: [['ordini', t('Ordini', 'Orders')], ['vetrina', t('Vetrina', 'Showcase')], ['impostazioni', t('Impostazioni', 'Settings')]],
  };
  const NAV_MAIN = [
    { id: 'agenda', icon: 'calendar', label: t('Agenda', 'Agenda') },
    { id: 'pos', icon: 'wallet', label: t('Punto Vendita', 'Point of Sale') },
    { id: 'clienti', icon: 'clients', label: t('Clienti', 'Clients') },
    { id: 'insight', icon: 'insights', label: t('Analisi dati', 'Insights') },
    { id: 'automazioni', icon: 'bolt', label: t('Automazioni', 'Automations') },
  ];
  const NAV_MANAGE = [
    { id: 'servizi', icon: 'scissors', label: t('Servizi', 'Services') },
    { id: 'magazzino', icon: 'box', label: t('Magazzino', 'Inventory') },
    { id: 'fedelta', icon: 'coupon', label: t('Promozioni', 'Promotions') },
    { id: 'comunicazioni', icon: 'message', label: t('Comunicazioni', 'Communications') },
    { id: 'staff', icon: 'user', label: t('Staff', 'Staff') },
    { id: 'impostazioni', icon: 'settings', label: t('Impostazioni', 'Settings') },
    // In fondo, così le voci di sempre restano dov'erano: al titolare sempre,
    // a chi ha la cassa solo a negozio acceso (app/shopNav.js).
    shopNavVisible({ ...who, shopEnabled }) && { id: 'negozio', icon: 'tag', label: t('Negozio online', 'Online shop') },
  ].filter(Boolean);

  return (
    <aside className="dk-side">
      <div className="dk-logo">
        <b>youty</b><span style={{ width: 7, height: 7, borderRadius: 99, background: 'var(--clay)' }} />
        <button className="dk-collapse-btn" onClick={onToggleCollapse}
          title={collapsed ? t('Espandi menu', 'Expand menu') : t('Comprimi menu', 'Collapse menu')}
          style={{ marginLeft: collapsed ? 0 : 'auto' }}>
          <Icon name={collapsed ? 'chevR' : 'chevL'} size={16} color="var(--muted)" />
        </button>
      </div>
      <nav className="dk-nav">
        {NAV_MAIN.map((n) => (
          <NavItem key={n.id} n={n} active={tab === n.id} onClick={() => setTab(n.id)}
            subtabs={SECTION_SUBTABS[n.id]} subTab={subTab} onSub={(s) => setTab(n.id, s)} />
        ))}
        <div className="dk-navsection">{t('Gestione', 'Manage')}</div>
        {NAV_MANAGE.map((n) => (
          <NavItem key={n.id} n={n} active={tab === n.id} onClick={() => setTab(n.id)}
            subtabs={SECTION_SUBTABS[n.id]} subTab={subTab} onSub={(s) => setTab(n.id, s)} />
        ))}
      </nav>
      <LocationSwitcher />
    </aside>
  );
}

/* Compressa (di partenza sotto i 1366 px, vedi Shell; sempre sotto i 920,
 * vedi controls.css) la voce è solo un'icona: il nome resta per i lettori di
 * schermo e nel suggerimento, che c'è sempre (a barra aperta ripete il nome). */
function NavItem({ n, active, onClick, subtabs, subTab, onSub }) {
  return (
    <React.Fragment>
      <button className={'dk-navitem' + (active ? ' dk-navitem--active' : '')} onClick={onClick}
        aria-label={n.label} aria-current={active ? 'page' : undefined} title={n.label}>
        <Icon name={n.icon} size={20} color="currentColor" stroke={active ? 2 : 1.7} />
        <span className="lbl" style={{ whiteSpace: 'nowrap' }}>{n.label}</span>
        {n.badge ? <span className="badge">{n.badge}</span> : null}
      </button>
      {active && subtabs && subtabs.length > 0 && (
        <div className="dk-subtabs" style={{ display: 'flex', flexDirection: 'column', gap: 1, margin: '1px 0 5px 0' }}>
          {subtabs.map(([k, l]) => {
            const on = (subTab || subtabs[0][0]) === k;
            return (
              <button key={k} onClick={() => onSub(k)} style={{ display: 'flex', alignItems: 'center', gap: 9, padding: '7px 12px 7px 40px', borderRadius: 9, border: 'none', cursor: 'pointer', textAlign: 'left', background: on ? 'var(--clay-tint)' : 'transparent', color: on ? 'var(--clay-ink)' : 'var(--muted)', fontSize: 13, fontWeight: on ? 700 : 500, fontFamily: 'var(--sans)' }}>
                <span style={{ width: 5, height: 5, borderRadius: 99, background: on ? 'var(--clay-ink)' : 'var(--faint)', flexShrink: 0 }} />{l}
              </button>
            );
          })}
        </div>
      )}
    </React.Fragment>
  );
}

/* Location (sede) switcher — driven by GET /api/core/salon locations.
 * La sede scelta vive nel contesto (ctx.locationId): agenda, disponibilità e
 * creazione appuntamenti la usano come `location_id`, quindi cambiare sede
 * cambia davvero i dati mostrati, non solo l'etichetta. */
function LocationSwitcher() {
  const { t, salon, session, locations, fireToast, locationId, setLocationId, location: active } = useDash();
  const [open, setOpen] = useState(false);
  const ref = useRef(null);

  const close = useCallback(() => setOpen(false), []);
  useClickAway(ref, open, close);

  /* Profilo Master: chi entra in più saloni ne cambia da qui, senza rifare
   * login. L'elenco si chiede alla prima apertura, e solo a chi ne ha più
   * d'uno (`salons_count` della sessione): per gli altri il menu resta com'era. */
  const manySalons = hasManySalons(session);
  const [salons, setSalons] = useState(null);
  const [switching, setSwitching] = useState(null);
  useEffect(() => {
    if (!open || !manySalons || salons !== null) return;
    staffAccountApi.salons().then(setSalons).catch((err) => { setSalons([]); toastApiError(err, fireToast, t); });
  }, [open, manySalons, salons, fireToast, t]);
  const switchSalon = async (s) => {
    if (s.current || switching) return;
    setSwitching(s.id);
    try {
      const next = await staffAccountApi.switchSalon(switchSalonBody(session, s.id));
      staffAuth.applySession(next);
      // Da capo, come dopo un login: sedi, operatrici, listino e feed live
      // sono tutti dell'altro salone.
      window.location.reload();
    } catch (err) {
      toastApiError(err, fireToast, t);
      setSwitching(null);
    }
  };

  if (!salon) return null;
  const monogram = (salon.name || '?').charAt(0).toUpperCase();

  const pick = (l) => {
    setOpen(false);
    // anche se è già quella a video: può essere la sede del pannello aperto,
    // che chiudendolo se ne andrebbe (useActiveLocation)
    setLocationId(l.id);
    if (l.id === locationId) return;
    fireToast({ msg: t('Sede attiva: ', 'Active location: ') + l.name, icon: 'mapPin' });
  };

  return (
    <div ref={ref} style={{ position: 'relative', marginTop: 8 }}>
      {open && (
        <div className="dk-card" style={{ position: 'absolute', bottom: 'calc(100% + 8px)', left: 0, right: 0, padding: 8, zIndex: 80, boxShadow: 'var(--sh-pop)', maxHeight: 380, overflowY: 'auto' }}>
          {manySalons && (
            <div data-salons style={{ borderBottom: '1px solid var(--hair)', marginBottom: 6, paddingBottom: 6 }}>
              <div className="t-meta" style={{ padding: '6px 8px 8px' }}>{t('I tuoi saloni', 'Your salons')}</div>
              {salons === null ? (
                <div className="skel" style={{ height: 40, borderRadius: 9, margin: '0 4px' }} />
              ) : salons.map((s) => (
                <div key={s.id} data-salon={s.id} className="dk-row" onClick={() => switchSalon(s)}
                  style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '8px 10px', borderRadius: 9, cursor: s.current ? 'default' : 'pointer', opacity: switching && switching !== s.id ? 0.5 : 1 }}>
                  <Icon name="home" size={16} color={s.current ? 'var(--clay-ink)' : 'var(--muted)'} />
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ fontWeight: s.current ? 700 : 600, fontSize: 13.5, color: 'var(--ink)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{s.name}</div>
                    <div className="t-sm" style={{ color: 'var(--muted)' }}>
                      {switching === s.id ? t('Cambio salone…', 'Switching salon…') : s.is_owner ? t('Titolare', 'Owner') : (s.role || t('Staff', 'Staff'))}
                    </div>
                  </div>
                  {s.current && <Icon name="check" size={16} color="var(--clay-ink)" stroke={2.4} />}
                </div>
              ))}
            </div>
          )}
          <div className="t-meta" style={{ padding: '6px 8px 8px' }}>{t('Sede di riferimento', 'Reference location')}</div>
          {locations.map((l) => {
            const on = l.id === active?.id;
            return (
              <div key={l.id} className="dk-row" style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '9px 10px', borderRadius: 9, cursor: 'pointer' }} onClick={() => pick(l)}>
                <div style={{ width: 34, height: 34, borderRadius: 10, background: on ? 'var(--clay)' : 'var(--surface-2)', color: on ? '#fff' : 'var(--muted)', display: 'grid', placeItems: 'center', fontWeight: 800, fontFamily: 'var(--serif)', fontSize: 16, flexShrink: 0 }}>{monogram}</div>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontWeight: 700, fontSize: 13.5, color: 'var(--ink)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{l.name}</div>
                  {l.address && <div className="t-sm" style={{ color: 'var(--muted)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{l.address}</div>}
                </div>
                {on && <Icon name="check" size={16} color="var(--clay-ink)" stroke={2.4} />}
              </div>
            );
          })}
        </div>
      )}
      <div className="dk-salon" onClick={() => setOpen((o) => !o)}>
        <div style={{ width: 38, height: 38, borderRadius: 11, background: 'var(--clay)', display: 'grid', placeItems: 'center', color: '#fff', fontWeight: 800, fontFamily: 'var(--serif)', fontSize: 19, flexShrink: 0 }}>{monogram}</div>
        <div className="meta" style={{ flex: 1, minWidth: 0 }}>
          <div style={{ fontWeight: 700, fontSize: 14, color: 'var(--ink)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{salon.name}</div>
          <div style={{ fontSize: 12, color: 'var(--muted)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{active ? active.name : '—'}</div>
        </div>
        <Icon name="chevD" size={16} color="var(--muted-2)" className="dk-salon-chev" style={{ transform: open ? 'rotate(180deg)' : 'none', transition: 'transform 160ms' }} />
      </div>
    </div>
  );
}
