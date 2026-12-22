// Il plugin intero, in un Chrome finto (vedi fake-chrome.mjs): che cosa succede quando la
// scheda del gestionale si ricarica o si chiude, quando il login scade, quando la rete cade.

import { test } from 'node:test';
import assert from 'node:assert/strict';
import { OTHER_SALON, OTHER_VENUE, RECEPTION, SAVED_LOGIN, world } from './fake-chrome.mjs';

const allGreen = async (w) => {
  const { portal, treatwell, realtime } = await w.popup('ui:status');
  assert.deepEqual({ portal, treatwell, realtime, badge: w.badge }, { portal: 'connected', treatwell: 'ok', realtime: 'on', badge: '' });
  assert.equal(w.software.channels.size, 1);
  assert.equal(w.portal.loggedIn, true);
};

/** Una novità del gestionale arriva al portale, una volta sola. */
const newsGetThrough = async (w) => {
  const text = `novità ${w.portal.news.length}`;
  const before = w.portal.news.length;
  w.software.publish(text);
  await w.wait(1);
  assert.deepEqual(w.portal.news.slice(before), [text]);
};

/** La risposta a una chiamata del portale, che non ci mette più di un secondo. */
const answer = async (w, ...call) => {
  const result = w.portal.call(...call);
  await w.wait(1);
  return result;
};

test('acceso, il plugin apre la scheda del gestionale e ascolta il canale in tempo reale', async (t) => {
  const w = await world(t);
  await allGreen(w);
  await newsGetThrough(w);
  assert.equal(w.openTabs.length, 1);
  assert.equal(w.openTabs[0].pinned, true);
  assert.equal((await answer(w, 'GET', '/customers.json')).status, 200);
});

test('una scheda aperta da prima di installare il plugin riceve lo script e funziona', async (t) => {
  const w = await world(t, { before: async (x) => { x.open({ scripts: false }); await x.wait(1); } });
  await allGreen(w);
  assert.equal(w.openTabs.length, 1);
});

test('una scheda sospesa da Chrome si ricarica', async (t) => {
  const w = await world(t);
  w.discard(w.openTabs[0]);
  await w.wait(35);
  await allGreen(w);
  assert.equal(w.openTabs.length, 1);
});

test('dopo un aggiornamento del plugin gli script di prima si spengono da soli', async (t) => {
  const w = await world(t);
  w.orphan(w.openTabs[0]);
  await w.wait(35);
  await newsGetThrough(w);
  await w.wait(60);
  await allGreen(w);
});

test('ricaricata la scheda, il canale riparte e il portale rilegge le novità', async (t) => {
  const w = await world(t);
  const told = w.portal.logins.length;
  w.load(w.openTabs[0]);
  assert.equal(w.software.channels.size, 0);
  await w.wait(5);
  await allGreen(w);
  assert.ok(w.portal.logins.length > told, 'il portale non sa che c’è un buco da rileggere');
  await newsGetThrough(w);
});

test('caduto e tornato da solo il canale, il portale rilegge le novità', async (t) => {
  const w = await world(t);
  const told = w.portal.logins.length;
  [...w.software.channels][0].drop();
  await w.wait(0.1);
  assert.equal(w.badge, '!');
  await w.wait(3);
  await allGreen(w);
  assert.equal(w.portal.logins.length, told + 1);
});

test('un tentativo del canale fallito tardi non disturba quello che è riuscito dopo', async (t) => {
  const w = await world(t);
  await w.wait(22);
  w.software.channelOnline = false;
  [...w.software.channels][0].drop();
  await w.wait(2.5);   // ci riprova la scheda, e nessuno le risponde
  w.software.channelOnline = true;
  await w.wait(3);     // ci riprova il plugin, e riesce
  await allGreen(w);
  const [channel] = w.software.channels;
  w.software.channelOnline = false;
  await w.wait(45);    // scade il primo tentativo
  await allGreen(w);
  assert.ok(w.software.channels.has(channel));
});

