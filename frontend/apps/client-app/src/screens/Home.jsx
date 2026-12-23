// Home.jsx — branded home: cover, greeting, next-appointment card with
// status/deposit chips + actions, empty-state variant, salon footer.
// Data: GET /api/agenda/client/appointments → upcoming[0]; gli orari in fondo
// con le sedi prenotabili (GET /api/agenda/public/locations, lib/hours.js).
import React from 'react';
import { Icon, fmtEur, fmtDur, fmtTime, statusMeta, depositMeta, toastApiError } from '@youty/shared';
import { useApp } from '../ctx.jsx';
import { headFont, headWeight } from '../theme.js';
import { Meta } from '../components/Meta.jsx';
import { DepositDue } from '../components/DepositDue.jsx';
import { NotLoaded } from '../components/NotLoaded.jsx';
import { useClientAppointments } from '../hooks/useClientAppointments.js';
import { useSettling } from '../hooks/useSettling.js';
import { apptMinutes, apptPlaceLabel, apptServiceNames } from '../lib/appointments.js';
import { relLabel, fmtDayMed } from '../lib/dates.js';
import { mapsUrl, downloadIcs } from '../lib/links.js';
import { useShop } from '../hooks/useShop.js';
import { useHomeLocations } from '../hooks/useHomeLocations.js';
import { homeHours } from '../lib/hours.js';

/* La copertina della Home, col monogramma e il logo del salone. Accesso e
 * modulo contatti hanno un'altra testata, più bassa: BrandHero. */
function Cover({ brand, t }) {
  return (
    <div style={{ minHeight: 190, background: 'var(--brand)', position: 'relative', overflow: 'hidden', display: 'flex', alignItems: 'flex-end' }}>
      <div style={{ position: 'absolute', inset: 0, opacity: 0.13, background: 'radial-gradient(circle at 78% 22%, var(--brand-on) 0 1.5px, transparent 1.6px) 0 0/22px 22px' }} />
      <div style={{ position: 'absolute', top: 'calc(var(--safe-top) - 10px)', right: 18, fontFamily: 'var(--serif)', fontSize: 46, color: 'var(--brand-on)', opacity: 0.18, fontStyle: 'italic' }}>{brand.name.charAt(0)}</div>
      <div style={{ position: 'relative', padding: 'calc(var(--safe-top) + 16px) 22px 20px' }}>
        <div style={{ width: 56, height: 56, borderRadius: 99, background: 'var(--brand-on)', display: 'grid', placeItems: 'center', overflow: 'hidden', marginBottom: 12, boxShadow: '0 4px 14px rgba(0,0,0,0.18)' }}>
          {brand.logo
            ? <img src={brand.logo} alt="" style={{ width: '100%', height: '100%', objectFit: 'cover' }} />
            : <span style={{ fontFamily: 'var(--serif)', fontSize: 26, fontStyle: 'italic', color: 'var(--brand)', lineHeight: 1 }}>{brand.name.charAt(0)}</span>}
        </div>
        <div style={{ fontFamily: headFont(brand), fontSize: 30, fontWeight: headWeight(brand), color: 'var(--brand-on)', letterSpacing: brand.type === 'serif' ? '0' : '-0.02em', lineHeight: 1 }}>{brand.name}</div>
        <div style={{ color: 'var(--brand-on)', opacity: 0.72, fontSize: 13, fontWeight: 600, marginTop: 6, letterSpacing: '0.04em' }}>{t('La tua area personale', 'Your personal area')}</div>
      </div>
    </div>
  );
}

/* La voce del negozio online: c'è solo se il salone l'ha aperto (useShop dà
 * null per un negozio chiuso, e allora niente, nemmeno lo spazio). Senza hook:
 * `shop` lo legge lo schermo. */
