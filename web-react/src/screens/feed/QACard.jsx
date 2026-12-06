/* A Q&A: a page of questions an agent asks him, answered in his own words. One live
   card, drawn the same in the feed and in the agent's chat; every change on the daemon sends the
   post again, so both redraw.

   He writes under any question, in any order. Each answer is kept as he types, and nothing goes to
   the agent until Done, which sends every new answer in one message. Ask sends what is in the box
   as a question about that one item instead; the agent's reply shows under it at once. After Done
   the agent writes a result under each answer: mint when done, a spinner while it works, red for a
   follow up he answers in the same box.

   In the feed and the chat it is a small card: the title and where it stands. A tap opens the
   questions as a page over the screen ("Let it be a page that opens
   instead of this thing that will cover stuff in feed").

   The page has Open and Closed: an answer whose result is done and needs nothing more moves to
   Closed. Each answer has a mic, the same dictation as the chat's. On a call with the agent, the
   call writes his spoken answers in, marked as from the call, and they count as sent at once.
   In the chat the card is drawn again after each update, and the older copies fold to one line. */

import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { openQa } from '../../data/qaOpen'
import { api } from '../../data/api'
import { start as startDictation } from '../../shell/dictation'
import useBackClose from '../../shell/useBackClose'
import './qa.css'

const SAVE_MS = 700
const qaWrites = new Map()
const pendingEdits = new Map()

// A save must reach the daemon after any older save, even when the page was reopened.
function writeQa(id, write) {
  const before = qaWrites.get(id) || Promise.resolve()
  const request = before.then(write, write)
  qaWrites.set(id, request)
  function release() { if (qaWrites.get(id) === request) { qaWrites.delete(id) } }
  request.then(release, release)
  return request
}

function stop(e) { e.stopPropagation() }

function grow(el) {
  if (!el) { return }
  el.style.height = 'auto'
  el.style.height = el.scrollHeight + 'px'
}

const MIC = (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" aria-hidden="true">
    <rect x="9" y="3" width="6" height="11" rx="3"></rect>
    <path d="M5 11a7 7 0 0 0 14 0M12 18v3"></path>
  </svg>
)

/* The newest copy of a Q&A in a chat draws in full; the older copies fold. Each card in a chat
   says when its row was written, and the latest time wins. */
const newest = new Map()
const watchers = new Set()

export function useNewest(id, at) {
  const [, redraw] = useState(0)
  useEffect(function () {
    if (!id) { return undefined }
    const fn = function () { redraw(function (n) { return n + 1 }) }
    watchers.add(fn)
    if (!newest.has(id) || String(newest.get(id)) < String(at)) {
      newest.set(id, at)
      watchers.forEach(function (w) { w() })
    }
    return function () { watchers.delete(fn) }
  }, [id, at])
  return !id || !newest.has(id) || String(newest.get(id)) <= String(at)
}

/* Closed: the agent marked it done, and the box holds nothing he has not sent. A follow up the
   agent settled itself (from an ask, with no new answer from him) is closed too. */
function isClosed(q, text) {
  const unsent = text.trim() && text !== (q.sent || '')
  return q.tone === 'done' && !unsent && !q.asking
}

