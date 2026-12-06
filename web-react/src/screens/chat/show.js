/* Which rows belong to a show card, apart from the card itself, so Turn and Log can tell
   without loading the card. */

export const SHOW_TOOL = 'mcp__platform__show'
/* A feed post is drawn in the chat as the same card the feed shows. */
export const POST_TOOL = 'mcp__platform__feed_post'
/* A Q&A is a feed post too, drawn live from the feed's copy. */
export const QA_TOOL = 'mcp__platform__qa_open'
/* Each update draws the card again at the end of the chat; the older copies fold. */
export const QA_TOOLS = [QA_TOOL, 'mcp__platform__qa_update', 'mcp__platform__qa_fill']

/* The tool's own answer, {"shown": kind, ...}. The card already says it, so the row is not drawn. */
const SHOWN = /^\s*\{\s*("shown":\s*"[a-z0-9-]+"|"id":\s*"[a-f0-9]+",\s*"posted":\s*true|"qa_id":\s*"[a-f0-9]+"|"qa_card":\s*"[a-f0-9]+")/

export function isShowResult(row) {
  return row.kind === 'result' && !row.error && SHOWN.test(row.text || '')
}

/* His pick, as the line the agent got. The daemon folds it into its card; this is the case where
   the card is too far back to be on screen. */
const PICKED = /^\[Choice [A-Za-z0-9_-]+\] .*? picked: (.+)$/s

export function picked(row) {
  if (row.kind !== 'text' || row.who !== 'operator') { return null }
  const m = PICKED.exec(String(row.text || '').trim())
  return m ? m[1] : null
}

/* A card the tool refused is not drawn. It stays a plain tool call, with its error, in the work. */
export function isShowCard(row) {
  return row.kind === 'tool' && (row.tool === SHOW_TOOL || row.tool === POST_TOOL || QA_TOOLS.includes(row.tool) || row.tool === QA_REPLY_TOOL) && !!row.inputRaw &&
    !row.refused
}

/* The daemon's messages to the agent about a Q&A, read back into what he did, so the chat draws
   them as his own replies and never as machine text. */
export const QA_REPLY_TOOL = 'mcp__platform__qa_reply'
const QA_SEND = /^\[Q&A ([a-f0-9]+): ([\s\S]*?)\] the owner answered \d+ questions?\. These are his own words:\n\n([\s\S]*?)(?:\n\nStill unanswered[\s\S]*?)?\n\nAct on them\./
const QA_PAIR = /(?:^|\n)\d+\. ([\s\S]*?)\n {3}His answer: ([\s\S]*?)(?=\n\d+\. |$)/g
const QA_ASK = /^\[Q&A ([a-f0-9]+), question (\d+)\] the owner asks about "([\s\S]*?)": ([\s\S]*?)\nAnswer him with qa_reply/
const QA_CALL = /^\[Q&A ([a-f0-9]+): ([\s\S]*?)\] On the call, the owner answered question (\d+), "([\s\S]*?)": ([\s\S]*?)\nAct on it now/

export function qaMessage(row) {
  if (row.kind !== 'text' || row.who !== 'operator') { return null }
  const text = String(row.text || '').trim()
  if (!text.startsWith('[Q&A ')) { return null }
  let m = QA_SEND.exec(text)
  if (m) {
    const pairs = []
    let p
    QA_PAIR.lastIndex = 0
    while ((p = QA_PAIR.exec(m[3])) !== null) { pairs.push({ q: p[1].trim(), a: p[2].trim() }) }
    return pairs.length ? { kind: 'send', id: m[1], title: m[2], pairs } : null
  }
  m = QA_ASK.exec(text)
  if (m) { return { kind: 'ask', id: m[1], n: Number(m[2]), pairs: [{ q: m[3], a: m[4].trim() }] } }
  m = QA_CALL.exec(text)
  if (m) { return { kind: 'call', id: m[1], title: m[2], pairs: [{ q: m[4], a: m[5].trim() }] } }
  return null
}
