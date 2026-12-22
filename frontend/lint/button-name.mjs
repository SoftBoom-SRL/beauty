// button-name.mjs — regola di ESLint: ogni pulsante ha un nome per chi usa un
// lettore di schermo, nella lingua dell'interfaccia.
//
// Un <button> con dentro solo un'icona si sente «pulsante» e basta: nella web app
// era così «Prenota», il principale, e nella dashboard decine di matite e cestini
// (12-09 e APP-04 della revisione del 22/12/2026). Gli serve `aria-label` (o
// `title`) con `t('…', '…')`: scritto fisso («Chiudi») resta in italiano anche con
// l'app in inglese. Un componente che non è nell'elenco qui sotto si dà per
// parlante: che cosa disegna, da qui, non si sa.
const MUTE = new Set(['Icon', 'svg', 'img']);
const NAMES = new Set(['aria-label', 'aria-labelledby', 'title']);
const LETTER = /[\p{L}\p{N}]/u;

/** Il nodo mette del testo nel pulsante, o potrebbe: nel dubbio sì. */
function speaks(node) {
  switch (node.type) {
    case 'JSXText': return LETTER.test(node.value);
    case 'Literal': return typeof node.value === 'string' ? LETTER.test(node.value) : typeof node.value === 'number';
    case 'JSXExpressionContainer': return speaks(node.expression);
    case 'JSXEmptyExpression': return false;
    case 'LogicalExpression': return speaks(node.right) || (node.operator !== '&&' && speaks(node.left));
    case 'ConditionalExpression': return speaks(node.consequent) || speaks(node.alternate);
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
      fixed: '{{attr}} scritto fisso: resta in una lingua sola. Usa t(\'italiano\', \'English\').',
    },
  },
  create(context) {
    return {
      JSXElement(node) {
        const { name, attributes } = node.openingElement;
        if (name.type !== 'JSXIdentifier' || name.name !== 'button') return;
        if (attributes.some((a) => a.type === 'JSXSpreadAttribute' || NAMES.has(a.name.name))) return;
        if (!node.children.some(speaks)) context.report({ node: node.openingElement, messageId: 'unnamed' });
      },
      JSXAttribute(node) {
        if (node.name.name !== 'aria-label' && node.name.name !== 'title') return;
        const value = node.value?.type === 'JSXExpressionContainer' ? node.value.expression : node.value;
        if (value?.type === 'Literal' && typeof value.value === 'string' && LETTER.test(value.value)) {
          context.report({ node, messageId: 'fixed', data: { attr: node.name.name } });
        }
      },
    };
  },
};
