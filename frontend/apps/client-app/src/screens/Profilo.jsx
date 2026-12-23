// Profilo.jsx — identity + contacts (GET/PUT /api/auth/client/me), language
// toggle, WhatsApp reminders toggle, waitlist summary, loyalty snapshot, logout.
// «Privacy e consensi» apre Consensi.jsx qui dentro (moduli da firmare,
// canali delle promozioni, dichiarazione di salute), solo se il salone l'ha
// accesa (Impostazioni → Moduli e consensi): spenta, il Profilo è quello di prima.
import React from 'react';
import { Icon, Toggle, toastApiError } from '@youty/shared';
import { useApp } from '../ctx.jsx';
import { getMe, getWaitlist, getWallet, setMarketingConsent, updateMe } from '../api/client.js';
import { useApiData } from '../hooks/useApiData.js';
import { headFont, headWeight } from '../theme.js';
import { ClientSubHead } from '../components/ClientSubHead.jsx';
import { NotLoaded } from '../components/NotLoaded.jsx';
import Consensi from './Consensi.jsx';
import { getConsentSettings } from '../api/consents.js';
import { consentsEntryVisible } from '../lib/consents.js';
import { useShop } from '../hooks/useShop.js';

export default function Profilo() {
  const { t, lang, setLang, cardLang, setCardLang, brand, client, setView, fireToast, logout } = useApp();
  const profile = useApiData(getMe, [], { onError: (e) => toastApiError(e, fireToast, t) });
  const { data: me, setData: setMe } = profile;
  // La lingua della scheda la tiene il contesto: la cambia anche il pulsante in alto.
  React.useEffect(() => { if (me?.lang) setCardLang(me.lang); }, [me?.lang, setCardLang]);
  // Richieste attive in lista d'attesa e punti fedeltà sono un di più: se non
  // arrivano non si dicono (i punti restano «—»), senza toast. Il conto si fa
  // appena arriva la risposta.
  const waitlist = useApiData(() => getWaitlist().then((l) => (l || []).filter((w) => w.status === 'active').length), []);
  const loyalty = useApiData(() => getWallet().then((w) => (w?.loyalty || []).reduce((s, p) => s + Number(p.points || 0), 0)), []);
  // «I miei ordini» solo se il salone ha il negozio aperto (null = chiuso o non si sa).
  const shop = useShop();
  const [saving, setSaving] = React.useState(false);
  const [consentBusy, setConsentBusy] = React.useState(false);
  // «Privacy e consensi», aperta dentro il Profilo. All'apertura il Profilo
  // chiede solo se il salone l'ha accesa (spenta di serie: niente voce, come
  // prima); la pagina carica i suoi dati quando la cliente la apre. Senza
  // risposta la voce non c'è, senza toast.
  const consentsApp = useApiData(() => getConsentSettings(), []);
  const [consentsOpen, setConsentsOpen] = React.useState(false);
  // «Riprova» richiede tutto quello che non era arrivato, non solo i suoi dati.
  const retry = () => [profile, waitlist, loyalty, consentsApp].forEach((d) => { if (d.error) d.reload(); });

  const saveMe = async (patch, localToo) => {
    if (saving) return;
    setSaving(true);
    const prev = me;
    setMe((m) => (m ? { ...m, ...patch } : m)); // optimistic
    try {
      const updated = await updateMe(patch);
      setMe(updated);
      if (localToo) localToo(updated);
    } catch (err) {
      setMe(prev);
      toastApiError(err, fireToast, t);
    } finally {
      setSaving(false);
    }
  };

  /* Lingua: a schermo e sulla scheda insieme (setLang di ctx.jsx). Chi era passata
   * all'inglese dal pulsante in alto prima che salvasse anche la scheda vede EN già
   * scelto e riceve i messaggi in italiano: glielo si dice, e toccare EN lo sistema
   * (il tocco sulla lingua già a schermo non faceva niente, 12-07). */
  const otherCardLang = !!cardLang && cardLang !== lang;
  const chooseLang = (l) => { if (l !== lang || otherCardLang) setLang(l); };

  /* Consenso alle comunicazioni promozionali (contratto C12). Dato dal form
   * pubblico o in salone, finora non si poteva più togliere dall'app: nessuna
   * schermata lo mostrava e la cliente restava nelle campagne (06-17). Si
   * cambia con l'endpoint del consenso, che tiene traccia di quando. Il
   * backend che non manda ancora `marketing_consent` non mostra la riga: un
   * interruttore che non sa da che parte stare direbbe il falso. */
  const setConsent = async (accepted) => {
    if (consentBusy || !me) return;
    setConsentBusy(true);
    const prev = me.marketing_consent;
    setMe((m) => (m ? { ...m, marketing_consent: accepted } : m)); // optimistic
    try {
      await setMarketingConsent(accepted);
      fireToast({
        msg: accepted
          ? t('Riceverai offerte e novità dal salone', 'You will receive offers and news from the salon')
          : t('Non riceverai più offerte e promozioni', 'You will no longer receive offers and promotions'),
        icon: 'check',
      });
    } catch (err) {
      setMe((m) => (m ? { ...m, marketing_consent: prev } : m));
      toastApiError(err, fireToast, t);
    } finally {
      setConsentBusy(false);
    }
  };

  // Al ritorno si rilegge la scheda: il consenso alle promozioni cambiato là
  // dentro deve vedersi anche nell'interruttore qui sotto.
  const closeConsents = () => {
    setConsentsOpen(false);
    getMe().then(setMe).catch(() => {});
  };
  if (consentsOpen) return <Consensi onBack={closeConsents} />;

  const firstName = me?.first_name || client?.first_name || '';
  const lastName = me?.last_name || '';
  const fullName = [firstName, lastName].filter(Boolean).join(' ');
  const initials = ((firstName[0] || '') + (lastName[0] || '')).toUpperCase() || (firstName.slice(0, 2) || '·').toUpperCase();
  const waOn = !!me?.whatsapp_reminders;
  const notLoaded = !me && !!profile.error;
  const points = loyalty.data !== null ? Math.round(loyalty.data) + ' pt' : loyalty.error ? '—' : null;

  return (
    <div style={{ paddingBottom: 30 }}>
      <ClientSubHead brand={brand} title={t('Profilo', 'Profile')} onBack={() => setView('home')} />
      <div style={{ padding: '4px 22px' }} className="stagger">

        {/* identity card */}
        <div className="card" style={{ padding: 20, marginBottom: 20, display: 'flex', alignItems: 'center', gap: 15 }}>
          <div style={{ width: 60, height: 60, borderRadius: 99, background: 'var(--brand)', color: 'var(--brand-on)', display: 'grid', placeItems: 'center', fontWeight: 800, fontSize: 22, flexShrink: 0 }}>{initials}</div>
          <div style={{ flex: 1, minWidth: 0 }}>
            {fullName
              ? <div style={{ fontFamily: headFont(brand), fontSize: 22, fontWeight: headWeight(brand), lineHeight: 1.1 }}>{fullName}</div>
              : <div className="skel" style={{ height: 24, width: 140 }} />}
            <div className="t-sm" style={{ color: 'var(--muted)', marginTop: 3 }}>{t('Cliente di', 'Client of')} {brand.name}</div>
          </div>
        </div>

        {/* contact details + loyalty snapshot */}
        <div className="t-meta" style={{ marginBottom: 10 }}>{t('I tuoi dati', 'Your details')}</div>
        {notLoaded ? (
          <NotLoaded what={t('i tuoi dati', 'your details')} onRetry={retry} t={t} style={{ marginBottom: 20 }} />
        ) : (
          <div className="card" style={{ padding: 4, marginBottom: 20, boxShadow: 'none', border: '1px solid var(--hair)' }}>
            {[
              ['phone', t('Telefono', 'Phone'), me ? (me.phone || '—') : null],
              ['mail', 'Email', me ? (me.email || '—') : null],
              ['star', t('Punti fedeltà', 'Loyalty points'), points],
            ].map(([ic, l, v], i) => (
              <div key={l} style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '13px 13px', borderTop: i ? '1px solid var(--hair)' : 'none' }}>
                <Icon name={ic} size={18} color="var(--brand)" />
                <span className="t-sm" style={{ color: 'var(--muted)', flex: 1 }}>{l}</span>
                {v === null
                  ? <span className="skel" style={{ height: 16, width: 90, display: 'inline-block' }} />
                  : <span style={{ fontWeight: 700, fontSize: 14 }}>{v}</span>}
              </div>
            ))}
          </div>
        )}

        {/* gestione — waitlist */}
        <div className="t-meta" style={{ marginBottom: 10 }}>{t('Gestione', 'Manage')}</div>
        <button className="press" onClick={() => setView('waitlist')}
          style={{ width: '100%', textAlign: 'left', display: 'flex', alignItems: 'center', gap: 14, padding: 16, borderRadius: 'var(--r-md)', background: 'var(--brand)', color: 'var(--brand-on)', marginBottom: 10, boxShadow: 'var(--sh-card)' }}>
          <div style={{ width: 44, height: 44, borderRadius: 13, background: 'rgba(255,255,255,0.18)', display: 'grid', placeItems: 'center', flexShrink: 0 }}>
            <Icon name="clock" size={22} color="var(--brand-on)" />
          </div>
          <div style={{ flex: 1, minWidth: 0 }}>
            <div style={{ fontWeight: 700, fontSize: 16 }}>{t('Lista d’attesa', 'Waiting list')}</div>
            <div style={{ fontSize: 13, opacity: 0.85, marginTop: 2 }}>
              {waitlist.data > 0
                ? (waitlist.data === 1 ? t('1 richiesta attiva', '1 active request') : `${waitlist.data} ${t('richieste attive', 'active requests')}`)
                  + ' · ' + t('ti avvisiamo su WhatsApp', 'we’ll ping you on WhatsApp')
                : t('Nessuno slot libero? Mettiti in lista', 'No free slot? Join the list')}
            </div>
          </div>
          <Icon name="chevR" size={20} color="var(--brand-on)" />
        </button>
        {shop && (
          <button className="press card" onClick={() => setView('ordini', { from: 'profilo' })}
            style={{ width: '100%', textAlign: 'left', display: 'flex', alignItems: 'center', gap: 14, padding: 16, marginBottom: 10 }}>
            <div style={{ width: 44, height: 44, borderRadius: 13, background: 'var(--brand-tint)', display: 'grid', placeItems: 'center', flexShrink: 0 }}>
              <Icon name="tag" size={22} color="var(--brand-ink)" />
            </div>
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ fontWeight: 700, fontSize: 16 }}>{t('I miei ordini', 'My orders')}</div>
              <div style={{ fontSize: 13, color: 'var(--muted)', marginTop: 2 }}>{t('Gli acquisti dal negozio del salone', 'Your purchases from the salon shop')}</div>
            </div>
            <Icon name="chevR" size={20} color="var(--muted-2)" />
          </button>
        )}

        {/* preferences */}
        <div className="t-meta" style={{ margin: '18px 0 10px' }}>{t('Preferenze', 'Preferences')}</div>
        <div className="card" style={{ padding: 4, marginBottom: 20, boxShadow: 'none', border: '1px solid var(--hair)' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '13px 13px' }}>
            <Icon name="globe" size={18} color="var(--brand)" />
            <div style={{ flex: 1, minWidth: 0 }}>
              <span className="t-sm" style={{ color: 'var(--muted)' }}>{t('Lingua', 'Language')}</span>
              {otherCardLang && (
                <div style={{ fontSize: 12, color: 'var(--ink-2)', marginTop: 2 }}>
                  {t('I messaggi ti arrivano in inglese: tocca IT per averli in italiano.', 'Your messages arrive in Italian: tap EN to get them in English.')}
                </div>
              )}
            </div>
            <div style={{ display: 'flex', gap: 4, background: 'var(--paper-2)', borderRadius: 99, padding: 3 }}>
              {['it', 'en'].map((l) => (
                <button key={l} className="press" aria-pressed={lang === l}
                  onClick={() => chooseLang(l)}
                  style={{ padding: '5px 12px', borderRadius: 99, fontSize: 12, fontWeight: 700, background: lang === l ? 'var(--brand)' : 'transparent', color: lang === l ? 'var(--brand-on)' : 'var(--muted)' }}>
                  {l.toUpperCase()}
                </button>
              ))}
            </div>
          </div>
          {!notLoaded && (
            <div style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '13px 13px', borderTop: '1px solid var(--hair)' }}>
              <Icon name="whatsapp" size={18} color="#3F9D58" />
              <span className="t-sm" style={{ color: 'var(--muted)', flex: 1 }}>{t('Promemoria WhatsApp', 'WhatsApp reminders')}</span>
              {me
                ? <Toggle on={waOn} label={t('Promemoria WhatsApp', 'WhatsApp reminders')} onChange={(v) => saveMe({ whatsapp_reminders: v }, () => fireToast({ msg: v ? t('Promemoria WhatsApp attivi', 'WhatsApp reminders on') : t('Promemoria WhatsApp disattivati', 'WhatsApp reminders off'), icon: 'check' }))} />
                : <span className="skel" style={{ height: 28, width: 46, borderRadius: 99, display: 'inline-block' }} />}
            </div>
          )}
          {typeof me?.marketing_consent === 'boolean' && (
            <div style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '13px 13px', borderTop: '1px solid var(--hair)' }}>
              <Icon name="gift" size={18} color="var(--brand)" />
              <span className="t-sm" style={{ color: 'var(--muted)', flex: 1 }}>{t('Offerte e promozioni', 'Offers and promotions')}</span>
              <Toggle on={me.marketing_consent} label={t('Offerte e promozioni', 'Offers and promotions')} onChange={setConsent} />
            </div>
          )}
        </div>

        {/* privacy e consensi: moduli firmati e da firmare, canali, salute (se il salone l'ha accesa) */}
        {consentsEntryVisible(consentsApp.data) && (
          <button className="press card" onClick={() => setConsentsOpen(true)}
            style={{ width: '100%', textAlign: 'left', display: 'flex', alignItems: 'center', gap: 12, padding: '13px 13px', marginBottom: 20, boxShadow: 'none', border: '1px solid var(--hair)' }}>
            <Icon name="lock" size={18} color="var(--brand)" />
            <span className="t-sm" style={{ color: 'var(--muted)', flex: 1 }}>{t('Privacy e consensi', 'Privacy & consents')}</span>
            <Icon name="chevR" size={16} color="var(--muted)" />
          </button>
        )}

        {/* uscita: prima la home, poi il logout (vedi logout in ctx.jsx, 16-09) */}
        <button className="press"
          onClick={() => logout()}
          style={{ width: '100%', textAlign: 'center', padding: 13, borderRadius: 'var(--r-pill)', color: 'var(--muted)', fontWeight: 600, fontSize: 14 }}>
          {t('Esci', 'Log out')}
        </button>
      </div>
    </div>
  );
}
