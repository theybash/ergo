/* His side of a Q&A in the chat ("you should show it as a question was
   answered by my side"). What the daemon told the agent for him is drawn as his own bubble: each
   question quoted small above his answer, the way a reply quotes in a chat app. An ask quotes its
   question; the agent's reply, on its side, quotes his ask. No ids, tool names or instructions. */

import { useState } from 'react'
import usePosts from '../../data/postsStore'
import './qabubble.css'

const SHOW = 3

function useCard(id) {
  const posts = usePosts()
  const held = posts.list.find(function (p) { return p.qa_id === id && p.qa })
  return held ? held.qa : null
}

export function QABubble({ msg, at }) {
  const [all, setAll] = useState(false)
  const card = useCard(msg.id)
  const title = msg.title || (card && card.title) || 'Q&A'
  const label = msg.kind === 'ask' ? 'Ask' : msg.kind === 'call' ? 'On the call' : 'Q&A'
  const what = msg.kind === 'ask' ? 'question ' + msg.n
    : msg.pairs.length + (msg.pairs.length === 1 ? ' answer' : ' answers')
  const shown = all ? msg.pairs : msg.pairs.slice(0, SHOW)
  return (
    <article className="turn you">
      <div className="qab">
        <p className="qab-head"><span><b>{title}</b> · {what}</span><span>{label}</span></p>
        {shown.map(function (p, i) {
          return (
            <div className="qab-pair" key={i}>
              <p className="qab-q"><span>{p.q}</span></p>
              <p className="qab-a">{p.a}</p>
            </div>
          )
        })}
        {msg.pairs.length > SHOW && !all ? (
          <button type="button" className="qab-more" onClick={function () { setAll(true) }}>
            {msg.pairs.length - SHOW} more
          </button>
        ) : null}
      </div>
      {at ? <p className="stamp">{at}</p> : null}
    </article>
  )
}

/* The agent's answer to his ask, on its side, quoting the ask it answers. */
export function QAReply({ row, at }) {
  let input = null
  try { input = JSON.parse(row.inputRaw || 'null') } catch { input = null }
  const card = useCard(input && input.qa_id)
  if (!input || !input.text) { return null }
  let ask = ''
  const q = card && card.questions.find(function (x) { return String(x.n) === String(input.question) })
  if (q) {
    const rounds = [q.thread || []].concat((q.history || []).map(function (h) { return h.thread || [] }))
    for (const thread of rounds) {
      const i = thread.findIndex(function (t) { return t.who === 'agent' && t.text === input.text })
      if (i > 0 && thread[i - 1].who === 'owner') { ask = thread[i - 1].text; break }
    }
  }
  return (
    <article className="turn them">
      <div className="qab-reply">
        {ask ? <p className="qab-q quiet"><span>{ask}</span></p> : null}
        <p className="qab-text">{input.text}</p>
      </div>
      {at ? <p className="stamp">{at}</p> : null}
    </article>
  )
}
