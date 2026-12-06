/* Replying to parts of a message (data/replies.js). Two pieces:

   ReplyPick: select words in the conversation and a Reply button floats under the selection, the
   way ChatGPT offers "Ask about this". Under, because the phone's own Copy menu sits above it.

   ReplyStack: the replies above the message box, each the quote with a field for his answer
   under it, an x to drop one, and Send all. */

import { useEffect, useRef, useState } from 'react'
import useReplies, { addReply, answerReply, dropReply } from '../../data/replies'

export function ReplyPick({ agent, root: rootId }) {
  const [at, setAt] = useState(null)   // {x, y, text}

  useEffect(function () {
    let t = 0
    function look() {
      window.clearTimeout(t)
      t = window.setTimeout(function () {
        const sel = window.getSelection()
        const text = sel ? String(sel).trim() : ''
        const root = document.getElementById(rootId)
        if (!text || !sel.rangeCount || !root) { setAt(null); return }
        const range = sel.getRangeAt(0)
        const node = range.commonAncestorContainer
        const el = node.nodeType === 1 ? node : node.parentElement
        // Only words in the conversation, not in the box he is typing in.
        if (!el || !root.contains(el) || el.closest('textarea, input, .rq')) { setAt(null); return }
        const box = range.getBoundingClientRect()
        const w = 96
        const x = Math.max(8, Math.min(window.innerWidth - w - 8, box.left + box.width / 2 - w / 2))
        const below = box.bottom + 52 < window.innerHeight - 160
        setAt({ x, y: below ? box.bottom + 44 : Math.max(60, box.top - 48), text })
      }, 180)
    }
    document.addEventListener('selectionchange', look)
    return function () { window.clearTimeout(t); document.removeEventListener('selectionchange', look) }
  }, [rootId])

  if (!at) { return null }
  return (
    <button type="button" className="rq-pick" style={{ left: at.x, top: at.y }}
      // The press must not end the selection before the tap lands.
      onPointerDown={function (e) { e.preventDefault() }}
      onMouseDown={function (e) { e.preventDefault() }}
      onClick={function () {
        const id = addReply(agent, at.text)
        const sel = window.getSelection()
        if (sel) { sel.removeAllRanges() }
        setAt(null)
        window.setTimeout(function () {
          const f = id && document.querySelector('[data-reply="' + id + '"]')
          if (f) { f.focus() }
        }, 40)
      }}>
      Reply
    </button>
  )
}

/* What sits above the box: the replies and a quoted task. The page's scroll buttons lift by its
   height (--quote-h), so they never cover it. */
export function Above({ children }) {
  const box = useRef(null)
  useEffect(function () {
    const el = box.current
    const root = document.documentElement
    if (!el) { return undefined }
    const size = new ResizeObserver(function () {
      const h = el.offsetHeight
      if (h) { root.style.setProperty('--quote-h', (h + 6) + 'px') } else { root.style.removeProperty('--quote-h') }
    })
    size.observe(el)
    return function () { size.disconnect(); root.style.removeProperty('--quote-h') }
  }, [])
  return <div ref={box}>{children}</div>
}

function Field({ agent, r }) {
  const ref = useRef(null)
  useEffect(function () {
    const el = ref.current
    if (!el) { return }
    el.style.height = 'auto'
    el.style.height = Math.min(el.scrollHeight, 120) + 'px'
  }, [r.answer])
  return (
    <textarea ref={ref} rows={1} data-reply={r.id} className="rq-a" placeholder="Your reply..."
      value={r.answer} onChange={function (e) { answerReply(agent, r.id, e.target.value) }} />
  )
}

/* The stack's height is his: drag the grip above it, or tap the count to fold it away. Both are kept for next time. */
const HEIGHT_KEY = 'rq-height'
const FOLD_KEY = 'rq-folded'

function savedHeight() {
  const n = Number(window.localStorage.getItem(HEIGHT_KEY))
  return n > 0 ? n : Math.round(window.innerHeight * 0.3)
}

export function ReplyStack({ agent, onSend, sending }) {
  const list = useReplies(agent)
  const [height, setHeight] = useState(savedHeight)
  const [folded, setFolded] = useState(function () { return window.localStorage.getItem(FOLD_KEY) === '1' })
  if (!list.length) { return null }

  function fold() {
    const next = !folded
    setFolded(next)
    window.localStorage.setItem(FOLD_KEY, next ? '1' : '0')
  }

  function drag(e) {
    e.preventDefault()
    const startY = e.clientY
    const startH = height
    const most = Math.round(window.innerHeight * 0.8)
    let h = startH
    if (folded) { setFolded(false); window.localStorage.setItem(FOLD_KEY, '0') }
    function move(ev) {
      // The grip sits on top: moving up makes the stack taller.
      h = Math.max(80, Math.min(most, startH + startY - ev.clientY))
      setHeight(h)
    }
    function up() {
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', up)
      window.localStorage.setItem(HEIGHT_KEY, String(h))
    }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
  }

  return (
    <div className="rq" role="group" aria-label="Replies to parts of the conversation"
      style={{ maxHeight: folded ? undefined : height }}>
      <div className="rq-grip" role="separator" aria-label="Drag to resize the replies" onPointerDown={drag} />
      <div className="rq-top">
        <button type="button" className="rq-count" aria-expanded={!folded} onClick={fold}>
          {list.length === 1 ? '1 reply' : list.length + ' replies'}
          <span className={'rq-chev' + (folded ? ' folded' : '')} aria-hidden="true">⌄</span>
        </button>
        <button type="button" className="rq-send" disabled={sending} onClick={function () { onSend() }}>Send all</button>
      </div>
      {!folded && list.map(function (r) {
        return (
          <div className="rq-one" key={r.id}>
            <div className="rq-q">
              <span>{r.quote}</span>
              <button type="button" className="rq-x" aria-label="Remove this reply" onClick={function () { dropReply(agent, r.id) }}>×</button>
            </div>
            <Field agent={agent} r={r} />
          </div>
        )
      })}
    </div>
  )
}