test('chiusa la scheda, il semaforo lo dice subito e la scheda si riapre da sola', async (t) => {
  const w = await world(t);
  w.close(w.openTabs[0]);
  await w.wait(1);
  assert.equal(w.badge, '!');
  await w.wait(35);
  await allGreen(w);
  assert.equal(w.openTabs.length, 1);
  await newsGetThrough(w);
});

test('con due schede del gestionale il canale resta uno, senza rincorrersi', async (t) => {
  const w = await world(t);
  w.open();
  w.tabs.reverse();   // la reception l'ha messa davanti
  await w.wait(24);
  // Cade proprio prima del controllo: il plugin lo riaccende nella scheda davanti, e
  // intanto l'altra ci riprova da sola.
  [...w.software.channels][0].drop();
  await w.wait(60);
  await allGreen(w);
  await newsGetThrough(w);
  const opened = w.software.opened;
  await w.wait(180);
  assert.equal(w.software.opened, opened);
});

test('una seconda scheda ferma non impedisce al canale di ripartire', async (t) => {
  const w = await world(t);
  const other = w.open();
  await w.wait(1);
  other.page.frozen = true;
  w.load(w.openTabs[0]);
  await w.wait(20);
  await allGreen(w);
});

test('scollegato dal popup, il canale resta spento', async (t) => {
  const w = await world(t);
  await w.popup('ui:unpair');
  await w.wait(60);
  assert.equal(w.software.channels.size, 0);
  assert.equal(w.awake, false);
});

test('scollegato mentre il canale sta partendo, resta spento lo stesso', async (t) => {
  const w = await world(t);
  w.software.seconds = 2;
  w.load(w.openTabs[0]);
  await w.wait(1);   // la pagina c'è, e sta ancora leggendo dove ci si collega
  await w.popup('ui:unpair');
  await w.wait(60);
  assert.equal(w.software.channels.size, 0);
});

test('caduta la rete, lo si dice a parole; tornata, riparte tutto', async (t) => {
  const w = await world(t);
  w.software.online = false;
  [...w.software.channels][0].drop();
  const { error, code } = await answer(w, 'GET', '/customers.json');
  assert.deepEqual([error, code], ['Il gestionale non risponde (Failed to fetch)', 'CONTENT_ERROR']);
  await w.wait(120);
  w.software.online = true;
  await w.wait(65);
  await allGreen(w);
  await newsGetThrough(w);
});

test('scaduta la sessione della reception, il portale lo sa subito; quando rientra riparte da solo', async (t) => {
  const w = await world(t);
  w.software.expire();
  assert.equal((await answer(w, 'GET', '/customers.json')).code, 'NOT_LOGGED_IN');
  assert.equal(w.portal.loggedIn, false);
  assert.equal((await w.popup('ui:status')).treatwell, 'no_login');

  // Senza dire ogni mezzo minuto che è rientrato: la pagina si crede ancora dentro.
  const told = w.portal.logins.length;
  await w.wait(180);
  assert.equal(w.portal.logins.length, told);
  const { activity } = await w.popup('ui:status');
  assert.equal(activity.filter((a) => a.ok === false).length, 1);
  w.portal.socket.drop();
  await w.wait(10);
  assert.deepEqual(w.portal.logins.slice(told), [false]);

  w.software.signIn();
  await w.wait(35);
  await allGreen(w);
});

test('con le credenziali salvate il login si rifà da solo', async (t) => {
  const w = await world(t, { signedIn: false, settings: SAVED_LOGIN });
  await allGreen(w);
  assert.equal(w.software.count('POST /sessions.json'), 1);
  w.software.expire();
  const answers = [w.portal.call('GET', '/customers.json'), w.portal.call('GET', '/staff_members.json')];
  await w.wait(3);
  assert.deepEqual(answers.map((r) => r.status), [200, 200]);
  assert.equal(w.software.count('POST /sessions.json'), 2);
  assert.equal(w.portal.loggedIn, true);
});

