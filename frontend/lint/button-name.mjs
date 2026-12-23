// button-name.mjs — regola di ESLint: ogni pulsante ha un nome per chi usa un
// lettore di schermo, nella lingua dell'interfaccia.
//
// Un <button> con dentro solo un'icona si sente «pulsante» e basta: nella web app
// era così «Prenota», il principale, e nella dashboard decine di matite, crocette e
// interruttori (12-09 e APP-04 della revisione del 22/12/2026). Gli serve
// `aria-label` (o `title`) con `t('…', '…')`: scritto fisso («Chiudi») resta in
// italiano anche con l'app in inglese. A `Toggle` serve `label`. Un altro
// componente si dà per parlante: che cosa disegna, da qui, non si sa.
const MUTE = new Set(['Icon', 'svg', 'img']);
const NAMES = new Set(['aria-label', 'aria-labelledby', 'title']);
const LETTER = /[\p{L}\p{N}]/u;

/** Il nodo mette sempre del testo nel pulsante: non basta il numero che compare solo
 *  a volte (`{n > 0 && <span>{n}</span>}`). Nel dubbio sì. */
function speaks(node) {
  switch (node.type) {
    case 'JSXText': return LETTER.test(node.value);
    case 'Literal': return typeof node.value === 'string' ? LETTER.test(node.value) : typeof node.value === 'number';
    case 'JSXExpressionContainer': return speaks(node.expression);
    case 'JSXEmptyExpression': return false;
    case 'LogicalExpression': return node.operator !== '&&' && (speaks(node.right) || speaks(node.left));
    case 'ConditionalExpression': return speaks(node.consequent) && speaks(node.alternate);
    case 'JSXFragment': return node.children.some(speaks);
    case 'JSXElement': {
      const { name, attributes } = node.openingElement;
      if (attributes.some((a) => a.type === 'JSXAttribute' && NAMES.has(a.name.name))) return true;
      if (name.type !== 'JSXIdentifier') return true;
      if (MUTE.has(name.name)) return false;
      return /^[a-z]/.test(name.name) ? node.children.some(speaks) : true;
    }
    default: return true;
  }
}

export default {
  meta: {
    type: 'problem',
    schema: [],
    messages: {
      unnamed: 'Pulsante con la sola icona: serve un nome per il lettore di schermo, aria-label={t(\'…\', \'…\')}.',
      toggle: 'Interruttore senza nome per il lettore di schermo: serve label={t(\'…\', \'…\')}.',
      fixed: '{{attr}} scritto fisso: resta in una lingua sola. Usa t(\'italiano\', \'English\').',
    },
  },
  create(context) {
    return {
      JSXElement(node) {
        const { name, attributes } = node.openingElement;
        if (name.type !== 'JSXIdentifier' || (name.name !== 'button' && name.name !== 'Toggle')) return;
        const names = name.name === 'Toggle' ? new Set(['label']) : NAMES;
        if (attributes.some((a) => a.type === 'JSXSpreadAttribute' || names.has(a.name.name))) return;
        if (name.name === 'Toggle') context.report({ node: node.openingElement, messageId: 'toggle' });
        else if (!node.children.some(speaks)) context.report({ node: node.openingElement, messageId: 'unnamed' });
      },
      JSXAttribute(node) {
        if (node.name.name !== 'aria-label' && node.name.name !== 'title') return;
        // `title` di un componente è il suo titolo («Exclusive Card»), non il suggerimento.
        if (node.name.name === 'title' && !/^[a-z]/.test(node.parent.name.name || '')) return;
        const value = node.value?.type === 'JSXExpressionContainer' ? node.value.expression : node.value;
        if (value?.type === 'Literal' && typeof value.value === 'string' && LETTER.test(value.value)) {
          context.report({ node, messageId: 'fixed', data: { attr: node.name.name } });
        }
      },
    };
  },
};