function Question({ qa, q, text, onText, onAsk, busy, dict, onMic, onMicDone, onMicCancel }) {
  const ref = useRef(null)
  const [editing, setEditing] = useState(false)
  const [earlier, setEarlier] = useState(false)
  const heard = dict ? (dict.final + (dict.draft ? ' ' + dict.draft : '')).trim() : ''
  const shown = dict ? (text && heard ? text.replace(/\s*$/, ' ') : text) + heard : text
  useEffect(function () { grow(ref.current) }, [shown, editing])
  const changed = text.trim() && text !== (q.sent || '')
  // A follow up is the agent's question now. The rounds before it fold under Earlier: what was
  // asked, what he said, and any ask and reply.
  const history = q.history || []
  const asked = q.asked || q.text
  const follow = q.tone === 'needs' && q.result
  // An answer already sent shows in his words, and a tap opens it again to change it.
  const sentShown = !!q.sent && text === q.sent && !follow && !editing && !dict
  const working = q.tone === 'working' && (q.result || qa.state === 'working')
  return (
    <div className="qa-item">
      <p className="qa-q">{follow && !q.asked ? q.result : asked}</p>
      {history.length ? (
        <button type="button" className={'qa-earlier' + (earlier ? ' on' : '')} aria-expanded={earlier}
          onClick={function () { setEarlier(!earlier) }}>
          Earlier
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M6 9l6 6 6-6"></path></svg>
        </button>
      ) : null}
      {earlier ? (
        <div className="qa-trail">
          {history.map(function (h, i) {
            return (
              <div key={i} className="qa-round">
                <p className="qa-round-q">{h.q}</p>
                {(h.thread || []).map(function (t, j) {
                  return <p key={j} className={t.who === 'agent' ? 'qa-reply' : 'qa-asked'}>{t.text}</p>
                })}
                {h.a ? <p className="qa-round-a">{h.a}</p> : null}
              </div>
            )
          })}
        </div>
      ) : null}
      {q.thread.map(function (t, i) {
        return t.who === 'agent'
          ? <p key={i} className="qa-reply">{t.text}</p>
          : <p key={i} className="qa-asked">{t.text}</p>
      })}
      {sentShown ? (
        <button type="button" className="qa-mine" disabled={qa.state === 'closed'}
          onClick={function () { setEditing(true) }}>{q.sent}</button>
      ) : null}
      {q.by === 'call' && sentShown ? <p className="qa-from">From your call</p> : null}
      {q.asking ? <p className="qa-res"><i className="qa-spin"></i>Asking</p> : null}
      {/* A spinner only for the moment right after Send. A result the agent marked working can wait
          for hours (a build, a call at 18:20), so it gets a still mark, not a loader. */}
      {working && q.result ? <p className="qa-res"><i className="qa-wait"></i>{q.result}</p> : null}
      {working && !q.result ? <p className="qa-res"><i className="qa-spin"></i>Working</p> : null}
      {q.tone === 'done' && q.result ? <p className="qa-res ok">{q.result}</p> : null}
      {qa.state === 'closed' || sentShown || (q.tone === 'done' && !text.trim() && !dict) ? null : (
        <div className={'qa-field' + (dict ? ' listening' : '')} onPointerDown={stop} onPointerMove={stop} onTouchStart={stop}>
          <textarea
            ref={ref}
            rows={1}
            value={shown}
            readOnly={!!dict || busy}
            placeholder={dict ? (dict.phase === 'on' ? 'Listening' : 'Starting') : 'Your answer'}
            aria-label={'Answer question ' + q.n}
            onChange={function (e) { onText(q, e.target.value) }}
            onBlur={function () { if (text === q.sent) { setEditing(false) } }}
          />
          {dict ? (
            <>
              <button type="button" className="qa-ask" aria-label="Cancel dictation" onClick={onMicCancel}>Cancel</button>
              <button type="button" className="qa-ask on" aria-label="Stop and keep" onClick={onMicDone}>Keep</button>
            </>
          ) : (
            <>
              {changed && text.trim().endsWith('?') ? <button type="button" className="qa-ask" disabled={busy} onClick={function () { onAsk(q, text) }}>Ask</button> : null}
              <button type="button" className="qa-mic" aria-label={'Speak the answer to question ' + q.n} onClick={function () { onMic(q) }}>{MIC}</button>
            </>
          )}
        </div>
      )}
    </div>
  )
}

function draftValues(id) {
  const pending = pendingEdits.get(id)
  return pending ? Object.fromEntries(Array.from(pending, ([qid, edit]) => [qid, edit.value])) : {}
}