test('credenziali rifiutate: il portale lo sa, non si insiste, e un login nuovo rimette in moto tutto', async (t) => {
  const w = await world(t, { signedIn: false, settings: SAVED_LOGIN });
  w.software.users[RECEPTION].password = 'cambiata';
  w.software.expire();
  assert.equal((await answer(w, 'GET', '/customers.json')).code, 'BAD_CREDENTIALS');
  assert.equal(w.portal.loggedIn, false);
  const status = await w.popup('ui:status');
  assert.deepEqual([status.treatwell, status.loginProblem], ['bad_credentials', 'Email o password errate.']);
  await w.wait(300);
  assert.equal(w.software.count('POST /sessions.json'), 2);
  assert.equal(w.portal.loggedIn, false);

  const done = w.popup('ui:login', { email: RECEPTION, password: 'cambiata' });
  await w.wait(3);
  assert.equal((await done).ok, true);
  await allGreen(w);
});

test('una password salvata che non si legge più si chiede di nuovo', async (t) => {
  const w = await world(t, { signedIn: false, settings: { ...SAVED_LOGIN, twPasswordSealed: 'illeggibile' } });
  const { treatwell, treatwellError } = await w.popup('ui:status');
  assert.equal(treatwell, 'bad_credentials');
  assert.match(treatwellError, /reinseriscila/);
});

test('scaduto anche il login del canale, se ne fa uno nuovo; uno appena fatto non si rifà a ogni controllo', async (t) => {
  const w = await world(t, { signedIn: false, settings: SAVED_LOGIN });
  await w.wait(400);
  w.software.expire();
  w.load(w.openTabs[0]);
  await w.wait(65);
  await allGreen(w);
  assert.equal(w.software.count('POST /sessions.json'), 2);

  w.software.expire();
  w.load(w.openTabs[0]);
  await w.wait(120);
  assert.equal(w.software.count('POST /sessions.json'), 2);
});

test('il login di un altro salone si ferma, e riparte quando entra quello giusto', async (t) => {
  const w = await world(t, { signedIn: false, before: async (x) => x.software.signIn(OTHER_SALON) });
  const told = w.portal.logins.length;
  await w.wait(90);
  assert.equal((await w.popup('ui:status')).treatwell, 'wrong_venue');
  assert.equal(w.software.channels.size, 0);
  assert.equal(w.portal.logins.length, told);
  w.software.signIn();
  await w.wait(35);
  await allGreen(w);
});

test('se il portale cambia idea sul salone, si riprova al collegamento dopo', async (t) => {
  const w = await world(t, { signedIn: false, before: async (x) => x.software.signIn(OTHER_SALON) });
  w.portal.venue = OTHER_VENUE;
  w.portal.socket.drop();
  await w.wait(10);
  await allGreen(w);
});

test('una prenotazione interrotta dal ricaricamento della scheda non parte due volte', async (t) => {
  const w = await world(t);
  w.software.seconds = 3;
  const result = w.portal.call('POST', '/appointments.json', { appointment: {} });
  await w.wait(1);
  w.load(w.openTabs[0]);
  await w.wait(8);
  assert.equal(w.software.count('POST /venues/27405/appointments.json'), 1);
  assert.equal(result.code, 'NO_RESPONSE');
});

test('una scheda ferma non blocca il plugin per sempre', async (t) => {
  const w = await world(t);
  const [{ page }] = w.openTabs;
  page.frozen = true;
  const result = w.portal.call('GET', '/customers.json');
  await w.wait(42);
  assert.deepEqual([result.code, result.error], ['NO_RESPONSE', 'La scheda del gestionale non risponde']);
  assert.equal(w.badge, '!');
  page.frozen = false;
  await w.wait(60);
  assert.equal((await answer(w, 'GET', '/customers.json')).status, 200);
  await allGreen(w);
});

