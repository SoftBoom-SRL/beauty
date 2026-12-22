// Popup: un semaforo e, se manca qualcosa, il solo passo da fare adesso.

const $ = (id) => document.getElementById(id);
let showLogin = false;

function light(tone, title, text) {
  $('lightDot').className = `big-dot ${tone}`;
  $('lightTitle').textContent = title;
  $('lightText').textContent = text || '';
}

function message(text, bad = false) {
  $('msg').textContent = text || '';
  $('msg').className = `small ${bad ? 'bad' : 'muted'}`;
}

function describe(s) {
  if (!s.paired) return ['grey', 'Da collegare', 'Collega il plugin al portale YouRang del salone.'];
  if (s.portal !== 'connected') {
    return ['red', 'Portale non raggiungibile', s.portalError || 'Controlla la connessione a internet: riprovo da solo.'];
  }
  if (s.treatwell === 'wrong_venue') return ['red', 'Login del gestionale di un altro salone', s.treatwellError || 'Accedi con l\'utente del gestionale di questo salone.'];
  if (s.treatwell === 'bad_credentials') return ['red', 'Credenziali del gestionale sbagliate', s.loginProblem || 'Reinserisci email e password del gestionale.'];
  if (s.treatwell === 'no_login') {
    return ['yellow', 'Serve il login al gestionale', s.hasCredentials ? `${s.treatwellError.replace(/\.$/, '')}. Riprovo da solo.` : 'Inserisci email e password del gestionale.'];
  }
  if (s.realtime !== 'on') return ['yellow', 'Collegamento al gestionale in corso…', 'Tieni aperta la scheda del gestionale (la apro io se manca).'];
  return ['green', 'Tutto funziona', 'L\'agenda di YouRang e quella del gestionale sono allineate. Lascia Chrome aperto.'];
}

async function refresh() {
  const s = await chrome.runtime.sendMessage({ type: 'ui:status' });
  const [tone, title, text] = describe(s);
  light(tone, title, text);
  $('version').textContent = `versione ${s.version}`;
  const needLogin = s.paired && (showLogin || ['bad_credentials', 'wrong_venue'].includes(s.treatwell) || (s.treatwell === 'no_login' && !s.hasCredentials));
  $('stepPair').hidden = s.paired;
  $('stepLogin').hidden = !needLogin;
  $('loginTitle').textContent = s.hasCredentials ? 'Accedi al gestionale' : '2 · Accedi al gestionale';
  if (needLogin && !$('email').value) $('email').value = s.twEmail || '';
  $('details').hidden = !s.paired;
  $('salon').textContent = s.salonName ? `Salone: ${s.salonName}` : '';
  $('who').textContent = s.treatwellUser ? `Gestionale: ${s.treatwellUser}` : '';
  $('log').replaceChildren(...s.activity.slice(0, 12).map((a) => {
    const tr = document.createElement('tr');
    const when = new Date(a.at).toLocaleTimeString('it-IT', { hour: '2-digit', minute: '2-digit' });
    for (const v of [when, a.what, a.ok === false ? `errore: ${a.detail}` : (a.detail || 'ok')]) {
      const td = document.createElement('td');
      td.textContent = v;
      tr.append(td);
    }
    if (a.ok === false) tr.className = 'bad';
    return tr;
  }));
  $('empty').hidden = s.activity.length > 0;
}

async function run(button, fn) {
  button.disabled = true;
  message('');
  try {
    const r = await fn();
    if (r && r.ok === false) message(r.error || 'Non riuscito', true);
  } catch (e) {
    message(e.message, true);
  } finally {
    button.disabled = false;
    refresh();
  }
}

$('pairBtn').onclick = () => run($('pairBtn'), async () => {
  const code = $('code').value.replace(/\D/g, '');
  if (code.length !== 6) return { ok: false, error: 'Il codice ha 6 cifre' };
  const r = await chrome.runtime.sendMessage({ type: 'ui:pair', code });
  if (r.ok) message(`Collegato a ${r.salonName}`);
  return r;
});

$('loginBtn').onclick = () => run($('loginBtn'), async () => {
  const email = $('email').value.trim();
  const password = $('password').value;
  if (!email || !password) return { ok: false, error: 'Inserisci email e password' };
  const r = await chrome.runtime.sendMessage({ type: 'ui:login', email, password });
  if (r.ok) {
    $('password').value = '';
    showLogin = false;
    message(`Accesso fatto come ${r.email}`);
  }
  return r;
});

$('openTw').onclick = () => run($('openTw'), () => chrome.runtime.sendMessage({ type: 'ui:openTreatwell' }));
$('retry').onclick = () => run($('retry'), () => chrome.runtime.sendMessage({ type: 'ui:retry' }));
$('changeLogin').onclick = () => { showLogin = true; refresh(); };
$('options').onclick = (e) => { e.preventDefault(); chrome.runtime.openOptionsPage(); };

refresh();
setInterval(refresh, 2000);