export function QAPage({ qa, onToast, onClose }) {
  const closeButton = useRef(null)
  const [drafts, setDrafts] = useState(function () { return draftValues(qa.id) })
  const [busy, setBusy] = useState(false)
  const [tab, setTab] = useState('open')
  const [dict, setDict] = useState(null)
  const capture = useRef(null)
  const toast = onToast || function () {}

  useEffect(function () {
    return function () {
      const pending = pendingEdits.get(qa.id)
      if (pending) {
        for (const edit of pending.values()) { edit.save().catch(function () {}) }
      }
      releaseMic()
    }
  }, [qa.id])

  function save(q, value) {
    return api(`/api/qa/${qa.id}/answer`, 'POST', { question: q.n, text: value })
  }

  function onText(q, value, askOnly = false) {
    setDrafts(function (d) { return { ...d, [q.id]: value } })
    const pending = pendingEdits.get(qa.id) || new Map()
    pendingEdits.set(qa.id, pending)
    window.clearTimeout(pending.get(q.id)?.timer)
    const edit = {
      value,
      askOnly,
      save: function () {
        window.clearTimeout(edit.timer)
        if (!edit.request) {
          edit.request = writeQa(qa.id, function () { return save(q, askOnly ? '' : value) })
            .then(function () {
              if (!askOnly && pending.get(q.id) === edit) {
                pending.delete(q.id)
                if (pending.size === 0) { pendingEdits.delete(qa.id) }
              }
            }, function (error) {
              edit.request = null
              throw error
            })
        }
        return edit.request
      },
    }
    if (!askOnly) {
      edit.timer = window.setTimeout(function () {
        edit.save().catch(function () { toast('Not saved') })
      }, SAVE_MS)
    }
    pending.set(q.id, edit)
  }

  function onAsk(q, text) {
    setBusy(true)
    const pending = pendingEdits.get(qa.id)
    const edit = pending?.get(q.id)
    window.clearTimeout(edit?.timer)
    pending?.delete(q.id)
    if (pending?.size === 0) { pendingEdits.delete(qa.id) }
    // The box held a question. Clear it before the ask so Send cannot repeat it as an answer.
    writeQa(qa.id, async function () {
      await save(q, '')
      return api(`/api/qa/${qa.id}/ask`, 'POST', { question: q.n, text })
    }).then(function () { setDrafts(function (d) { return { ...d, [q.id]: '' } }) },
      function (e) {
        // Keep a refused question available for Ask. Send must leave its answer empty.
        if (!pendingEdits.get(qa.id)?.has(q.id)) { onText(q, text, true) }
        toast(e.message || 'Not asked')
      })
      .finally(function () { setBusy(false) })
  }

  function done() {
    setBusy(true)
    const pending = pendingEdits.get(qa.id)
    Promise.all(Array.from(pending?.values() || [], function (edit) { return edit.save() }))
      .then(function () { return writeQa(qa.id, function () { return api(`/api/qa/${qa.id}/done`, 'POST', {}) }) })
      .then(function () { setDrafts(draftValues(qa.id)); toast('Sent') }, function (e) { toast(e.message || 'Not sent') })
      .finally(function () { setBusy(false) })
  }

  const texts = {}
  qa.questions.forEach(function (q) {
    texts[q.id] = Object.prototype.hasOwnProperty.call(drafts, q.id) ? drafts[q.id] : (q.answer || '')
  })
  const textsRef = useRef(texts)
  useEffect(function () { textsRef.current = texts })

  function releaseMic() {
    const take = capture.current
    capture.current = null
    take?.controller.abort()
    take?.handle?.cancel()
  }

  /* A recording belongs to the question that opened it. */
  function onMic(q) {
    if (capture.current || busy) { return }
    const take = { q, controller: new AbortController(), handle: null, keep: false, finishing: false }
    capture.current = take
    function update(fields) {
      if (capture.current !== take) { return }
      setDict(function (d) { return d && { ...d, ...fields } })
    }
    function failed(error) {
      if (capture.current !== take) { return }
      releaseMic()
      setDict(null)
      toast(error?.message || 'Dictation did not start.')
    }
    let begun
    try {
      begun = startDictation({
        ready: function () { update({ phase: 'on' }) },
        text: function (final, draft) { update({ final, draft }) },
        level: function () {},
        note: function (text) { if (capture.current === take) { toast(text) } },
      }, take.controller.signal)
    } catch (e) {
      failed(e)
      return
    }
    setDict({ qid: q.id, phase: 'starting', final: '', draft: '' })
    begun.then(function (handle) {
      if (capture.current !== take) { handle.cancel(); return }
      take.handle = handle
      if (take.keep) { onMicDone() }
    }, failed)
  }

  async function onMicDone() {
    const take = capture.current
    if (!take || take.finishing) { return }
    if (!take.handle) { take.keep = true; return }
    take.finishing = true
    try {
      const said = ((await take.handle.done()) || '').trim()
      if (capture.current !== take || !said) { return }
      const current = textsRef.current[take.q.id] || ''
      onText(take.q, current.trim() ? current.replace(/\s*$/, ' ') + said : said)
    } catch (error) {
      if (capture.current === take) { toast(error.message || 'Dictation did not finish.') }
    } finally {
      if (capture.current === take) {
        capture.current = null
        setDict(null)
      }
    }
  }

  function onMicCancel() {
    releaseMic()
    setDict(null)
  }

  const closedN = qa.questions.filter(function (q) { return isClosed(q, texts[q.id]) }).length
  const showing = qa.questions.filter(function (q) {
    return (tab === 'closed') === isClosed(q, texts[q.id])
  })
  const pending = pendingEdits.get(qa.id)
  const fresh = qa.questions.filter(function (q) {
    return !pending?.get(q.id)?.askOnly && texts[q.id].trim() && texts[q.id] !== (q.sent || '')
  }).length

  useBackClose(true, onClose)

  useLayoutEffect(function () {
    const opener = document.activeElement
    const button = closeButton.current
    const page = button.closest('[role="dialog"]')
    button.focus({ preventScroll: true })
    return function () {
      const focused = document.activeElement
      if (opener?.isConnected && (focused === document.body || page.contains(focused))) {
        opener.focus({ preventScroll: true })
      }
    }
  }, [])

  function keepTabInPage(e) {
    if (e.key !== 'Tab') { return }
    const controls = Array.from(e.currentTarget.querySelectorAll(
      'button:not([disabled]), textarea:not([disabled]), a[href]',
    )).filter(function (control) { return control.getClientRects().length > 0 })
    const first = controls[0]
    const last = controls.at(-1)
    const next = e.shiftKey && e.target === first ? last : !e.shiftKey && e.target === last ? first : null
    if (next) { e.preventDefault(); next.focus() }
  }

  return createPortal(
    <div className="toolview qa-page" role="dialog" aria-modal="true" aria-label={qa.title}
      onKeyDown={keepTabInPage} onPointerDown={stop} onPointerMove={stop} onPointerUp={stop} onClick={stop}>
      <div className="toolview-bar">
        <span className="qa-page-who">{qa.agentName || qa.agent}</span>
        <button type="button" className="toolview-x" aria-label="Close" ref={closeButton} onClick={onClose}>×</button>
      </div>
      <div className="toolview-body qa-body"><div className="qa-col">
        <h3 className="qa-title">{qa.title}</h3>
        {qa.state === 'closed' ? <p className="qa-sub">Closed</p> : null}
        {(
          <div className="qa-tabs" role="tablist">
            <button type="button" role="tab" aria-selected={tab === 'open'} className={tab === 'open' ? 'on' : ''}
              onClick={function () { setTab('open') }}>Open <i>{qa.questions.length - closedN}</i></button>
            <button type="button" role="tab" aria-selected={tab === 'closed'} className={tab === 'closed' ? 'on' : ''}
              onClick={function () { setTab('closed') }}>Closed <i>{closedN}</i></button>
          </div>
        )}
        {showing.length ? showing.map(function (q) {
          return <Question key={q.id} qa={qa} q={q} text={texts[q.id]} onText={onText} onAsk={onAsk} busy={busy}
            dict={dict && dict.qid === q.id ? dict : null} onMic={onMic} onMicDone={onMicDone} onMicCancel={onMicCancel} />
        }) : <p className="qa-empty">{tab === 'open' ? 'Nothing open.' : 'Nothing closed yet.'}</p>}
      </div></div>
      {qa.state === 'closed' || !fresh ? null : (
        <div className="qa-bar"><div className="qa-bar-in">
          <span className="qa-count">{fresh + (fresh === 1 ? ' answer' : ' answers') + ' ready'}</span>
          <button type="button" className="qa-done" disabled={busy || !!dict} onClick={done}>Send</button>
        </div></div>
      )}
    </div>, document.body)
}