test('acceso il computer prima della rete, la pagina d’errore di Chrome si ricarica da sola', async (t) => {
  const w = await world(t, { before: async (x) => { x.software.online = false; } });
  assert.equal(w.badge, '!');
  assert.match((await w.popup('ui:status')).activity[0].detail, /^Il gestionale non si apre/);
  w.software.online = true;
  await w.wait(35);
  await allGreen(w);
  assert.equal(w.openTabs.length, 1);
});

test('con la pagina lenta a caricarsi la scheda aperta resta una', async (t) => {
  const w = await world(t, { before: async (x) => { x.loading = 20; } });
  await w.wait(60);
  assert.equal(w.openTabs.length, 1);
  await allGreen(w);
});

test('il saluto non aspetta un login lento: lo si dice quando c’è', async (t) => {
  const w = await world(t, { signedIn: false, settings: SAVED_LOGIN, before: async (x) => { x.software.seconds = 8; } });
  await w.wait(1);
  assert.deepEqual(w.portal.logins, [false]);
  await w.wait(30);
  assert.equal(w.portal.loggedIn, true);
  assert.equal(w.software.count('POST /sessions.json'), 1);
});

test('prima del saluto non parte nient’altro, nemmeno una novità', async (t) => {
  const w = await world(t);
  const [{ page }] = w.openTabs;
  const receive = page.receive.bind(page);
  page.receive = async (msg) => {   // la pagina è lenta a dire chi è entrato
    if (msg.type === 'tw:session') await new Promise((done) => { setTimeout(done, 3000); });
    return receive(msg);
  };
  w.portal.socket.drop();
  await w.wait(2);
  const { socket } = w.portal;
  const { opened } = w.software;
  w.software.publish('mentre ci si presenta');
  await w.wait(10);
  assert.equal(w.portal.socket, socket, 'il portale ha chiuso la connessione');
  await allGreen(w);
  assert.equal(w.software.opened, opened, 'il canale andava, e si è rifatto lo stesso');
});

test('ferma la scheda durante il saluto, il portale viene a sapere dopo che siamo dentro', async (t) => {
  const w = await world(t);
  const [{ page }] = w.openTabs;
  page.frozen = true;
  w.portal.socket.drop();
  await w.wait(50);
  assert.equal(w.portal.loggedIn, false);
  page.frozen = false;
  await w.wait(60);
  await allGreen(w);
});

test('se il portale tace la connessione si rifà', async (t) => {
  const w = await world(t);
  w.portal.answersPing = false;
  await w.wait(120);
  assert.ok(w.portal.sockets.length > 1);
  w.portal.answersPing = true;
  await w.wait(60);
  const { length } = w.portal.sockets;
  await w.wait(180);
  assert.equal(w.portal.sockets.length, length);
  await allGreen(w);
});

test('l’ultima parola della connessione di prima non cancella il collegamento appena fatto', async (t) => {
  const w = await world(t);
  const { socket } = w.portal;
  const done = w.popup('ui:pair', { code: '123456' });
  await w.wait(1);
  assert.equal((await done).ok, true);
  socket.onmessage({ data: JSON.stringify({ type: 'error', code: 'bad_key', message: 'Plugin non collegato' }) });
  await w.wait(5);
  assert.equal(w.local.bridgeKey, 'ytw_nuova');
  await allGreen(w);
});

test('tolto il collegamento dal portale, il plugin si ferma e lascia andare in pausa il computer', async (t) => {
  const w = await world(t);
  w.portal.socket.say({ type: 'error', code: 'bad_key', message: 'Plugin non collegato' });
  await w.wait(60);
  assert.equal((await w.popup('ui:status')).paired, false);
  assert.equal(w.software.channels.size, 0);
  assert.equal(w.awake, false);
});