function ShopCard({ shop, t, setView }) {
  if (!shop) return null;
  return (
    <button className="press card" onClick={() => setView('negozio')}
      style={{ width: '100%', textAlign: 'left', display: 'flex', alignItems: 'center', gap: 14, padding: 16, marginBottom: 18 }}>
      <div style={{ width: 44, height: 44, borderRadius: 13, background: 'var(--brand-tint)', display: 'grid', placeItems: 'center', flexShrink: 0 }}>
        <Icon name="tag" size={22} color="var(--brand-ink)" />
      </div>
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ fontWeight: 700, fontSize: 16 }}>{t('Negozio', 'Shop')}</div>
        <div className="t-sm" style={{ color: 'var(--muted)', marginTop: 2 }}>
          {shop.shipping_enabled
            ? t('I prodotti del salone, ritiro in salone o a casa tua', 'Salon products, pickup or delivered to you')
            : t('I prodotti del salone, da ritirare in salone', 'Salon products, to pick up at the salon')}
        </div>
      </div>
      <Icon name="chevR" size={20} color="var(--muted-2)" />
    </button>
  );
}

/* `hours`: le righe degli orari (lib/hours.js, homeHours): senza orari per
 * sede è il testo del salone, come sempre; con orari per sede quelli della
 * sede della prossima visita, o di ogni sede col suo nome. */
function SalonFooter({ brand, hours, t }) {
  return (
    <div style={{ marginTop: 22, paddingTop: 22, borderTop: '1px solid var(--hair)', textAlign: 'center' }}>
      <div style={{ fontFamily: headFont(brand), fontSize: 20, fontWeight: headWeight(brand) }}>{brand.name}</div>
      <div className="t-sm" style={{ color: 'var(--muted)', marginTop: 6 }}>{t('Prenotazioni online e promemoria WhatsApp', 'Online booking and WhatsApp reminders')}</div>
      {brand.address && <div className="t-sm" style={{ color: 'var(--muted)', marginTop: 4 }}>{brand.address}</div>}
      {hours.map((h, i) => (
        <div key={h.name ?? i} className="t-sm" style={{ color: 'var(--muted)', marginTop: 4, whiteSpace: 'pre-line' }}>
          {h.name && <b style={{ color: 'var(--ink-2)' }}>{h.name}: </b>}{h.text}
        </div>
      ))}
      <div style={{ display: 'flex', gap: 14, justifyContent: 'center', marginTop: 12 }}>
        <a href={mapsUrl(brand)} target="_blank" rel="noopener noreferrer" title={t('Indicazioni', 'Directions')}
          style={{ width: 40, height: 40, borderRadius: 99, background: 'var(--brand-tint)', display: 'grid', placeItems: 'center', textDecoration: 'none' }}>
          <Icon name="mapPin" size={18} color="var(--brand-ink)" />
        </a>
        {brand.phone && (
          <a href={`tel:${brand.phone}`} title={t('Chiama', 'Call')}
            style={{ width: 40, height: 40, borderRadius: 99, background: 'var(--brand-tint)', display: 'grid', placeItems: 'center', textDecoration: 'none' }}>
            <Icon name="phone" size={18} color="var(--brand-ink)" />
          </a>
        )}
      </div>
    </div>
  );
}

export default function Home() {
  const { session, setView, brand, t, lang } = useApp();
  const shop = useShop();
  const locations = useHomeLocations();

  /* ---- HOME ANONIMA ---- */
  if (!session) {
    return (
      <div style={{ paddingBottom: 40, position: 'relative' }}>
        <Cover brand={brand} t={t} />
        <div style={{ padding: '20px 22px 0' }} className="stagger">
          <div style={{ fontFamily: headFont(brand), fontSize: 24, fontWeight: headWeight(brand), lineHeight: 1.15, marginBottom: 8 }}>
            {t('Prenota il tuo appuntamento', 'Book your appointment')}
          </div>
          <div className="t-sm" style={{ color: 'var(--muted)', marginBottom: 18, maxWidth: 300 }}>
            {t(`Scegli il servizio e l'orario da ${brand.name}. Ti bastano un minuto e il tuo numero.`,
               `Pick a service and time at ${brand.name}. It only takes a minute and your phone number.`)}
          </div>
          <button className="btn btn--brand btn--block press" style={{ marginBottom: 18, height: 54 }} onClick={() => setView('prenota')}>
            <Icon name="plus" size={18} color="var(--brand-on)" />{t('Prenota ora', 'Book now')}
          </button>
          <ShopCard shop={shop} t={t} setView={setView} />
          <SalonFooter brand={brand} hours={homeHours({ salonText: brand.openingHours, locations, lang, t })} t={t} />
        </div>
      </div>
    );
  }

  /* ---- HOME LOGGATA ---- */
  return <HomeLogged />;
}

