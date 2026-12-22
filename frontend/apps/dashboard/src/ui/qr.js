// qr.js — il QR di un codice corto (gift card, carta VIP): il lettore della
// cassa o la fotocamera di un telefono ne tirano fuori il codice. Prima al suo
// posto c'era un disegno che somigliava a un QR e non si leggeva (nota dell'area
// 11, revisione del 22/12/2026).
//
// Senza librerie, e solo quello che serve a quei codici: versione 1 (21×21
// quadratini), correzione M, fino a 20 fra cifre, maiuscole e « $%*+-./:». Per
// un codice fuori da questi limiti dà null, e chi lo mostra lascia il testo.

/** I quadratini per lato. */
export const QR_SIZE = 21;
const CHARS = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ $%*+-./:';
const MAX_CHARS = 20;
const DATA_BYTES = 16;
const ECC_BYTES = 10;

/* Il campo a 256 elementi del QR (polinomio 0x11d): potenze di 2 e logaritmi. */
const EXP = [];
const LOG = [];
for (let i = 0, x = 1; i < 255; i++) {
  EXP[i] = x;
  LOG[x] = i;
  x = x < 128 ? x * 2 : (x * 2) ^ 0x11d;
}
const times = (a, b) => (a && b ? EXP[(LOG[a] + LOG[b]) % 255] : 0);

/** Il testo in 16 byte: tipo, lunghezza, i caratteri a due a due, riempitivi. */
function dataBytes(text) {
  let bits = '0010' + text.length.toString(2).padStart(9, '0');
  for (let i = 0; i < text.length; i += 2) {
    const first = CHARS.indexOf(text[i]);
    bits += i + 1 < text.length
      ? (first * CHARS.length + CHARS.indexOf(text[i + 1])).toString(2).padStart(11, '0')
      : first.toString(2).padStart(6, '0');
  }
  bits += '0000'.slice(0, DATA_BYTES * 8 - bits.length);
  bits = bits.padEnd(Math.ceil(bits.length / 8) * 8, '0');
  const bytes = bits.match(/.{8}/g).map((b) => parseInt(b, 2));
  for (let i = 0; bytes.length < DATA_BYTES; i++) bytes.push(i % 2 ? 0x11 : 0xec);
  return bytes;
}

/** I 10 byte di correzione (Reed-Solomon): il resto della divisione. */
function eccBytes(data) {
  let divisor = [1];
  for (let i = 0; i < ECC_BYTES; i++) {
    const next = [...divisor, 0];
    divisor.forEach((c, j) => { next[j + 1] ^= times(c, EXP[i]); });
    divisor = next;
  }
  const rest = [...data, ...Array(ECC_BYTES).fill(0)];
  for (let i = 0; i < data.length; i++) {
    const lead = rest[i];
    divisor.forEach((c, j) => { rest[i + j] ^= times(c, lead); });
  }
  return rest.slice(data.length);
}

/** Il QR di `text` in righe di true (scuro) e false, o null se non ci sta. */
export function qrRows(text) {
  const code = String(text ?? '');
  if (!code || code.length > MAX_CHARS || [...code].some((ch) => !CHARS.includes(ch))) return null;
  const last = QR_SIZE - 1;
  const rows = Array.from({ length: QR_SIZE }, () => Array(QR_SIZE).fill(null));   // null = posto per i dati
  const put = (r, c, dark) => { if (rows[r] && c >= 0 && c <= last) rows[r][c] = dark; };

  // i tre riquadri agli angoli, col loro bordo bianco
  for (const [top, left] of [[0, 0], [0, last - 6], [last - 6, 0]]) {
    for (let r = -1; r <= 7; r++) {
      for (let c = -1; c <= 7; c++) {
        const ring = Math.max(Math.abs(r - 3), Math.abs(c - 3));
        put(top + r, left + c, ring !== 2 && ring !== 4);
      }
    }
  }
  // le due righe tratteggiate che danno il passo
  for (let i = 8; i <= last - 8; i++) { put(6, i, i % 2 === 0); put(i, 6, i % 2 === 0); }
  // correzione M e maschera 0 (15 bit, scritti due volte), e il quadratino sempre scuro
  const format = 0x5412;
  for (let i = 0; i < 15; i++) {
    const dark = ((format >> i) & 1) === 1;
    if (i < 8) { put(i < 6 ? i : i + 1, 8, dark); put(8, last - i, dark); }
    else { put(8, i === 8 ? 7 : 14 - i, dark); put(last - 14 + i, 8, dark); }
  }
  put(last - 7, 8, true);

  /* I dati a serpentina dal basso a destra, due colonne alla volta, saltando la
   * colonna del passo. Lo standard fa scegliere fra otto maschere la più
   * leggibile; chi legge le accetta tutte, e per codici presi a caso basta la 0
   * (a scacchiera). */
  const data = dataBytes(code);
  const bits = [...data, ...eccBytes(data)].map((b) => b.toString(2).padStart(8, '0')).join('');
  let at = 0;
  let up = true;
  for (let right = last; right > 0; right -= 2) {
    if (right === 6) right = 5;
    for (let i = 0; i <= last; i++) {
      const r = up ? last - i : i;
      for (const c of [right, right - 1]) {
        if (rows[r][c] === null) rows[r][c] = (bits[at++] === '1') !== ((r + c) % 2 === 0);
      }
    }
    up = !up;
  }
  return rows;
}

/** Il QR di `text` come tracciato SVG (un quadratino = 1), o null. */
export function qrPath(text) {
  const rows = qrRows(text);
  return rows && rows.map((row, r) => row.map((dark, c) => (dark ? `M${c} ${r}h1v1h-1z` : '')).join('')).join('');
}
