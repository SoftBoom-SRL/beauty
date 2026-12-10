// Cifratura della password di Treatwell. La chiave AES-GCM nasce nel browser
// come "non estraibile" e sta nell'IndexedDB del plugin: il codice la può usare
// ma non leggere, e la password non finisce mai in chiaro sul disco.

const DB = 'yourang-treatwell';
const STORE = 'keys';
const KEY_ID = 'credentials';

function openDb() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB, 1);
    req.onupgradeneeded = () => req.result.createObjectStore(STORE);
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

function idb(db, mode, fn) {
  return new Promise((resolve, reject) => {
    const tx = db.transaction(STORE, mode);
    const req = fn(tx.objectStore(STORE));
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

async function key() {
  const db = await openDb();
  let k = await idb(db, 'readonly', (s) => s.get(KEY_ID));
  if (!k) {
    k = await crypto.subtle.generateKey({ name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt']);
    await idb(db, 'readwrite', (s) => s.put(k, KEY_ID));
  }
  db.close();
  return k;
}

const toB64 = (buf) => btoa(String.fromCharCode(...new Uint8Array(buf)));
const fromB64 = (s) => Uint8Array.from(atob(s), (c) => c.charCodeAt(0));

export async function seal(text) {
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = await crypto.subtle.encrypt({ name: 'AES-GCM', iv }, await key(), new TextEncoder().encode(text));
  return `${toB64(iv)}.${toB64(ct)}`;
}

export async function unseal(sealed) {
  if (!sealed) return '';
  const [iv, ct] = sealed.split('.');
  const plain = await crypto.subtle.decrypt({ name: 'AES-GCM', iv: fromB64(iv) }, await key(), fromB64(ct));
  return new TextDecoder().decode(plain);
}