function HomeLogged() {
  const { t, lang, brand, client, setView, viewParams, fireToast } = useApp();
  const { data, error, reload } = useClientAppointments();
  const shop = useShop();
  const locations = useHomeLocations();
  React.useEffect(() => { if (error) toastApiError(error, fireToast, t); }, [error]); // eslint-disable-line react-hooks/exhaustive-deps

  const next = data?.upcoming?.[0] || null;
  const loading = !data && !error;
  const sm = next && statusMeta(next.status, t);
  const dm = next && depositMeta(next.deposit_status, t);
  const depAmt = next ? Number(next.deposit_amount || 0) : 0;
  const justPaid = next?.id === viewParams?.paid && next?.deposit_status === 'required';
  useSettling(justPaid, data, reload);

  return (
    <div style={{ paddingBottom: 40, position: 'relative' }}>
      <Cover brand={brand} t={t} />
      <div style={{ padding: '20px 22px 0' }} className="stagger">

        {/* greeting */}
        <div style={{ fontFamily: headFont(brand), fontSize: 26, fontWeight: headWeight(brand), lineHeight: 1.1, marginBottom: 16 }}>
          {t('Ciao', 'Hi')} {client?.first_name || ''} 👋
        </div>

        {loading ? (
          <div className="skel" style={{ height: 220, borderRadius: 'var(--r-md)', marginBottom: 18 }} />
        ) : !data ? (
          <NotLoaded what={t('i tuoi appuntamenti', 'your bookings')} onRetry={reload} t={t} style={{ marginBottom: 18 }} />
        ) : next ? (
          <React.Fragment>
            <div className="t-meta" style={{ color: 'var(--brand-ink)', marginBottom: 12 }}>{t('Il tuo prossimo appuntamento', 'Your next appointment')}</div>
            <div className="card" style={{ padding: 18, marginBottom: 18 }}>
              {/* status + deposit chips */}
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginBottom: 14 }}>
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, padding: '6px 12px', borderRadius: 99, background: sm.tint, color: sm.color, fontWeight: 700, fontSize: 12.5 }}>
                  <Icon name={sm.icon} size={14} color={sm.color} stroke={2.4} />{sm.label}
                </span>
                {dm && (
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, padding: '6px 12px', borderRadius: 99, background: 'var(--brand-tint)', color: dm.color, fontWeight: 700, fontSize: 12.5 }}>
                    <span style={{ width: 7, height: 7, borderRadius: 99, background: dm.dot }} />
                    {dm.label}{depAmt > 0 ? ' · ' + fmtEur(depAmt, lang) : ''}
                  </span>
                )}
              </div>
              {/* relative time — in evidenza */}
              <div style={{ fontFamily: headFont(brand), fontSize: 30, fontWeight: headWeight(brand), color: 'var(--brand-ink)', lineHeight: 1.05, marginBottom: 14 }}>
                {relLabel(next.start, lang, t)}
              </div>
              {/* details */}
              <div style={{ fontFamily: 'var(--sans)', fontSize: 17, fontWeight: 700, lineHeight: 1.2 }}>{apptServiceNames(next, lang)}</div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px 16px', marginTop: 12 }}>
                <Meta icon="calendar" text={fmtDayMed(next.start, lang)} />
                <Meta icon="clock" text={fmtTime(next.start) + ' · ' + fmtDur(apptMinutes(next))} />
                {next.operator?.name && <Meta icon="user" text={next.operator.name} />}
                {/* la sede: c'è solo con più sedi prenotabili (`location` del server) */}
                {apptPlaceLabel(next) && <Meta icon="mapPin" text={apptPlaceLabel(next)} />}
              </div>
              {/* caparra da versare: l'orario resta bloccato solo fino alla scadenza */}
              <DepositDue appt={next} t={t} lang={lang} fireToast={fireToast} onStale={reload} justPaid={justPaid} />
              {/* primary card action — Sposta */}
              <button className="press" onClick={() => setView('sposta', { appt: next })}
                style={{ width: '100%', minHeight: 50, marginTop: 18, borderRadius: 'var(--r-pill)', display: 'inline-flex', alignItems: 'center', justifyContent: 'center', gap: 8, background: 'transparent', border: '1.5px solid var(--brand)', color: 'var(--brand-ink)', fontWeight: 700, fontSize: 15 }}>
                <Icon name="calendar" size={17} color="var(--brand-ink)" />{t('Sposta appuntamento', 'Reschedule')}
              </button>
              {/* quick icon actions */}
              <div style={{ display: 'flex', gap: 10, marginTop: 10 }}>
                <button className="press" onClick={() => { downloadIcs(next, brand.name, lang); fireToast({ msg: t('Evento aggiunto al calendario', 'Calendar event downloaded'), icon: 'check' }); }}
                  style={{ flex: 1, display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 6, padding: '12px 8px', borderRadius: 'var(--r-md)', background: 'var(--paper-2)', color: 'var(--ink-2)' }}>
                  <Icon name="calendar" size={20} color="var(--brand-ink)" />
                  <span style={{ fontSize: 11.5, fontWeight: 600, textAlign: 'center', lineHeight: 1.2 }}>{t('Aggiungi al calendario', 'Add to calendar')}</span>
                </button>
                <a href={mapsUrl(brand, next.location)} target="_blank" rel="noopener noreferrer" className="press"
                  style={{ flex: 1, display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 6, padding: '12px 8px', borderRadius: 'var(--r-md)', background: 'var(--paper-2)', color: 'var(--ink-2)', textDecoration: 'none' }}>
                  <Icon name="mapPin" size={20} color="var(--brand-ink)" />
                  <span style={{ fontSize: 11.5, fontWeight: 600, textAlign: 'center', lineHeight: 1.2 }}>{t('Indicazioni', 'Directions')}</span>
                </a>
              </div>
              {/* cancel — discreet text link + policy note */}
              <div style={{ textAlign: 'center', marginTop: 16, paddingTop: 14, borderTop: '1px solid var(--hair)' }}>
                <button className="press" onClick={() => setView('annulla', { appt: next })}
                  style={{ fontSize: 13, fontWeight: 600, color: 'var(--muted)', textDecoration: 'underline', textUnderlineOffset: 3 }}>
                  {t('Annulla appuntamento', 'Cancel appointment')}
                </button>
                {/* La soglia è un'impostazione del salone, non un 24 scritto qui:
                  * chi l'aveva alzata a 48 leggeva in app una promessa che la
                  * cassa poi smentiva. Vedi `brand.cancelMinHours`. */}
                <div className="t-sm" style={{ color: 'var(--muted-2)', marginTop: 6 }}>
                  {t(`Sposti o annulli gratuitamente fino a ${brand.cancelMinHours}h prima.`,
                    `Reschedule or cancel free of charge up to ${brand.cancelMinHours}h before.`)}
                </div>
              </div>
            </div>
          </React.Fragment>
        ) : (
          /* STATO VUOTO — invito a prenotare */
          <div className="card" style={{ padding: 24, marginBottom: 18, textAlign: 'center' }}>
            <div style={{ width: 64, height: 64, borderRadius: 20, background: 'var(--brand-tint)', display: 'grid', placeItems: 'center', margin: '0 auto 14px' }}>
              <Icon name="calendar" size={30} color="var(--brand-ink)" />
            </div>
            <div style={{ fontFamily: headFont(brand), fontSize: 22, fontWeight: headWeight(brand), color: 'var(--brand-ink)', lineHeight: 1.15 }}>
              {t('Prenota il tuo prossimo appuntamento', 'Book your next appointment')}
            </div>
            <div className="t-sm" style={{ color: 'var(--muted)', marginTop: 8, maxWidth: 260, marginInline: 'auto' }}>
              {t(`Non hai appuntamenti in programma da ${brand.name}.`, `You have no upcoming appointments at ${brand.name}.`)}
            </div>
          </div>
        )}

        {/* UNICA CTA primaria piena */}
        <button className="btn btn--brand btn--block press" style={{ marginBottom: 18, height: 54 }} onClick={() => setView('prenota')}>
          <Icon name="plus" size={18} color="var(--brand-on)" />{next ? t('Prenota un appuntamento', 'Book an appointment') : t('Prenota ora', 'Book now')}
        </button>

        <ShopCard shop={shop} t={t} setView={setView} />
        <SalonFooter brand={brand} t={t}
          hours={homeHours({ salonText: brand.openingHours, locations, visitLocationId: next?.location?.id ?? null, lang, t })} />
      </div>
    </div>
  );
}
