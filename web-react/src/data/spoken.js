// Kept in transcripts by commandcenter/spoken.py. Only a leading marker is metadata.
export const SPOKEN_PREFIX = '(Dictated by voice. Some words may be misheard. Read for meaning.)'

export function spoken(text) {
  text = String(text || '')
  const dictated = text.startsWith(SPOKEN_PREFIX + '\n')
  return { text: dictated ? text.slice(SPOKEN_PREFIX.length + 1) : text, dictated }
}