/* Where it stands, in a few words. */
function status(qa) {
  const qs = qa.questions
  const total = qs.length
  if (qa.state === 'closed') { return 'Closed' }
  const needs = qs.filter(function (q) { return q.tone === 'needs' }).length
  const done = qs.filter(function (q) { return q.tone === 'done' }).length
  const parts = []
  if (qa.rounds > 1) { parts.push('Round ' + qa.rounds) }
  // Count the items still in progress.
  const busy = qs.filter(function (q) { return q.tone === 'working' }).length
  if (needs) { parts.push(needs + ' need' + (needs === 1 ? 's' : '') + ' you') }
  if (done) { parts.push(done + ' done') }
  if (busy) { parts.push(busy + ' in progress') }
  if (parts.length < 2 && !needs && qa.state !== 'working') {
    parts.push(total + (total === 1 ? ' question' : ' questions'))
    if (qa.answered) { parts.push(qa.answered + ' answered') }
  }
  return parts.join(' · ')
}

export default function QACard({ qa, name, onToast, folded }) {
  // The page itself is drawn once, by QAHost in the shell, so a card that folds cannot close it.
  function setOpen() { openQa(qa, name) }
  const page = null
  if (folded) {
    return (
      <>
        <button type="button" className="qa-fold" onClick={function (e) { e.stopPropagation(); setOpen(true) }}>
          <span>Q&amp;A</span> {qa.title}
        </button>
        {page}
      </>
    )
  }
  return (
    <>
      <button type="button" className="qa-card" onClick={function (e) { e.stopPropagation(); setOpen(true) }}>
        <span className="qa-title">{qa.title}</span>
        <span className="qa-sub">{status(qa)}</span>
        <span className="qa-open">{qa.state === 'closed' ? 'Read' : 'Answer'} →</span>
      </button>
      {page}
    </>
  )
}
