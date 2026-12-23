// ClientPicker — ricerca cliente (nome/telefono) + creazione rapida inline.
// La tendina si apre solo quando si è digitato qualcosa (MIN_Q): con quattromila
// clienti in anagrafica, «gli ultimi inseriti» che comparivano da soli aprendo il
// campo non erano mai quelli giusti — solo un pannello da scavalcare.
// Usato dal drawer "nuova prenotazione" e dalla prenotazione di gruppo: un solo
// componente, stessa UX. Tastiera: ↑/↓ scorrono, Invio seleziona, Esc chiude.
// "Nuovo cliente" apre un mini-form (nome, cognome, telefono) precompilato con
// quanto digitato: si crea e si seleziona senza uscire dalla prenotazione. Il
// bottone sta sempre accanto al campo di ricerca, non solo fra i risultati:
// per una cliente nuova bisognava prima scrivere qualcosa e aspettare che la
// ricerca non trovasse niente.
// «Scheda completa» espande lo STESSO riquadro con tutto ciò che c'è in
// anagrafica (email, compleanno, lingua, etichette, origine, nota, consensi):
// chi prenota al telefono raccoglie i dati mentre parla, senza aprire Clienti.
import { useEffect, useRef, useState } from 'react';
import { ApiError, apiErrorText, Avatar, Icon, PhoneInput, Toggle, isPlausiblePhone } from '@youty/shared';
import { useDash } from '../../ctx.jsx';
import { initialsOf } from './lib.js';
import * as agendaApi from './agendaApi.js';
import { GenderPicker } from '../../ui/index.js';
import { BirthdayInput } from '../clienti/components.jsx';
import { phoneHolderOf } from '../clienti/helpers.js';

// stesse origini proposte dalla scheda anagrafica completa
const ORIGINS = ['Passaparola', 'Instagram', 'Google', 'Facebook', 'TikTok', 'Sito web', 'Passaggio', 'Volantino'];
const EMPTY_DRAFT = {
  first_name: '', last_name: '', phone: '', gender: '',
  email: '', birthday: '', lang: 'it', origin: '', tags: [], note: '',
  privacy: true, marketing: false, whatsapp: true,
};

const looksLikePhone = (s) => /^[+\d][\d\s./-]{4,}$/.test(String(s || '').trim());

/* Lunghezze massime di ClientIn (le colonne della scheda): oltre, la creazione
 * falliva con un 422 in inglese senza dire quale campo (17-12). */
const MAX = { first_name: 80, last_name: 80, email: 254, origin: 60 };

/** Caratteri minimi prima di cercare e di aprire la tendina. */
const MIN_Q = 2;

