// NumInput.jsx — campo numerico universale della piattaforma.
//
// Perché esiste: i normali <input type="number"> mostrano le freccette su/giù
// del browser e, quando il valore del modello è 0, costringono a cancellare lo
// "0" prima di poter digitare. Questo componente risolve entrambe le cose:
//
//   • usa type="text" + inputMode → nessuna freccetta nativa, solo tastiera;
//   • quando il valore è 0 / null / '' mostra un placeholder grigio (campo
//     "vuoto"), non uno zero fisso da eliminare a mano;
//   • bufferizza la stringa digitata mentre il campo è a fuoco, così input
//     parziali come "12," o "0,5" continuano a funzionare;
//   • legge le migliaia («1.250», «1.250,50») e tiene due decimali, con le regole
//     di amount.js; il separatore dei decimali è quello della lingua dell'app;
//   • emette sempre un Number al genitore (0 quando il campo è vuoto), quindi
//     i calcoli a valle non cambiano comportamento.
//
// Props principali:
//   value      number | '' | null           valore del modello
//   onChange   (n:number) => void            riceve sempre un numero, e solo se si è scritto
//   integer    bool  (default false)         solo interi (niente decimali)
//   money      bool  (default false)         un importo: i centesimi, se ci sono, si
//              scrivono tutti e due («14,90», non «14,9»)
//   min, max   number                        clamp applicato all'uscita (blur)
//   placeholder string (default '0')         testo grigio a campo vuoto
//   zeroIsValue bool (default false)         lo 0 è un valore, non «vuoto»:
//              per i campi dove vuoto vuol dire altro (il prezzo di una sede
//              vuoto = «come il listino», 0 = gratis)
//   ...rest    className, style, disabled, autoFocus, aria-label, onFocus, onBlur…
import { useRef, useState } from 'react';
import { amountText, cleanAmount, numberField } from '../amount.js';
import { useT } from '../i18n.jsx';
import { isBlankNum } from './numInputValue.js';

export function NumInput({
  value,
  onChange,
  integer = false,
  money = false,
  min,
  max,
  placeholder = '0',
  emptyValue = 0,
  zeroIsValue = false,
  onFocus,
  onBlur,
  ...rest
}) {
  const { lang } = useT();
  const [focused, setFocused] = useState(false);
  const [raw, setRaw] = useState('');
  /* L'ultimo valore mandato al genitore da quando il campo è a fuoco; undefined
   * finché non si scrive. All'uscita si rimanda solo quello che i limiti cambiano:
   * passare sul prezzo di un «Già pagato» senza toccarlo lo segnava come scritto a
   * mano, e cambiando le sedute da 1 a 5 il prezzo restava quello di una. */
  const sent = useRef(undefined);

  // A campo non attivo il display deriva dal modello: vuoto quando 0/blank, e
  // senza i decimali a zero dell'API («10.00») dove si scrivono solo interi.
  const whole = Number.isInteger(Number(value));
  const model = integer && whole ? Number(value) : money && !whole ? Number(value).toFixed(2) : value;
  const shown = isBlankNum(value, zeroIsValue) ? '' : numberField(model, lang);

  const read = (text) => {
    const s = amountText(text);
    return s === '' ? null : Number(s);
  };
  const emit = (n) => { sent.current = n; onChange(n); };

  const handleChange = (e) => {
    const text = integer ? e.target.value.replace(/[^0-9]/g, '') : cleanAmount(e.target.value, lang);
    setRaw(text);
    emit(read(text) ?? emptyValue);
  };

  const handleFocus = (e) => {
    setFocused(true);
    setRaw(shown);
    sent.current = undefined;
    onFocus?.(e);
  };

  const handleBlur = (e) => {
    setFocused(false);
    let n = read(raw);
    if (sent.current !== undefined && n != null) {   // lasciato vuoto resta vuoto, senza portarlo a min
      if (min != null) n = Math.max(min, n);
      if (max != null) n = Math.min(max, n);
      if (n !== sent.current) emit(n);
    }
    onBlur?.(e);
  };

  return (
    <input
      type="text"
      inputMode={integer ? 'numeric' : 'decimal'}
      value={focused ? raw : shown}
      placeholder={placeholder}
      {...rest}
      onChange={handleChange}
      onFocus={handleFocus}
      onBlur={handleBlur}
    />
  );
}
