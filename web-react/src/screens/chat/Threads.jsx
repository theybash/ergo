/* Threads in the chat, drawn as mock C2 (12 November 2026, his pick).
 *
 *   ThreadFold   the phone's one line above the chat, "4 open · 3 need you", that drops the stack
 *   ThreadStack  the open threads, waiting ones first, with one-tap answers; the laptop's column
 *   ThreadHead   inside a thread: title, the progress line, what it waits on, Close
 *   ThreadMark   the one line General keeps where a turn went to a thread
 *   Handoff      "Nova → research agent · what · done"
 *
 * References: Linear Inbox for the row (title, what happened last, a state glyph, age), Apple
 * Reminders for the grouped list, Things for the quiet circles. No pills, no halos. */

import { useCallback, useEffect, useRef, useState } from 'react'
import { age, closedLately } from './threadRows'

function Circle({ done, waiting }) {
  return (
    <svg className={'th-circle' + (waiting ? ' th-waits' : '')} viewBox="0 0 16 16" aria-hidden="true">
      <circle cx="8" cy="8" r="6.5" fill="none" stroke="currentColor" strokeWidth="1.3"></circle>
      {done ? <path d="M5 8.2l2 2 4-4.4" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"></path> : null}
    </svg>
  )
}

function Answers({ thread, onAnswer, busy }) {
  const w = thread.waiting
  if (!w || !w.options || !w.options.length) { return null }
  return (
    <span className="th-answers">
      {w.options.map(function (o) {
        return (
          <button key={o} type="button" className="th-answer" disabled={busy}
            onClick={function (e) { e.stopPropagation(); onAnswer(thread, o) }}>{o}</button>
        )
      })}
    </span>
  )
}

function Row({ thread, current, onOpen, onAnswer, busy, unreadAt }) {
  const closed = thread.state !== 'open'
  const line = thread.waiting ? thread.waiting.question : closed ? thread.result : thread.status
  return (
    <li>
      <div role="button" tabIndex={0} className={unreadAt ? 'th-row th-unread' : 'th-row'} aria-current={current ? 'true' : undefined}
        onClick={function () { onOpen(thread.id) }}
        onKeyDown={function (e) { if (e.key === 'Enter') { onOpen(thread.id) } }}>
        <Circle waiting={!!thread.waiting} done={closed} />
        <span className="th-row-body">
          <span className="th-row-top">
            <span className="th-row-title">
              {unreadAt ? <span className="th-new-reply" role="img" aria-label="Unread reply" /> : null}
              {thread.title}
            </span>
            <span className="th-age">{age(unreadAt || thread.touched)}</span>
          </span>
          {line ? <span className="th-row-line">{line}</span> : null}
          <Answers thread={thread} onAnswer={onAnswer} busy={busy} />
        </span>
      </div>
    </li>
  )
}

function NewThread({ onNew, start, onEnd }) {
  const [on, setOn0] = useState(!!start)
  const setOn = function (v) { setOn0(v); if (!v && onEnd) { onEnd() } }
  const [title, setTitle] = useState('')
  const box = useRef(null)
  useEffect(function () { if (on && box.current) { box.current.focus() } }, [on])
  if (!on) {
    return <button type="button" className="th-new" onClick={function () { setOn(true) }}>New thread</button>
  }
  return (
    <form className="th-new-form" onSubmit={function (e) {
      e.preventDefault()
      const t = title.trim()
      if (!t) { setOn(false); return }
      onNew(t).then(function () { setTitle(''); setOn(false) }, function () {})
    }}>
      <input ref={box} className="th-new-input" value={title} maxLength={60} placeholder="What is it about?"
        onChange={function (e) { setTitle(e.target.value) }}
        onKeyDown={function (e) { if (e.key === 'Escape') { setOn(false) } }}
        onBlur={function () { if (!title.trim()) { setOn(false) } }} />
    </form>
  )
}

export function ThreadStack({ threads, current, onOpen, onAnswer, onNew, busy, general, signals }) {
  const open = threads.filter(function (t) { return t.state === 'open' })
  const waiting = open.filter(function (t) { return t.waiting })
  const lately = closedLately(threads)
  const finishedUnread = lately.filter(function (t) { return signals?.unread[t.id] })
  const working = open.filter(function (t) { return !t.waiting }).concat(finishedUnread)
    .sort(function (a, b) { return b.touched - a.touched })
  const readClosed = lately.filter(function (t) { return !signals?.unread[t.id] })
  const group = function (title, list) {
    if (!list.length) { return null }
    return (
      <section className="th-group">
        <h3 className="th-group-head"><span>{title}</span><span>{list.length}</span></h3>
        <ul className="th-list">
          {list.map(function (t) {
            return <Row key={t.id} thread={t} current={current === t.id} unreadAt={signals?.unread[t.id]}
              onOpen={onOpen} onAnswer={onAnswer} busy={busy} />
          })}
        </ul>
      </section>
    )
  }
  return (
    <div className={signals?.enabled ? 'th-stack th-signal-on' : 'th-stack'}>
      {general ? (
        <div role="button" tabIndex={0} className="th-row th-general" aria-current={!current ? 'true' : undefined}
          onClick={function () { onOpen(null) }}
          onKeyDown={function (e) { if (e.key === 'Enter') { onOpen(null) } }}>
          <span className="th-dot" aria-hidden="true"></span>
          <span className="th-row-body">
            <span className="th-row-top"><span className="th-row-title">General</span></span>
            {general.line ? <span className="th-row-line">{general.line}</span> : null}
          </span>
        </div>
      ) : null}
      {group('Needs you', waiting)}
      {group('Working', working)}
      {group('Closed today', readClosed)}
      <NewThread onNew={onNew} />
    </div>
  )
}

/* The phone's page scrolls on body, which clips overflow, so CSS sticky does not hold. A slot
   keeps the bar's place in the page, and the bar pins under the tab strip once the slot scrolls
   past it. */
function usePinned() {
  const slot = useRef(null)
  // The top it pins at: flush under the floating tab strip, so no chat text shows between them.
  const [stuck, setStuck] = useState(null)
  useEffect(function () {
    function check() {
      const el = slot.current
      const strip = document.querySelector('.ch-faces')
      // The strip hides itself while he scrolls down; then the bar goes to the very top.
      const top = strip ? Math.max(0, Math.round(strip.getBoundingClientRect().bottom)) : 0
      setStuck(!!el && window.innerWidth < 720 && el.getBoundingClientRect().top < top + 1 ? top : null)
    }
    check()
    /* The strip comes back without a scroll (it slides in, or it lays out after the first paint),
       so a pin read then went stale: watch the strip itself too. */
    const strip = document.querySelector('.ch-faces')
    const seen = strip ? new MutationObserver(check) : null
    if (seen) { seen.observe(strip, { attributes: true, attributeFilter: ['class', 'style'] }) }
    if (strip) { strip.addEventListener('transitionend', check) }
    const late = [setTimeout(check, 300), setTimeout(check, 1200)]
    window.addEventListener('scroll', check, { passive: true })
    document.body.addEventListener('scroll', check, { passive: true })
    window.addEventListener('resize', check)
    return function () {
      if (seen) { seen.disconnect() }
      if (strip) { strip.removeEventListener('transitionend', check) }
      late.forEach(clearTimeout)
      window.removeEventListener('scroll', check)
      document.body.removeEventListener('scroll', check)
      window.removeEventListener('resize', check)
    }
  }, [])
  return [slot, stuck]
}

/* Pinned at the top of the screen, it clears the phone's status bar. */
function pinAt(top) {
  return top === null ? undefined : { top: top > 0 ? top : 'env(safe-area-inset-top, 0px)' }
}

/* The phone's line. Folded by default: the chat keeps the screen ("will open thread be persistent
   eating half of my screen?"). */
export function ThreadFold(props) {
  const [open, setOpen] = useState(false)
  const [slot, stuck] = usePinned()
  /* The sheet ends above the composer, which sits over the page, so its last row can be
     reached. */
  const fit = useCallback(function (el) {
    if (!el) { return }
    const composer = document.querySelector('.composer-wrap')
    const bottom = composer ? composer.getBoundingClientRect().top : window.innerHeight
    el.style.maxHeight = Math.max(160, bottom - el.getBoundingClientRect().top - 10) + 'px'
  }, [])
  const live = props.threads.filter(function (t) { return t.state === 'open' })
  const need = live.filter(function (t) { return t.waiting }).length
  /* No thread open: it is one chat again. "New thread" in the ... menu brings the field here. */
  if (!live.length && !props.signals?.count) {
    return props.creating
      ? <div className="th-fold th-fold-new"><NewThread start onNew={props.onNew} onEnd={props.onCreated} /></div>
      : null
  }
  return (
    <div className="th-slot" ref={slot}>
    <div className={'th-fold' + (open ? ' th-fold-open' : '') + (stuck !== null ? ' th-stuck' : '')} style={pinAt(stuck)}>
      <button type="button" className="th-fold-line" aria-expanded={open}
        onClick={function () { setOpen(!open) }}>
        <Circle />
        <span className="th-fold-count">{live.length ? live.length + ' open' : props.signals.count + ' unread'}</span>
        {need ? <span className="th-need"><b>{need}</b> need you</span> : null}
        <svg className="th-chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M6 9l6 6 6-6"></path></svg>
      </button>
      {open ? (
        <>
          <div className="th-away" onClick={function () { setOpen(false) }}></div>
          <div className="th-sheet" ref={fit}>
            <ThreadStack {...props}
              onOpen={function (t) { setOpen(false); props.onOpen(t) }}
              onNew={function (t) { return props.onNew(t).then(function () { setOpen(false) }) }} />
          </div>
        </>
      ) : null}
    </div>
    </div>
  )
}

/* One bar, like the top of a conversation in Messages (mock A, his pick 13 November 2026): back
   on the left, the title centred with where it stands under it, Close on the right. On the phone
   the app's own bars hide inside a thread, so this is the only chrome, fixed at the top. */
export function ThreadHead({ thread, onBack, onClose, onReopen }) {
  const steps = thread.steps || []
  const closed = thread.state !== 'open'
  const at = Math.min(thread.step || 0, steps.length)
  const sub = closed ? 'Closed' : steps.length
    ? (at < steps.length ? steps[at] : 'Done') + ' · ' + Math.min(at + 1, steps.length) + ' of ' + steps.length
    : (thread.status || '')
  return (
    <div className="th-head-slot">
      <header className="th-head">
        <button type="button" className="th-back" onClick={onBack} aria-label="Back to General">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M15 18l-6-6 6-6"></path></svg>
          <span>General</span>
        </button>
        <div className="th-mid">
          <h2 className="th-title">{thread.title}</h2>
          {sub ? <span className="th-sub">{sub}</span> : null}
        </div>
        {closed
          ? <button type="button" className="th-act" onClick={onReopen}>Reopen</button>
          : <button type="button" className="th-act" onClick={onClose}>Close</button>}
      </header>
    </div>
  )
}

/* What the thread waits on, above the composer, where the answer is typed: quick replies. */
export function ThreadAsk({ thread, onAnswer, busy }) {
  if (!thread || thread.state !== 'open' || !thread.waiting) { return null }
  const opts = thread.waiting.options || []
  if (!opts.length) { return null }
  return (
    <div className="th-quick" role="group" aria-label={thread.waiting.question}>
      {opts.map(function (o) {
        return <button key={o} type="button" className="th-slotbtn" disabled={busy} onClick={function () { onAnswer(thread, o) }}>{o}</button>
      })}
    </div>
  )
}

export function ThreadMark({ thread, onOpen }) {
  if (!thread) { return null }
  const closed = thread.state !== 'open'
  const tail = closed ? thread.result : thread.status
  return (
    <button type="button" className="th-mark" onClick={function () { onOpen(thread.id) }}>
      <span className="th-mark-rule" aria-hidden="true"></span>
      <span>{(closed ? 'Closed · ' : 'In thread · ') + thread.title + (tail ? ' · ' + tail : '')}</span>
    </button>
  )
}

export function Handoff({ from, h, state }) {
  return (
    <div className="th-handoff">
      <span className="th-who">{from} <span aria-hidden="true">→</span> {h.to}</span>
      <span className="th-what">{h.what}</span>
      <span className="th-state">{state}</span>
    </div>
  )
}
