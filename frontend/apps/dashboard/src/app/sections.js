// app/sections.js — come si chiamano le sezioni e le loro linguette: un elenco solo
// per la barra laterale, il titolo in alto e la testata delle pagine. Erano elenchi
// scritti a mano in ognuna, e si erano allontanati: nel Negozio online il titolo
// diceva «Agenda», e nel menu di Promozioni mancava «Exclusive Card» (10-12 e 10-13
// della revisione del 22/12/2026).

const SECTIONS = {
  agenda: { title: ['Agenda', 'Agenda'] },
  pos: {
    title: ['Punto Vendita', 'Point of Sale'],
    tabs: { products: ['Prodotti', 'Products'], register: ['Cassa', 'Register'], history: ['Storico', 'History'], notes: ['Note vendite', 'Sales notes'] },
  },
  clienti: { title: ['Clienti', 'Clients'] },
  insight: { title: ['Analisi dati', 'Insights'] },
  automazioni: { title: ['Automazioni', 'Automations'] },
  servizi: { title: ['Servizi', 'Services'], tabs: { servizi: ['Servizi', 'Services'], pacchetti: ['Pacchetti', 'Packages'] } },
  magazzino: {
    title: ['Magazzino', 'Inventory'],
    tabs: { prodotti: ['Prodotti', 'Products'], ordini: ['Ordini', 'Orders'], fornitori: ['Fornitori', 'Suppliers'], storico: ['Storico', 'History'] },
  },
  fedelta: {
    title: ['Promozioni', 'Promotions'],
    tabs: { coupon: ['Coupon', 'Coupons'], fedelta: ['Fedeltà', 'Loyalty'], gift: ['Gift card', 'Gift cards'], exclusive: ['Exclusive Card', 'Exclusive Card'] },
  },
  comunicazioni: { title: ['Comunicazioni', 'Communications'] },
  staff: { title: ['Staff', 'Staff'] },
  impostazioni: { title: ['Impostazioni', 'Settings'] },
  negozio: {
    title: ['Negozio online', 'Online shop'],
    tabs: { ordini: ['Ordini', 'Orders'], vetrina: ['Vetrina', 'Showcase'], impostazioni: ['Impostazioni', 'Settings'] },
  },
  profile: { title: ['Profilo titolare', 'Owner profile'] },
};

/** Il nome della sezione. */
export const sectionTitle = (id, t) => t(...(SECTIONS[id] || SECTIONS.agenda).title);

/** Le sue linguette, [[chiave, etichetta], …] (la chiave è `subTab`); [] se non ne ha. */
export const sectionTabs = (id, t) => Object.entries(SECTIONS[id]?.tabs || {}).map(([key, label]) => [key, t(...label)]);
