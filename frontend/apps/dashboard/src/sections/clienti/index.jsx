// clienti/index.jsx — CLIENTI section: category summary cards + searchable,
// filterable, paginated client list (left) and full client profile (right).
// Ported from desktop-clienti.jsx (DkClienti) onto the real API.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Avatar, EmptyState, Icon, fmtEur, toastApiError, todayStr } from '@youty/shared';
import { GroupedFilterMenu, appendPage, counted } from '../../ui/index.js';
import { useDash, useLive } from '../../ctx.jsx';
import ClientProfile from './ClientProfile.jsx';
import { CatChip, RelBadge } from './components.jsx';
import { initialsOf, relRange, daysToBirthday, reactivationRequests, phoneLine, amountDue, markParams } from './helpers.js';
import { genderGlyph, genderLabel } from '../../ui/GenderPicker.jsx';
import { clientsApi } from '../../api/clients.js';
import { clientsToCsv, fetchAllClients } from './exportCsv.js';
import { useDebounced } from '../../hooks/useDebounced.js';
import { useOnModalClosed } from '../../hooks/useOnModalClosed.js';
import { useLatestRequest } from '../../hooks/useLatestRequest.js';

const PAGE = 50;

export default function ClientiSection() {
  const { t, lang, search, setSearch, selClient, setSelClient, clientCategories, openModal, modal, fireToast, live, settings } = useDash();

  const [seg, setSeg] = useState('all');          // 'all' | '__active' | '__birthday' | '__new' | '__blacklist' | '__archived' | category id (number)
  const [relFilt, setRelFilt] = useState('all');  // 'all' | 'good' | 'watch' | 'risk'
  const [items, setItems] = useState(null);       // null = loading skeleton
  const [count, setCount] = useState(0);
  const [loadingMore, setLoadingMore] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [catCounts, setCatCounts] = useState(null); // { __active: n, [catId]: n }
  const [refreshKey, setRefreshKey] = useState(0);
  const bump = useCallback(() => setRefreshKey((k) => k + 1), []);
  const itemsRef = useRef(items);
  itemsRef.current = items;
  // anagrafica creata/modificata altrove → lista reale; solo gli eventi che
  // cambiano le righe (una nota o un consenso non le toccano). «Da saldare»
  // cambia in cassa: per le vendite si rilegge solo se sono di una cliente
  // che si sta guardando, non a ogni scontrino del salone.
  useLive(/^client\.(created|updated|deleted|erased|imported)$|^client_category\.|^sale\./, (events) => {
    const shown = new Set((itemsRef.current || []).map((c) => c.id));
    if (events.some((e) => !String(e.type).startsWith('sale.') || shown.has(e.payload?.client_id))) bump();
  });

  /* debounce the shared topbar search before hitting the API */
  const q = useDebounced(search, 250);

  const listParams = useMemo(() => ({
    q: q.trim() || undefined,
    category_id: typeof seg === 'number' ? seg : undefined,
    // the API default includes soft-deleted clients. «Archiviate» le mostra
    // da sole: prima una scheda archiviata non si ritrovava più, né per
    // riattivarla né per sapere perché il suo numero risultava già usato (06-02)
    is_active: seg !== '__archived',
    // «Compleanni oggi»: il giorno lo decide il server, nel fuso del salone
    birthday_today: seg === '__birthday' || undefined,
    // «Nuove» (mai venute in salone) e «Lista nera»: parametri solo se scelti
    ...markParams(seg),
    ...relRange(relFilt),
  }), [q, seg, relFilt]);

  /* Clienti archiviate che hanno provato a rientrare (app o modulo contatti: il
   * server lo segnala una volta al giorno) o a cui è finita la prenotazione di
   * una persona con un altro nome. Si offre di aprirne la scheda,
   * dove c'è «Riattiva». Sparisce quando la scheda viene riattivata (evento
   * `client.updated` con `is_active`) o se la si nasconde. */
  const [dismissed, setDismissed] = useState(() => new Set());
  const requests = useMemo(() => reactivationRequests(live?.events, dismissed), [live?.events, dismissed]);

  /* ---- client list (server-side filters, {items,count} pagination) ----
   * `req` è il biglietto della richiesta in corso (useLatestRequest): ogni
   * fetch (prima pagina o «Carica altre») ne prende uno e scarta la propria
   * risposta se nel frattempo ne è partita un'altra. Senza, premendo «Carica altre» e
   * cambiando subito filtro le 50 clienti del filtro precedente finivano in
   * coda alla lista nuova, con il conteggio in testata che non tornava. */
  const req = useLatestRequest();
  const shownParams = useRef(null);
  useEffect(() => {
    const seq = req.begin();
    // Filtro o ricerca cambiati: da capo. Un aggiornamento (evento dal vivo,
    // salvataggio in scheda) ricarica in silenzio le righe già scorse: prima
    // la lista si svuotava e tornava ai primi 50, in cima, e chi scorreva
    // «Mostra altri» su migliaia di clienti perdeva il segno a ogni
    // salvataggio, suo o di un'altra postazione (14-24).
    const fresh = shownParams.current !== listParams;
    shownParams.current = listParams;
    const loaded = fresh ? 0 : (itemsRef.current?.length || 0);
    if (fresh) setItems(null);
    clientsApi.list({ ...listParams, limit: Math.max(PAGE, loaded), offset: 0 })
      .then((res) => { if (req.isLatest(seq)) { setItems(res.items); setCount(res.count); } })
      .catch((err) => {
        if (!req.isLatest(seq) || !fresh) return;   // un aggiornamento fallito lascia la lista com'è
        setItems([]); setCount(0);
        toastApiError(err, fireToast, t);
      });
  }, [listParams, refreshKey]); // eslint-disable-line react-hooks/exhaustive-deps

  /* Scarica i contatti dell'elenco com'è filtrato (di default tutte le attive),
   * leggendo le pagine una dopo l'altra: il file è completo anche con migliaia
   * di schede, non solo le prime 50 a video. */
  const exportCsv = async () => {
    setExporting(true);
    try {
      const all = await fetchAllClients((page) => clientsApi.list({ ...listParams, ...page }));
      const blob = new Blob([clientsToCsv(all)], { type: 'text/csv;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url; a.download = `contatti-${todayStr()}.csv`;
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      fireToast({ msg: counted(all.length, t, ['contatto esportato', 'contact exported'], ['contatti esportati', 'contacts exported']), icon: 'check' });
    } catch (err) {
      toastApiError(err, fireToast, t);
    } finally {
      setExporting(false);
    }
  };

  const loadMore = async () => {
    const seq = req.begin();
    setLoadingMore(true);
    try {
      const res = await clientsApi.list({ ...listParams, limit: PAGE, offset: items.length });
      if (!req.isLatest(seq)) return;
      setItems((l) => appendPage(l, res.items));
      setCount(res.count);
    } catch (err) {
      if (!req.isLatest(seq)) return;
      toastApiError(err, fireToast, t);
    } finally { setLoadingMore(false); }
  };

  /* ---- conteggi delle card (sole schede attive) ----
   * Tutti in una risposta (GET /api/clients/counts). Prima una lista
   * `limit=1` per «Attivi» e una per ogni etichetta: 1+N richieste a ogni
   * evento del feed dal vivo, su ogni postazione aperta sulla sezione (voce 43
   * dei bug sospetti del 24/09). Se la risposta non arriva, le card restano in
   * caricamento. */
  useEffect(() => {
    let dead = false;
    clientsApi.counts()
      .then((res) => {
        if (dead) return;
        setCatCounts(Object.fromEntries([['__active', res.active], ['__birthday', res.birthdays_today ?? 0], ...res.categories.map((c) => [c.id, c.count])]));
      })
      .catch(() => { if (!dead) setCatCounts({}); });
    return () => { dead = true; };
  }, [clientCategories, refreshKey]);

  /* ---- refetch after globally-hosted clienti modals close (topbar "Nuova",
   * bulk import) — mutations happen inside the modal components. ---- */
  useOnModalClosed(modal, ['newclient', 'bulkimport'], bump);

  const segOpts = [
    ['all', t('Tutti', 'All')],
    ['__active', t('Attivi', 'Active')],
    ['__birthday', t('Compleanni oggi', 'Birthdays today')],
    // «Nuove» solo col segno acceso dal titolare (Impostazioni): senza, chi non
    // chiude le visite in Youty si ritrovava tutta la rubrica fra le nuove.
    ...(settings?.new_client_badge ? [['__new', t('Nuove', 'New')]] : []),
    ['__blacklist', t('Lista nera', 'Blacklist')],
    ...clientCategories.map((cc) => [cc.id, cc.name]),
    ['__archived', t('Archiviati', 'Archived')],
  ];
  const activeLabel = (segOpts.find((s) => s[0] === seg) || segOpts[0])[1];
  const catCards = [
    { key: '__active', label: t('Attivi', 'Active'), color: '#C2E8CB' },
    { key: '__birthday', label: t('Compleanni oggi', 'Birthdays today'), color: '#F4C7A1', icon: 'cake' },
    ...clientCategories.map((cc) => ({ key: cc.id, label: cc.name, color: cc.color || 'var(--hair)' })),
  ];

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
      {/* category summary cards — client category catalog (+ always-on Attivi) */}
      <div className="scroll" style={{ display: 'flex', gap: 12, padding: '20px 24px 4px', overflowX: 'auto', flexShrink: 0 }}>
        {catCards.map((cc) => {
          const on = seg === cc.key;
          const n = catCounts ? catCounts[cc.key] : null;
          return (
            <button key={cc.key} onClick={() => setSeg(on ? 'all' : cc.key)} style={{ width: 150, flexShrink: 0, textAlign: 'left', cursor: 'pointer', background: 'var(--surface)', border: '1px solid ' + (on ? cc.color : 'var(--hair)'), borderRadius: 16, padding: '14px 16px', boxShadow: 'var(--sh-sm)', position: 'relative', overflow: 'hidden' }}>
              <span style={{ position: 'absolute', left: 0, top: 0, bottom: 0, width: 4, background: cc.color }} />
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                {cc.icon
                  ? <Icon name={cc.icon} size={12} color="var(--warn)" />
                  : <span style={{ width: 10, height: 10, borderRadius: 99, background: cc.color, flexShrink: 0 }} />}
                <span style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--muted)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{cc.label}</span>
              </div>
              {n == null
                ? <div className="skel" style={{ height: 26, width: 44, marginTop: 8, borderRadius: 8 }} />
                : <div style={{ fontSize: 26, fontWeight: 700, color: 'var(--ink)', marginTop: 6 }}>{n}</div>}
            </button>
          );
        })}
      </div>

      <div style={{ display: 'flex', flex: 1, minHeight: 0 }}>
        {/* list */}
        <div style={{ width: 360, flexShrink: 0, borderRight: '1px solid var(--hair)', display: 'flex', flexDirection: 'column', background: 'var(--paper)' }}>
          <div style={{ padding: '18px 20px 12px' }}>
            <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
              <div className="dk-search" style={{ flex: 1, width: 'auto' }}>
                <Icon name="search" size={18} color="var(--muted-2)" />
                <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder={t('Cerca cliente…', 'Search client…')} />
                {search && <button aria-label={t('Cancella la ricerca', 'Clear the search')} onClick={() => setSearch('')} style={{ cursor: 'pointer', display: 'grid', placeItems: 'center' }}><Icon name="x" size={15} color="var(--muted-2)" /></button>}
              </div>
              <GroupedFilterMenu t={t} groups={[
                { label: t('Categoria', 'Category'), value: seg, set: setSeg, opts: segOpts },
                { label: t('Affidabilità', 'Reliability'), value: relFilt, set: setRelFilt, opts: [['all', t('Tutte', 'All')], ['good', t('Ottima', 'Excellent')], ['watch', t('Da seguire', 'Watch')], ['risk', t('A rischio', 'At risk')]] },
              ]} />
            </div>
            {/* i pulsanti su una riga e il conteggio sotto: insieme non stanno in 320 px, e «566 clienti» andava a capo */}
            <div style={{ display: 'flex', gap: 8, marginTop: 12 }}>
              <button className="dk-btn dk-btn--ghost" style={{ flex: 1, height: 34, fontSize: 12.5, padding: '0 8px' }} onClick={() => openModal('bulkimport')}><Icon name="arrowDn" size={15} />{t('Importa', 'Import')}</button>
              <button className="dk-btn dk-btn--ghost" style={{ flex: 1, height: 34, fontSize: 12.5, padding: '0 8px' }} disabled={exporting || !count} onClick={exportCsv}><Icon name="arrowUp" size={15} />{exporting ? t('Esporto…', 'Exporting…') : t('Esporta', 'Export')}</button>
              <button className="dk-btn dk-btn--clay" style={{ flex: 1, height: 34, fontSize: 12.5, padding: '0 8px' }} onClick={() => openModal('newclient')}><Icon name="plus" size={15} color="#fff" />{t('Nuovo', 'New')}</button>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, marginTop: 10 }}>
              <span className="t-sm" style={{ color: 'var(--muted)', fontWeight: 600 }}>
                {counted(items == null ? '…' : count, t, ['cliente', 'client'], ['clienti', 'clients'])}{seg !== 'all' ? ' · ' + activeLabel : ''}
              </span>
              {(seg !== 'all' || relFilt !== 'all') && <button onClick={() => { setSeg('all'); setRelFilt('all'); }} style={{ cursor: 'pointer', fontSize: 12.5, fontWeight: 700, color: 'var(--clay-ink)', background: 'transparent', border: 'none' }}>{t('Azzera', 'Clear')}</button>}
            </div>
          </div>

          {requests.length > 0 && (
            <div style={{ padding: '0 12px 8px', display: 'flex', flexDirection: 'column', gap: 6 }}>
              {requests.slice(0, 3).map((e) => (
                <div key={e.id} style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '8px 10px', borderRadius: 10, background: 'var(--warn-tint)', fontSize: 12.5, color: 'var(--ink-2)' }}>
                  <Icon name="user" size={14} color="var(--warn)" />
                  <span style={{ flex: 1, minWidth: 0 }}>{e.summary}</span>
                  <button type="button" onClick={() => setSelClient(e.payload.client_id)} style={{ fontSize: 12.5, fontWeight: 700, color: 'var(--clay-ink)', background: 'transparent', border: 'none', cursor: 'pointer', whiteSpace: 'nowrap' }}>{t('Apri scheda', 'Open profile')}</button>
                  <button type="button" onClick={() => setDismissed((s) => new Set(s).add(e.id))} aria-label={t('Nascondi', 'Dismiss')} title={t('Nascondi', 'Dismiss')} style={{ display: 'grid', placeItems: 'center', background: 'transparent', border: 'none', cursor: 'pointer', padding: 2 }}><Icon name="x" size={12} color="var(--muted)" /></button>
                </div>
              ))}
            </div>
          )}

          <div className="scroll" style={{ flex: 1, overflowY: 'auto', padding: '0 12px 16px' }}>
            {items == null && [...Array(7)].map((_, i) => <div key={i} className="skel" style={{ height: 74, borderRadius: 12, marginBottom: 6 }} />)}
            {items != null && items.map((cl) => {
              const on = cl.id === selClient;
              return (
                <button key={cl.id} className="dk-row" onClick={() => setSelClient(cl.id)} style={{ display: 'flex', alignItems: 'flex-start', gap: 12, padding: '11px 12px', borderRadius: 12, width: '100%', textAlign: 'left', background: on ? 'var(--surface)' : 'transparent', boxShadow: on ? 'var(--sh-sm)' : 'none', marginBottom: 2, border: 'none' }}>
                  <Avatar initials={initialsOf(cl.full_name)} size={42} />
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                      <span style={{ fontWeight: 700, fontSize: 14.5, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{cl.full_name}</span>
                      {cl.deposit_always && <Icon name="coupon" size={13} color="var(--warn)" />}
                    </div>
                    <div className="t-sm" style={{ color: 'var(--muted)', marginTop: 1, display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
                      {(() => {
                        // senza un numero suo: «tramite Laura Rossi» o «senza telefono»
                        const line = phoneLine(cl, t);
                        return line.kind === 'phone'
                          ? <span className="tabnum">{line.text}</span>
                          : <span style={{ fontStyle: 'italic', color: 'var(--muted-2)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{line.text}</span>;
                      })()}
                      {cl.lang === 'en' ? <span>· EN</span> : null}
                      {cl.gender && <span title={genderLabel(cl.gender, t)} style={{ color: 'var(--muted-2)' }}>{genderGlyph(cl.gender)}</span>}
                      {(() => { const n = daysToBirthday(cl.birthday); return n != null && n <= 7 ? <span title={n === 0 ? t('Compleanno oggi', 'Birthday today') : n === 1 ? t('Compleanno domani', 'Birthday tomorrow') : t(`Compleanno tra ${n} giorni`, `Birthday in ${n} days`)} style={{ display: 'inline-flex', alignItems: 'center', gap: 3, color: 'var(--warn)', fontWeight: 700, fontSize: 11 }}><Icon name="cake" size={11} color="var(--warn)" />{n === 0 ? t('oggi', 'today') : t(`${n}g`, `${n}d`)}</span> : null; })()}
                    </div>
                    <div style={{ display: 'flex', gap: 5, marginTop: 7, flexWrap: 'wrap' }}>
                      {cl.blacklisted && (
                        <span data-blacklist="" title={cl.blacklist_reason || t('Non prenota da sola: app e assistente la rimandano al salone', 'Can’t self-book: app and assistant send her to the salon')} style={{ fontSize: 10.5, fontWeight: 700, color: '#FFFFFF', background: 'var(--danger)', padding: '2px 8px', borderRadius: 99, whiteSpace: 'nowrap' }}>{t('Lista nera', 'Blacklist')}</span>
                      )}
                      {cl.is_new && (
                        <span data-new="" title={t('Non è ancora venuta in salone', 'Hasn’t visited yet')} style={{ fontSize: 10.5, fontWeight: 700, color: 'var(--clay-ink)', background: 'var(--clay-tint)', padding: '2px 8px', borderRadius: 99, whiteSpace: 'nowrap' }}>{t('Nuova', 'New')}</span>
                      )}
                      <RelBadge score={cl.reliability} t={t} sm />
                      {amountDue(cl) != null && (
                        <span title={t('Conti non saldati: il saldo si fa in cassa', 'Unpaid bills: settle them at the till')} style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 10.5, fontWeight: 700, color: 'var(--danger)', background: 'var(--danger-tint)', padding: '2px 8px', borderRadius: 99, whiteSpace: 'nowrap' }}>
                          {t(`Da saldare ${fmtEur(amountDue(cl), lang)}`, `${fmtEur(amountDue(cl), lang)} to pay`)}
                        </span>
                      )}
                      {(cl.categories || []).slice(0, 2).map((cat) => <CatChip key={cat.id} cat={cat} sm />)}
                    </div>
                  </div>
                </button>
              );
            })}
            {items != null && !items.length && (
              <div style={{ padding: '30px 12px' }}>
                <EmptyState icon="search" title={t('Nessun cliente', 'No clients')} sub={t('Prova un altro filtro o nome.', 'Try another filter or name.')} />
              </div>
            )}
            {items != null && items.length < count && (
              <button className="dk-btn dk-btn--ghost" style={{ width: '100%', marginTop: 8 }} disabled={loadingMore} onClick={loadMore}>
                {loadingMore ? t('Carico…', 'Loading…') : t(`Mostra altri (${count - items.length})`, `Show more (${count - items.length})`)}
              </button>
            )}
          </div>
        </div>

        {/* detail */}
        <div className="scroll" style={{ flex: 1, overflowY: 'auto', minWidth: 0, padding: '20px 24px 24px', background: 'var(--paper)' }}>
          {selClient ? (
            <div className="dk-card" style={{ background: 'var(--surface)', borderRadius: 18, border: '1px solid var(--hair)', boxShadow: 'var(--sh-card)', minHeight: '100%' }}>
              <ClientProfile key={selClient} clientId={selClient}
                onChanged={bump}
                onDeleted={() => { setSelClient(null); bump(); }} />
            </div>
          ) : (
            <EmptyState icon="clients" title={t('Seleziona un cliente', 'Select a client')} sub={t('Scegli un cliente dalla lista per aprire la scheda.', 'Pick a client from the list to open the profile.')} />
          )}
        </div>
      </div>
    </div>
  );
}
