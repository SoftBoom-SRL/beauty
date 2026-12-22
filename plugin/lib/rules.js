// Regole pure, condivise dallo script nella scheda di Treatwell (script classico:
// le espone su globalThis.TWRules) e dai test. Nessun accesso a Chrome né alla rete.
//
// I recinti che il portale NON può allargare con la configurazione: solo i
// metodi HTTP dell'agenda e solo percorsi dentro /venues/<venue del login>.

(function (root) {
  const METHODS = ['GET', 'POST', 'PUT', 'DELETE'];

  function escape(s) {
    return String(s).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  }

  /** La chiamata è consentita? `calls` = [[metodo, regex con {venue}], …] dalla configurazione. */
  function allowed(method, path, venue, calls) {
    method = String(method || '').toUpperCase();
    if (!METHODS.includes(method) || !venue) return false;
    path = String(path || '');
    // Recinto fisso: dentro la venue del login, e solo pezzi semplici (niente «..», nemmeno scritto in altri modi).
    if (!/^(\/[\w-]+(\.[\w-]+)*)+$/.test(path)) return false;
    if (!(path === `/venues/${venue}.json` || path.startsWith(`/venues/${venue}/`))) return false;
    return (calls || []).some(([m, pattern]) => {
      if (String(m).toUpperCase() !== method) return false;
      try {
        return new RegExp(String(pattern).split('{venue}').join(escape(venue))).test(path);
      } catch {
        return false;
      }
    });
  }

  /** Valore a un percorso puntato («data.auth_token») in un oggetto. */
  function pick(obj, dotted) {
    return String(dotted || '').split('.').filter(Boolean).reduce((o, k) => (o == null ? undefined : o[k]), obj);
  }

  /** Sostituisce {chiave} nei valori stringa di una struttura (corpo del login, id del client MQTT). */
  function fill(template, values) {
    if (typeof template === 'string') return template.replace(/\{(\w+)\}/g, (m, k) => (k in values ? String(values[k]) : m));
    if (Array.isArray(template)) return template.map((x) => fill(x, values));
    if (template && typeof template === 'object') return Object.fromEntries(Object.entries(template).map(([k, v]) => [k, fill(v, values)]));
    return template;
  }

  /** Un 401 è un logout, salvo il testo che la configurazione indica (synch.json «too long»). */
  function isLogout(status, data, notLogoutText) {
    if (status !== 401) return false;
    const text = JSON.stringify(data ?? '').toLowerCase();
    return !(notLogoutText && text.includes(String(notLogoutText).toLowerCase()));
  }

  root.TWRules = { allowed, pick, fill, isLogout };
})(globalThis);