export default function ClientPicker({ value, onChange, autoFocus = false, placeholder }) {
  const { t, lang, fireToast, hasScope, clientCategories } = useDash();
  const canCreate = hasScope('clients');
  const [full, setFull] = useState(false);   // scheda completa aperta

  const [q, setQ] = useState('');
  const [open, setOpen] = useState(false);
  const [results, setResults] = useState(null); // null = caricamento
  const [hi, setHi] = useState(0);
  const [creating, setCreating] = useState(false);
  const [draft, setDraft] = useState(EMPTY_DRAFT);
  const [err, setErr] = useState('');
  const [saving, setSaving] = useState(false);
  // Scheda archiviata con lo stesso numero (409 della creazione, 06-02): si
  // riattiva quella, con storico e punti, invece di un vicolo cieco.
  const [archived, setArchived] = useState(null);   // { id, name }
  // Numero già di un'altra cliente attiva (madre e figlia, coppie): { id, name, allowed }
  const [holder, setHolder] = useState(null);
  const inputRef = useRef(null);
  const firstRef = useRef(null);
  const blurTimer = useRef(null);

  useEffect(() => { if (autoFocus && !value) inputRef.current?.focus(); }, [autoFocus, value]);

  /* ricerca (debounced) — solo da MIN_Q caratteri in su */
  useEffect(() => {
    if (!open || value || q.trim().length < MIN_Q) return;
    let alive = true;
    setResults(null);
    const tm = setTimeout(() => {
      agendaApi.searchClients(q.trim())
        .then((res) => { if (alive) { setResults(res.items || []); setHi(0); } })
        .catch(() => { if (alive) setResults([]); });
    }, 180);
    return () => { alive = false; clearTimeout(tm); };
  }, [q, open, value]);

  const pick = (c) => { onChange(c); setQ(''); setOpen(false); setCreating(false); setErr(''); setArchived(null); setHolder(null); };

  const startCreate = () => {
    const raw = q.trim();
    const d = { ...EMPTY_DRAFT };
    if (looksLikePhone(raw)) d.phone = raw;
    else { const [first, ...rest] = raw.split(/\s+/).filter(Boolean); d.first_name = (first || '').slice(0, MAX.first_name); d.last_name = rest.join(' ').slice(0, MAX.last_name); }
    setDraft(d); setErr(''); setArchived(null); setCreating(true); setFull(false); setOpen(false);
    requestAnimationFrame(() => (d.first_name ? null : firstRef.current)?.focus?.());
  };
  const setD = (patch) => setDraft((d) => ({ ...d, ...patch }));

  /* `contactId`: la scheda nasce senza telefono e si contatta tramite quella
   * cliente («Usa il numero di … come contatto»). Il telefono non è più
   * obbligatorio: una bambina o chi riceve un regalo un numero suo non l'ha. */
  const create = async (contactId = null) => {
    if (saving) return;   // niente doppia creazione da doppio Invio/clic
    const first = draft.first_name.trim(), last = draft.last_name.trim();
    const phone = contactId ? '' : draft.phone.trim();
    if (!first) { setErr(t('Il nome è obbligatorio', 'First name is required')); return; }
    // Stesso controllo della scheda anagrafica: un numero che nessuno può
    // ricevere nasceva qui e non riceveva mai conferme né codici.
    if (phone && !isPlausiblePhone(phone)) { setErr(t('Numero non valido: controlla prefisso e cifre', 'Invalid number: check the prefix and digits')); return; }
    setSaving(true); setErr(''); setArchived(null); setHolder(null);
    try {
      // stessi campi della scheda anagrafica: ciò che non viene compilato resta vuoto
      const c = await agendaApi.createClient({
        first_name: first, last_name: last, phone, contact_client_id: contactId, gender: draft.gender || '',
        email: draft.email.trim(), lang: draft.lang, category_ids: draft.tags,
        birthday: draft.birthday || null,
        origin: draft.origin.trim() || t('Inserimento manuale', 'Manual entry'),
        whatsapp_reminders: draft.whatsapp,
        consents: { privacy: draft.privacy, marketing: draft.marketing, card_charge: false },
      });
      if (draft.note.trim()) {
        // la cliente esiste già: una nota non riuscita non deve bloccare la prenotazione
        try { await agendaApi.addClientNote(c.id, { text: draft.note.trim(), visibility: 'private' }); }
        catch { /* ignora */ }
      }
      fireToast({ msg: t(`Cliente creato: ${c.full_name}`, `Client created: ${c.full_name}`), icon: 'check' });
      pick(c);
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && e.data?.archived_client_id) {
        setArchived({ id: e.data.archived_client_id, name: e.data.archived_client_name || '' });
      }
      const taken = e instanceof ApiError ? phoneHolderOf(e) : null;
      setHolder(taken);
      // l'offerta dice già tutto: niente errore rosso accanto
      setErr(taken?.allowed ? '' : apiErrorText(e, t));
    } finally { setSaving(false); }
  };

  const reactivate = async () => {
    if (saving || !archived) return;
    setSaving(true); setErr('');
    try {
      const c = await agendaApi.reactivateClient(archived.id);
      fireToast({ msg: t(`Scheda di ${c.full_name} riattivata`, `${c.full_name}'s profile reactivated`), icon: 'check' });
      pick(c);
    } catch (e) {
      setErr(apiErrorText(e, t));
    } finally { setSaving(false); }
  };

  const onKey = (e) => {
    // ↓ apre comunque la tendina: chi vuole vedere l'elenco può chiederlo
    if (!open) { if (e.key === 'ArrowDown' && q.trim().length >= MIN_Q) setOpen(true); return; }
    const n = (results || []).length;
    if (e.key === 'ArrowDown') { e.preventDefault(); setHi((i) => Math.min(n, i + 1)); } // n = riga "nuovo cliente"
    else if (e.key === 'ArrowUp') { e.preventDefault(); setHi((i) => Math.max(0, i - 1)); }
    else if (e.key === 'Enter') {
      e.preventDefault();
      if (results && hi < n) pick(results[hi]);
      else if (canCreate) startCreate();
    } else if (e.key === 'Escape') {
      // Esc qui chiude la tendina e basta: senza preventDefault arrivava anche
      // al drawer (layers.js), che si chiudeva con le righe già compilate.
      e.preventDefault();
      setOpen(false);
    }
  };
  /* Esc nel mini-form «Nuovo cliente» lo annulla, come la X, senza chiudere il
   * drawer sotto. Una tendina interna che usa Esc per sé (il prefisso del
   * telefono) lo ha già consumato: allora non si tocca niente. */
  const cancelCreate = () => { setCreating(false); setFull(false); setOpen(true); setTimeout(() => inputRef.current?.focus(), 30); };
  const onCreateKey = (e) => {
    if (e.key !== 'Escape' || e.defaultPrevented) return;
    e.preventDefault();
    cancelCreate();
  };

  const inputCss = { border: '1px solid var(--hair)', borderRadius: 10, outline: 'none', fontSize: 13.5, padding: '9px 11px', fontFamily: 'var(--sans)', background: 'var(--surface)', boxSizing: 'border-box', width: '100%' };

  /* ---- selezionato ---- */
  if (value) {
    return (
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '9px 10px', borderRadius: 12, background: 'var(--clay-tint)', border: '1.5px solid color-mix(in srgb, var(--clay) 40%, transparent)' }}>
        <Avatar initials={initialsOf(value.full_name)} size={34} color="var(--clay-tint2)" />
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ fontWeight: 700, fontSize: 14, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{value.full_name}</div>
          <div className="t-sm tabnum" style={{ color: 'var(--muted)', display: 'flex', gap: 8, alignItems: 'center' }}>
            {value.phone && <span>{value.phone}</span>}
            {value.deposit_always && <span style={{ fontSize: 10.5, fontWeight: 700, color: 'var(--warn)', background: 'var(--warn-tint)', padding: '1px 7px', borderRadius: 99 }}>{t('Caparra sempre', 'Deposit always')}</span>}
          </div>
        </div>
        <button type="button" onClick={() => { onChange(null); setTimeout(() => inputRef.current?.focus(), 30); }} className="dk-btn dk-btn--ghost" style={{ height: 30, padding: '0 10px', fontSize: 12.5, borderRadius: 9 }}>{t('Cambia', 'Change')}</button>
      </div>
    );
  }

  /* ---- creazione rapida (+ scheda completa a richiesta) ---- */
  if (creating) {
    const Label = ({ children }) => <div className="t-meta" style={{ fontSize: 9.5, marginBottom: 5 }}>{children}</div>;
    return (
      <div onKeyDown={onCreateKey} style={{ border: '1.5px solid var(--clay)', borderRadius: 12, padding: 12, background: 'var(--surface)' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 10 }}>
          <div style={{ width: 28, height: 28, borderRadius: 8, background: 'var(--clay-tint)', display: 'grid', placeItems: 'center' }}><Icon name="user" size={15} color="var(--clay-ink)" /></div>
          <div style={{ flex: 1, fontWeight: 700, fontSize: 13.5 }}>{t('Nuovo cliente', 'New client')}</div>
          <button type="button" onClick={cancelCreate} className="dk-iconbtn" style={{ width: 28, height: 28, borderRadius: 8 }} title={t('Annulla (Esc)', 'Cancel (Esc)')}><Icon name="x" size={14} /></button>
        </div>

        {/* essenziale: nome, cognome, telefono, genere */}
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8, marginBottom: 8 }}>
          <input ref={firstRef} autoFocus={!draft.first_name} value={draft.first_name} maxLength={MAX.first_name} onChange={(e) => setD({ first_name: e.target.value })} placeholder={t('Nome *', 'First name *')} style={inputCss} onKeyDown={(e) => e.key === 'Enter' && create()} />
          <input value={draft.last_name} maxLength={MAX.last_name} onChange={(e) => setD({ last_name: e.target.value })} placeholder={t('Cognome', 'Last name')} style={inputCss} onKeyDown={(e) => e.key === 'Enter' && create()} />
        </div>
        <div style={{ marginBottom: 8 }}>
          <PhoneInput value={draft.phone} onChange={(v) => { setD({ phone: v }); setArchived(null); setHolder(null); }} lang={lang} autoFocus={!!draft.first_name} onEnter={() => create()} ariaLabel={t('Telefono (facoltativo)', 'Phone (optional)')} />
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
          <span className="t-sm" style={{ color: 'var(--muted)', fontWeight: 600, fontSize: 12 }}>{t('Genere', 'Gender')}</span>
          <GenderPicker value={draft.gender} onChange={(g) => setD({ gender: g })} t={t} compact />
        </div>

        {/* scheda completa: tutto il resto dell'anagrafica, senza uscire da qui */}
        {full && (
          <div style={{ borderTop: '1px solid var(--hair)', paddingTop: 10, marginBottom: 8, display: 'flex', flexDirection: 'column', gap: 10 }}>
            <div>
              <Label>Email</Label>
              <input type="email" value={draft.email} maxLength={MAX.email} onChange={(e) => setD({ email: e.target.value })} placeholder="nome@email.it" style={inputCss} />
            </div>
            <div>
              <Label>{t('Compleanno', 'Birthday')}</Label>
              <BirthdayInput value={draft.birthday} onChange={(v) => setD({ birthday: v })} t={t} lang={lang} />
            </div>
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
              <div>
                <Label>{t('Lingua', 'Language')}</Label>
                <div style={{ display: 'flex', gap: 6 }}>
                  {[['it', 'Italiano'], ['en', 'English']].map(([k, l]) => (
                    <button key={k} type="button" onClick={() => setD({ lang: k })} className={'dk-pill' + (draft.lang === k ? ' dk-pill--on' : '')} style={{ padding: '5px 11px', fontSize: 12 }}>{l}</button>
                  ))}
                </div>
              </div>
              <div>
                <Label>{t('Come ci ha conosciuto', 'How they found us')}</Label>
                <input list="dk-origins" value={draft.origin} maxLength={MAX.origin} onChange={(e) => setD({ origin: e.target.value })} placeholder={t('es. Passaparola', 'e.g. Word of mouth')} style={inputCss} />
                <datalist id="dk-origins">{ORIGINS.map((o) => <option key={o} value={o} />)}</datalist>
              </div>
            </div>
            {(clientCategories || []).length > 0 && (
              <div>
                <Label>{t('Etichette', 'Labels')}</Label>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                  {clientCategories.map((cat) => {
                    const on = draft.tags.includes(cat.id);
                    return (
                      <button key={cat.id} type="button" onClick={() => setD({ tags: on ? draft.tags.filter((x) => x !== cat.id) : [...draft.tags, cat.id] })} className={'dk-pill' + (on ? ' dk-pill--on' : '')} style={{ padding: '4px 10px 4px 8px', fontSize: 12 }}>
                        <span style={{ width: 7, height: 7, borderRadius: 99, background: cat.color }} />{cat.name}{on && <Icon name="check" size={11} stroke={2.6} />}
                      </button>
                    );
                  })}
                </div>
              </div>
            )}
            <div>
              <Label>{t('Nota iniziale (privata)', 'First note (private)')}</Label>
              <textarea value={draft.note} onChange={(e) => setD({ note: e.target.value })} rows={2} placeholder={t('es. allergica alla resina, preferisce il pomeriggio…', 'e.g. allergic to resin, prefers afternoons…')} style={{ ...inputCss, resize: 'vertical' }} />
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6, padding: '8px 10px', background: 'var(--surface-2)', borderRadius: 10 }}>
              {[
                ['privacy', t('Consenso privacy', 'Privacy consent'), t('Obbligatorio per trattare i dati', 'Required to process personal data')],
                ['marketing', t('Consenso marketing', 'Marketing consent'), t('Promozioni e comunicazioni', 'Promotions and campaigns')],
                ['whatsapp', t('Promemoria WhatsApp', 'WhatsApp reminders'), t('Conferme e promemoria appuntamento', 'Booking confirmations and reminders')],
              ].map(([k, label, sub]) => (
                <div key={k} style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ fontWeight: 600, fontSize: 12.5 }}>{label}</div>
                    <div className="t-sm" style={{ color: 'var(--muted-2)', fontSize: 11 }}>{sub}</div>
                  </div>
                  <Toggle on={draft[k]} onChange={(v) => setD({ [k]: v })} label={label} />
                </div>
              ))}
            </div>
          </div>
        )}

        {archived && (
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8, padding: '8px 10px', borderRadius: 10, background: 'var(--warn-tint)' }}>
            <Icon name="alert" size={15} color="var(--warn)" />
            <span style={{ flex: 1, fontSize: 12.5, fontWeight: 600, color: 'var(--ink-2)' }}>
              {t(`Il numero è di una scheda archiviata${archived.name ? `: ${archived.name}` : ''}. Riattivala: storico e punti restano i suoi.`, `This number belongs to an archived profile${archived.name ? `: ${archived.name}` : ''}. Reactivate it: history and points stay with it.`)}
            </span>
            <button type="button" className="dk-btn dk-btn--clay" style={{ height: 30, fontSize: 12, flexShrink: 0 }} disabled={saving} onClick={reactivate}>
              <Icon name="refresh" size={13} color="#fff" />{t('Riattiva e seleziona', 'Reactivate & select')}
            </button>
          </div>
        )}
        {holder?.allowed && (
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8, padding: '8px 10px', borderRadius: 10, background: 'var(--warn-tint)' }}>
            <Icon name="alert" size={15} color="var(--warn)" />
            <span style={{ flex: 1, fontSize: 12.5, fontWeight: 600, color: 'var(--ink-2)' }}>
              {t(`Il numero è già di ${holder.name}. Se lo condividono, la nuova scheda nasce senza telefono e si contatta tramite lei.`, `This number already belongs to ${holder.name}. If they share it, the new profile is created without a phone and is contacted through them.`)}
            </span>
            <button type="button" className="dk-btn dk-btn--clay" style={{ height: 30, fontSize: 12, flexShrink: 0 }} disabled={saving} onClick={() => create(holder.id)}>
              <Icon name="user" size={13} color="#fff" />{t(`Usa il numero di ${holder.name.split(' ')[0] || holder.name}`, `Use ${holder.name.split(' ')[0] || holder.name}’s number`)}
            </button>
          </div>
        )}
        {err && <div style={{ display: 'flex', alignItems: 'center', gap: 7, fontSize: 12.5, fontWeight: 600, color: 'var(--danger)', marginBottom: 8 }}><Icon name="alert" size={14} color="var(--danger)" />{err}</div>}
        <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
          <button type="button" onClick={() => setFull((v) => !v)} style={{ display: 'inline-flex', alignItems: 'center', gap: 5, background: 'transparent', border: 'none', cursor: 'pointer', fontSize: 12.5, fontWeight: 700, color: 'var(--clay-ink)', padding: 0 }}>
            <Icon name="chevD" size={13} color="var(--clay-ink)" style={{ transform: full ? 'rotate(180deg)' : 'none', transition: 'transform 140ms' }} />
            {full ? t('Solo l’essenziale', 'Essentials only') : t('Scheda completa', 'Full profile')}
          </button>
          <span className="t-sm" style={{ color: 'var(--muted-2)', flex: 1, minWidth: 90, fontSize: 11.5 }}>
            {full ? t('Tutto quello che c’è in anagrafica.', 'Everything the client profile holds.') : t('Il resto si completa dopo.', 'You can complete it later.')}
          </span>
          <button type="button" className="dk-btn dk-btn--clay" style={{ height: 36, fontSize: 13 }} onClick={() => create()} disabled={saving}>
            <Icon name="check" size={15} color="#fff" />{saving ? t('Creazione…', 'Creating…') : t('Crea e seleziona', 'Create & select')}
          </button>
        </div>
      </div>
    );
  }

  /* ---- ricerca ---- */
  const list = results || [];
  return (
    <div style={{ position: 'relative' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
      <div className="dk-search" style={{ flex: 1, minWidth: 0, height: 40, borderRadius: 12, borderColor: open ? 'var(--line-strong)' : undefined }}>
        <Icon name="search" size={16} color="var(--muted-2)" />
        <input
          ref={inputRef} value={q} onChange={(e) => { setQ(e.target.value); setOpen(e.target.value.trim().length >= MIN_Q); }}
          placeholder={placeholder || t('Cerca per nome o telefono…', 'Search by name or phone…')}
          onFocus={() => { clearTimeout(blurTimer.current); if (q.trim().length >= MIN_Q) setOpen(true); }}
          onBlur={() => { blurTimer.current = setTimeout(() => setOpen(false), 160); }}
          onKeyDown={onKey}
          aria-expanded={open} aria-autocomplete="list" role="combobox"
        />
        {q && <button type="button" aria-label={t('Cancella la ricerca', 'Clear the search')} onMouseDown={(e) => e.preventDefault()} onClick={() => { setQ(''); inputRef.current?.focus(); }} style={{ cursor: 'pointer', display: 'grid', placeItems: 'center' }}><Icon name="x" size={14} color="var(--muted-2)" /></button>}
      </div>
      {/* sempre a vista: quello che si è già scritto precompila la scheda */}
      {canCreate && (
        <button type="button" className="dk-btn dk-btn--ghost" onMouseDown={(e) => e.preventDefault()} onClick={startCreate}
          title={t('Crea una cliente nuova: il nome basta, il resto dopo', 'Create a new client: a name is enough, the rest later')}
          style={{ height: 40, padding: '0 12px', borderRadius: 12, fontSize: 13, flexShrink: 0, color: 'var(--clay-ink)' }}>
          <Icon name="plus" size={15} color="var(--clay-ink)" stroke={2.4} />{t('Nuovo cliente', 'New client')}
        </button>
      )}
      </div>
      {open && (
        <div className="dk-card" role="listbox" onMouseDown={(e) => e.preventDefault()} style={{ position: 'absolute', top: 'calc(100% + 6px)', left: 0, right: 0, zIndex: 30, padding: 6, boxShadow: 'var(--sh-pop)', maxHeight: 320, overflowY: 'auto' }}>
          {results === null && [...Array(3)].map((_, i) => <div key={i} className="skel" style={{ height: 42, borderRadius: 10, marginBottom: 4 }} />)}
          {list.map((c, i) => (
            <button key={c.id} type="button" role="option" aria-selected={hi === i} onMouseEnter={() => setHi(i)} onClick={() => pick(c)} className="dk-row"
              style={{ display: 'flex', alignItems: 'center', gap: 10, width: '100%', padding: '7px 9px', borderRadius: 10, textAlign: 'left', border: 'none', background: hi === i ? 'var(--surface-2)' : 'transparent', cursor: 'pointer' }}>
              <Avatar initials={initialsOf(c.full_name)} size={30} />
              <span style={{ flex: 1, minWidth: 0 }}>
                <span style={{ display: 'block', fontWeight: 600, fontSize: 13.5, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{c.full_name}</span>
                <span className="t-sm tabnum" style={{ color: 'var(--muted)', fontSize: 12 }}>{c.phone}{c.reliability != null && c.reliability < 60 ? ' · ' + t('affidabilità bassa', 'low reliability') : ''}{c.blacklisted ? <b style={{ color: 'var(--danger)' }}>{' · ' + t('lista nera', 'blacklist')}</b> : null}</span>
              </span>
              {c.deposit_always && <Icon name="coupon" size={14} color="var(--warn)" title={t('Caparra sempre', 'Deposit always')} />}
            </button>
          ))}
          {results && !list.length && (
            <div className="t-sm" style={{ color: 'var(--muted-2)', padding: '8px 10px' }}>{q.trim() ? t('Nessun cliente trovato', 'No client found') : t('Nessun cliente in anagrafica', 'No clients yet')}</div>
          )}
          {canCreate && results !== null && (
            <button type="button" role="option" aria-selected={hi === list.length} onMouseEnter={() => setHi(list.length)} onClick={startCreate}
              style={{ display: 'flex', alignItems: 'center', gap: 10, width: '100%', padding: '9px 9px', borderRadius: 10, textAlign: 'left', border: 'none', marginTop: list.length ? 4 : 0, background: hi === list.length ? 'var(--clay-tint)' : 'transparent', cursor: 'pointer', borderTop: list.length ? '1px solid var(--hair)' : 'none' }}>
              <span style={{ width: 30, height: 30, borderRadius: 99, background: 'var(--clay-tint)', display: 'grid', placeItems: 'center', flexShrink: 0 }}><Icon name="plus" size={15} color="var(--clay-ink)" stroke={2.4} /></span>
              <span style={{ flex: 1, minWidth: 0 }}>
                <span style={{ display: 'block', fontWeight: 700, fontSize: 13.5, color: 'var(--clay-ink)' }}>{t('Nuovo cliente', 'New client')}{q.trim() ? ` “${q.trim()}”` : ''}</span>
                <span className="t-sm" style={{ color: 'var(--muted)', fontSize: 12 }}>{t('Nome e telefono se c’è, il resto dopo', 'Name and phone if any, the rest later')}</span>
              </span>
              <span className="dk-kbd">↵</span>
            </button>
          )}
        </div>
      )}
    </div>
  );
}
