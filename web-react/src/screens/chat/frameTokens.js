/* The colours the wrapper page paints itself with, read off this document so a page changes
   with the theme toggle instead of being a white rectangle in a dark console. */
const TOKENS = ['--bg', '--surface', '--border', '--text', '--text-dim', '--text-faint',
  '--accent', '--accent-bg', '--up', '--down', '--waiting', '--low']

export function tokens() {
  const style = getComputedStyle(document.documentElement)
  const out = {}
  for (const name of TOKENS) { out[name] = style.getPropertyValue(name).trim() }
  return out
}
