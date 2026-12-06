/* A task's activity on its card, and a box to talk about it ("i wanna
   track convo of a task"; he picked mock D, "Activity", after the design review). The daemon puts
   together the task's log, its reminders, his messages about it and the agent's answers
   (commandcenter/tasktalk.py). A message typed here goes to the same agent Prompt went to, with
   the same bracket, so it lands in this history by itself.

   The layout is Linear's issue page: a thin line joins the events, each event is one small grey
   row, a run of the same event folds into one row, and both sides of the talk are cards. The box
   sits on the bottom edge, outside the part that scrolls, so nothing shows under it. */
import { useEffect, useRef, useState } from 'react'
import cc from '../../data/api'
import Prose from '../chat/Prose'
import { start as startDictation } from '../../shell/dictation'
import './taskTalk.css'

const WAIT_MS = 120000
const POLL_MS = 4000
// An answer longer than this shows its first lines and Show more on the phone.
const LONG = 320

function when(seconds) {
  const d = new Date(seconds * 1000)
  const today = new Date().toDateString() === d.toDateString()
  const time = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false })
  return today ? 'Today ' + time : d.toLocaleDateString([], { day: 'numeric', month: 'short' }) + ' ' + time
}

function glyph(text) {
  if (/added this/.test(text)) return '+'
  if (/^(Done|Marked done)/.test(text)) return '✓'
  if (/^Moved/.test(text)) return '→'
  if (/^Dropped/.test(text)) return '×'
  return '·'
}

/* Runs of the same event become one row. Mode changes in a row count as one run, and the last
   one names it. */
function fold(rows) {
  const out = []
  for (const r of rows) {
    const key = r.kind !== 'event' ? null : /^Set to /.test(r.text) ? 'mode' : r.text + (r.due ? '>' : '')
    const prev = out[out.length - 1]
    if (key && prev && prev.key === key) { prev.items.push(r); continue }
    out.push(key ? { kind: 'group', key, items: [r] } : r)
  }
  return out
}

function Event({ g, open, onToggle }) {
  const last = g.items[g.items.length - 1]
  const many = g.items.length > 1
  const label = last.text + (last.due ? ' to ' + when(last.due) : '')
  return <>
    {/* A folded row opens with a tap anywhere on it; the chevron only shows that it can. */}
    <div className={'tt-ev' + (many ? ' tt-foldrow' : '')} {...(many ? { role: 'button', tabIndex: 0, 'aria-expanded': open, onClick: onToggle,
      onKeyDown: e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onToggle() } } } : {})}>
      <i aria-hidden="true">{glyph(last.text)}</i>
      <span><b>{label}</b>{many ? (g.key === 'mode' ? ' · changed ' : ' · ') + g.items.length + ' times · last ' : ' · '}<span className="tt-when">{when(last.at)}</span></span>
      {many ? <span className="tt-fold" aria-hidden="true">{open ? '⌃' : '⌄'}</span> : null}
    </div>
    {many && open ? g.items.slice(0, -1).map((r, i) => <div key={i} className="tt-ev tt-sub"><i aria-hidden="true">·</i><span>{r.text}{r.due ? ' to ' + when(r.due) : ''} · <span className="tt-when">{when(r.at)}</span></span></div>) : null}
  </>
}

/* The first whole paragraphs of a long answer, never ending on a heading or a line that leads
   into a list, so the preview never shows a title with nothing under it. */
