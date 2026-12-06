/* Maths in the chat ("Can you fix it so that maths can be rendered
   properly?"). An agent writes LaTeX: $$...$$ or \[...\] for a block, $...$ or \(...\) inline.

   KaTeX draws it, loaded only when a message first holds maths, so the app does not carry it for
   chats that never need it. Until it arrives, the source shows as plain text, and every Prose on
   the page draws again once it is here.

   Safe to set as markup: KaTeX escapes everything it outputs, and trust is off, so \href, \url
   and \htmlClass do nothing. The renderer hands it the raw source, unescaped from the &lt; form
   the rest of the message is in. */

let K = null
let loading = null
let version = 0
const subs = new Set()

export function mathVersion() { return version }

export function onMath(fn) { subs.add(fn); return function () { subs.delete(fn) } }

function load() {
  if (loading) { return }
  loading = Promise.all([import('katex'), import('katex/dist/katex.min.css')]).then(function (m) {
    K = m[0].default || m[0]
    version++
    subs.forEach(function (fn) { fn() })
  }).catch(function () { loading = null })
}

function unesc(s) {
  return s.replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&amp;/g, '&')
}

/* Escaped source in, HTML out. Before KaTeX is here, the source as it was written. */
export function math(src, block) {
  if (!K) {
    load()
    return block ? '<div class="math-wait">' + src + '</div>' : src
  }
  const html = K.renderToString(unesc(src), { displayMode: !!block, throwOnError: false, trust: false, strict: 'ignore', output: 'html' })
  return block ? '<div class="math-block">' + html + '</div>' : html
}

/* Inline maths, split out of a line as code spans are: \(...\), $$...$$ on one line, and $...$.
   A dollar opens maths only with no space after it and closes only with no space before it and
   no digit after it, so "$5 and $10" stays money. */
export const INLINE = /(\\\(.+?\\\)|\$\$[^$]+?\$\$|\$(?=\S)[^$\n]*?[^\s$\\]\$(?!\d))/