function preview(text) {
  const parts = text.split(/\n\s*\n/)
  const keep = []
  let n = 0
  for (const p of parts) {
    if (keep.length && n + p.length > LONG) break
    keep.push(p); n += p.length
  }
  while (keep.length > 1 && /(^#|:\s*$|^\*\*[^*]+\*\*:?\s*$)/.test(keep[keep.length - 1].trim())) keep.pop()
  let out = keep.join('\n\n')
  if (out.length > LONG + 120) out = out.slice(0, LONG).replace(/\s+\S*$/, '') + '...'
  return out
}

function Answer({ r, agent, wide }) {
  const [more, setMore] = useState(false)
  const long = !wide && r.text.length > LONG
  return <div className="tt-card">
    <p className="tt-h"><b>{r.agent}</b> · {when(r.at)}</p>
    <Prose text={long && !more ? preview(r.text) : r.text} agent={agent} className="tt-prose" />
    {long ? <button type="button" className="tt-more" onClick={() => setMore(!more)}>{more ? 'Show less' : 'Show more'}</button> : null}
  </div>
}

const MIC = <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3" /><path d="M5 11a7 7 0 0 0 14 0M12 18v3" /></svg>

/* head: the title and details, scrolled with the activity. showDone: Done beside the box when the
   box is empty (the phone); the laptop has Done in its side column. */
export default function TaskTalk({ task, canReply, onDone, showDone, wide, children }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [text, setText] = useState('')
  const [sent, setSent] = useState([])        // his messages not yet in the history
  const [waitUntil, setWaitUntil] = useState(0)
  const [busy, setBusy] = useState(false)
  const [open, setOpen] = useState({})
  const [dict, setDict] = useState(null)      // { final, draft } while the microphone listens
  const capture = useRef(null)
  const box = useRef(null)
  const scroller = useRef(null)

  useEffect(() => {
    let alive = true
    async function load() {
      try {
        const got = await cc.api('/api/tasks/' + task.id + '/history')
        if (!alive) return
        setData(got)
        setSent(s => s.filter(m => !got.rows.some(r => r.kind === 'his' && r.text === m.text)))
      } catch (e) { if (alive) setError(e.message) }
    }
    load()
    const waiting = waitUntil > Date.now()
    const timer = waiting ? window.setInterval(function () {
      if (Date.now() > waitUntil) { window.clearInterval(timer); return }
      load()
    }, POLL_MS) : null
    window.addEventListener('focus', load)
    return () => { alive = false; if (timer) window.clearInterval(timer); window.removeEventListener('focus', load) }
  }, [task.id, waitUntil])

  useEffect(() => () => {
    const take = capture.current
    capture.current = null
    take?.controller.abort()
    if (!take?.finishing) take?.handle?.cancel()
  }, [])

  function grow(el) {
    if (!el) return
    el.style.height = 'auto'
    el.style.height = Math.min(el.scrollHeight, 140) + 'px'
  }

  async function deliver(words) {
    if (!words || busy || !data) return
    const submitted = text
    setBusy(true); setError('')
    const about = task.agent === 'owner' ? `[About his own task ${task.id}: ${task.title}]` : `[About task ${task.id}: ${task.title}]`
    try {
      const r = await cc.send(data.agent, about + '\n\n' + words, true)
      if (r.outcome === 'failed') throw new Error('The daemon could not deliver that.')
      setSent(s => [...s, { text: words, at: Date.now() / 1000 }])
      setText(value => value === submitted ? '' : value)
      window.setTimeout(() => grow(box.current), 0)
      setWaitUntil(Date.now() + WAIT_MS)
      window.setTimeout(() => { const el = scroller.current; if (el) el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' }) }, 50)
    } catch (err) { setError(err.message) }
    finally { setBusy(false) }
  }

  function listen() {
    if (capture.current) return
    setError('')
    const take = { controller: new AbortController(), handle: null, requested: null, finishing: false }
    capture.current = take
    function failed(error) {
      if (capture.current !== take) return
      capture.current = null
      setDict(null)
      setError(error?.message || 'Dictation did not start.')
    }
    let begun
    try {
      begun = startDictation({
        ready() {},
        text(final, draft) {
          if (capture.current === take) setDict(d => d && { final, draft })
        },
        level() {},
        note(t) { if (capture.current === take) setError(t) },
      }, take.controller.signal)
    } catch (error) { failed(error); return }
    setDict({ final: '', draft: '' })
    begun.then(handle => {
      if (capture.current !== take) { handle.cancel(); return }
      take.handle = handle
      if (take.requested !== null) stopListening(take.requested)
    }, failed)
  }

  /* A tap to keep or send waits for the microphone when it is starting. */
  async function stopListening(send) {
    const take = capture.current
    if (!take || take.finishing) return
    if (!take.handle) { take.requested = send; return }
    take.finishing = true
    let said
    try {
      said = (await take.handle.done()).trim()
    } catch (error) {
      if (capture.current === take) setError(error?.message || 'Dictation did not finish.')
      said = ''
    }
    const next = [text.trim(), said].filter(Boolean).join(' ')
    if (capture.current === take) {
      capture.current = null
      setDict(null)
    } else if (!send) {
      return
    }
    if (send) { deliver(next); return }
    setText(next)
    window.setTimeout(() => { grow(box.current); box.current?.focus() }, 0)
  }

  function submit(e) {
    e.preventDefault()
    if (dict) { stopListening(true); return }
    deliver(text.trim())
  }

  const rows = fold((data?.rows || []).concat(sent.map(m => ({ ...m, kind: 'his', pending: true }))))
  const last = rows[rows.length - 1]
  const thinking = waitUntil > Date.now() && last && last.kind === 'his'
  const shown = dict ? [text.trim(), dict.final, dict.draft].filter(Boolean).join(' ') : text
  const typed = !!shown.trim()
  return <>
    <div className="toolview-body tt-scroll" ref={scroller}>
      {children}
      <section className="tt" aria-label="Task activity">
        <p className="tt-label">Activity</p>
        {!data && !error ? <div className="tt-ev"><i aria-hidden="true">·</i><span>Loading...</span></div> : null}
        <div className="tt-line">
          {rows.map((r, i) => r.kind === 'group'
            ? <Event key={i} g={r} open={!!open[i]} onToggle={() => setOpen({ ...open, [i]: !open[i] })} />
            : r.kind === 'his'
              ? <div key={i} className={'tt-card' + (r.pending ? ' tt-pending' : '')}>
                <p className="tt-h"><b>You</b> · {when(r.at)}</p>
                <p className="tt-said">{r.text}</p>
              </div>
              : <Answer key={i} r={r} agent={data?.agent} wide={wide} />)}
          {thinking ? <div className="tt-ev"><i aria-hidden="true">·</i><span>{data?.agent_name} is answering...</span></div> : null}
        </div>
        {error ? <p className="tt-error" role="alert">{error}</p> : null}
      </section>
    </div>
    {canReply ? <form className="tt-box" onSubmit={submit}>
      <textarea ref={box} rows="1" value={shown} readOnly={!!dict}
        placeholder={dict ? 'Listening...' : 'Reply to ' + (data?.agent_name || task.owner_name || '') + '...'}
        onChange={e => { setText(e.target.value); grow(e.target) }}
        onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey && window.matchMedia('(min-width: 900px)').matches) submit(e) }} />
      <div className="tt-row">
        <span className="tt-sp" />
        {dict
          ? <button type="button" className="tt-mic on" aria-label="Stop dictation" onClick={() => stopListening(false)}>{MIC}</button>
          : <button type="button" className="tt-mic" aria-label="Dictate" onClick={listen}>{MIC}</button>}
        {typed || dict
          ? <button type="submit" className="tt-send" disabled={busy} aria-label="Send">↑</button>
          : showDone ? <button type="button" className="tt-done" onClick={onDone}>Done</button> : null}
      </div>
    </form> : null}
  </>
}
