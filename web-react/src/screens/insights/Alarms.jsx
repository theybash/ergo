import { useCallback, useEffect, useState } from 'react'
import { api } from '../../data/api'
import Swipe from '../../primitives/Swipe'
import { onTasks, subscribe, lastInboxChange } from '../../data/fleetStore'
import useBackClose from '../../shell/useBackClose'

function Time({ due }) {
  const date = new Date(due * 1000)
  const parts = date.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', hour12: true }).split(' ')
  return <time className="alarm-big" dateTime={date.toISOString()}>{parts[0]}<small>{parts[1]}</small></time>
}
function relative(due, now) {
  const minutes = Math.max(1, Math.ceil((due - now) / 60))
  const hours = Math.floor(minutes / 60)
  return 'in ' + (hours ? hours + ' h' + (minutes % 60 ? ' ' : '') : '') + (minutes % 60 || !hours ? minutes % 60 + ' min' : '')
}
function day(due, now) {
  const date = new Date(due * 1000), today = new Date(now * 1000), yesterday = new Date(now * 1000)
  yesterday.setDate(yesterday.getDate() - 1)
  if (date.toDateString() === today.toDateString()) return 'Today'
  if (date.toDateString() === yesterday.toDateString()) return 'Yesterday'
  return date.toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short' }).replace(',', '')
}
function localTime(due) {
  const date = new Date(due * 1000)
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
}
function picker(row, action) {
  const at = Date.now() / 1000
  return { action, value: localTime(row.due > at ? row.due : at + 3600), min: localTime(at + 60) }
}
function focusPicker(input) {
  if (!input) return
  input.focus()
  try { input.showPicker?.() } catch { /* An extra tap opens it on some browsers. */ }
}
function Icon({ kind }) {
  return <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    {kind === 'again' ? <path d="M4 12a8 8 0 1 0 2.5-5.8M4 4v5h5" />
      : kind === 'note' ? <><path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9" /><path d="M10 21h4" /></>
        : <><circle cx="12" cy="13" r="8" /><path d="M12 9v4l2 2M5 3 2 6M19 3l3 3" /></>}
  </svg>
}

/* What happened to an alarm or a notification, in words, under the sheet's label. */
function said(row, now) {
  const kind = row.kind === 'note' ? 'Notification' : 'Alarm'
  const what = {
    upcoming: 'rings ' + (row.due > now ? relative(row.due, now) : 'now'), rang: 'rang, not stopped on the phone',
    stopped: 'rang and was stopped', cancelled: 'cancelled', posted: 'sent', dismissed: 'sent and swiped away',
    cleared: 'sent, then cleared',
  }[row.state] || row.state
  const task = row.task_open === false ? ' The task is closed.' : row.alarms_off ? ' Alarms are off for this task.' : ''
  return kind + ' ' + what + '.' + task
}

/* keep(agent id) filters the rows by who set them; onAgents hears which agents the rows hold, for
   the filter's checkboxes. A row with no agent is Ergo's own. */
function alarmAgent(row) { return row.by || 'ergo' }

export default function Alarms({ keep, onAgents }) {
  const [all, setItems] = useState([])
  const items = keep ? all.filter(function (r) { return keep(alarmAgent(r)) }) : all
  useEffect(function () {
    if (!onAgents) { return }
    const seen = new Map()
    for (const r of all) { if (!seen.has(alarmAgent(r))) { seen.set(alarmAgent(r), r.agent_name || alarmAgent(r)) } }
    onAgents([...seen].map(function ([id, name]) { return { id, name } }))
  }, [all, onAgents])
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState('')
  const [now, setNow] = useState(() => Date.now() / 1000)
  const [selected, setSelected] = useState(null)
  const [editor, setEditor] = useState(null)
  function close() { setSelected(null); setEditor(null) }
  useBackClose(!!selected, close)
  const refresh = useCallback(async function () {
    try {
      const data = await api('/api/phone/alarms')
      setItems(data.items || [])
      setNow(Date.now() / 1000)
      setError('')
    } catch (e) { setError(e.message) }
    finally { setLoading(false) }
  }, [])
  useEffect(function () {
    // Fetch the current list when this screen opens.
    // eslint-disable-next-line react/set-state-in-effect
    refresh()
    const off = onTasks(refresh)
    let last = lastInboxChange()
    const offInbox = subscribe(function () {
      const next = lastInboxChange()
      if (next !== last) { last = next; refresh() }
    })
    const visible = function () { if (document.visibilityState === 'visible') refresh() }
    window.addEventListener('focus', refresh)
    document.addEventListener('visibilitychange', visible)
    return function () { off(); offInbox(); window.removeEventListener('focus', refresh); document.removeEventListener('visibilitychange', visible) }
  }, [refresh])

  async function act(row, action, due) {
    if (busy) return
    setBusy(row.id); setError('')
    try {
      if (action === 'book') {
        // Turning a cancelled alarm back on is an explicit choice to allow alarms.
        await api('/api/tasks/' + row.task + '/reminder', 'POST', { mode: 'ring' })
        await api('/api/tasks/' + row.task + '/alarm', 'POST', { due })
      } else if (action === 'move') {
        await api('/api/tasks/' + row.task + '/alarm_move', 'POST', { alarm_id: row.id, due })
      } else {
        await api(action === 'quiet' ? '/api/phone/alarms/quiet-task' : '/api/phone/alarm/' + row.id + '/cancel', 'POST',
          action === 'quiet' ? { task_id: row.task } : {})
      }
      close()
      await refresh()
    } catch (e) { setError(e.message) }
    finally { setBusy('') }
  }
  function pick(row, action) {
    setSelected(row)
    setEditor(picker(row, action))
    setError('')
  }
  // A cancelled alarm stays in Next only while its task is open: one for a closed task can never
  // ring again, and its switch could do nothing.
  // Once its task has a live alarm again, the cancelled row goes, so its switch cannot book a
  // second one (three taps booked three 11:00 alarms, 9 November 2026).
  const live = new Set(items.filter(r => r.kind === 'alarm' && r.state === 'upcoming').map(r => r.task))
  const next = items.filter(r => r.kind === 'alarm' && (r.state === 'upcoming' || r.state === 'cancelled' && r.due > now && r.task && r.task_open && !live.has(r.task)))
    .sort((a, b) => a.due - b.due)
  // An alarm whose time passed in the last half hour and that the phone has not reported stopped
  // is ringing now, and goes on top ("alarms are ringing and I can only
  // see one"; Scout's 22:34 alarm rang while it sat under Earlier).
  const ringing = items.filter(r => r.kind === 'alarm' && r.state === 'rang' && r.due <= now && now - r.due < 1800)
    .sort((a, b) => b.due - a.due)
  const earlier = items.filter(r => !next.includes(r) && !ringing.includes(r)).sort((a, b) => b.due - a.due)
  const groups = []
  for (const row of earlier) {
    const key = day(row.due, now)
    if (groups.at(-1)?.key !== key) groups.push({ key, rows: [] })
    groups.at(-1).rows.push(row)
  }
  function rowView(row, future) {
    const on = row.state === 'upcoming'
    const line = [row.label || row.title, row.agent_name, future ? relative(row.due, now) : ''].filter(Boolean).join(' · ')
    const body = <><Time due={row.due} /><span className="alarm-label" title={line}>{line}</span></>
    const article = <article className={'alarm-row' + (!on ? ' alarm-past' : '')} key={row.kind + row.id}>
      {/* Every row opens its sheet ("clicking task does nothing"): the actions it has, or what it was. */}
      <button className="alarm-open" type="button" onClick={() => { setSelected(row); setEditor(null); setError('') }} aria-label={'Open ' + (row.label || row.title || 'alarm')}>{body}</button>
      {future ? <button className={'alarm-switch' + (on ? ' on' : '')} type="button" role="switch" aria-checked={on}
        aria-label={(on ? 'Cancel ' : 'Enable ') + (row.label || row.title || 'alarm')} disabled={!!busy || !on && (!row.task || !row.task_open)}
        onClick={() => act(row, on ? 'cancel' : 'book', row.due)} />
        : row.kind === 'alarm' && row.state === 'cancelled' && row.task && row.task_open
          ? <button className="alarm-again" type="button" disabled={!!busy} aria-label={'Book again: ' + (row.label || row.title)} onClick={() => pick(row, 'book')}><Icon kind="again" /></button>
          : <span className="alarm-status" title={row.kind === 'note' ? 'Notification · ' + row.state : row.state} aria-label={row.kind === 'note' ? 'Notification · ' + row.state : row.state}><Icon kind={row.kind} /></span>}
    </article>
    // An alarm that is off swipes off the list ("gove me an option to
    // swipe off a disabled alarm"). One still to ring is turned off first, with its switch.
    return row.kind === 'alarm' && !on ? <Swipe key={row.kind + row.id} label="Remove" onDone={() => forget(row)}>{article}</Swipe> : article
  }
  async function forget(row) {
    setItems(list => list.filter(r => r !== row))
    try { await api('/api/phone/alarm/' + row.id + '/forget', 'POST', {}) } catch (e) { setError(e.message) }
    refresh()
  }
  return <div className="alarm-list">
    {error ? <p className="alarm-error" role="alert">{error}</p> : null}
    <div className="alarm-columns">
      <section className="alarm-next"><h2 className="alarm-title">Alarms</h2>
        {loading ? <p className="tp-empty">Loading alarms.</p> : null}
        {!loading && !error && !all.length ? <p className="tp-empty">No alarms or notifications.</p> : null}
        {!loading && !error && all.length > 0 && !items.length ? <p className="tp-empty">Nothing from the agents you picked.</p> : null}
        {ringing.length ? <h3 className="alarm-section alarm-ringing">Ringing</h3> : null}
        {ringing.map(row => <article className="alarm-row alarm-ring" key={'ring' + row.id}>
          <button className="alarm-open" type="button" onClick={() => { setSelected(row); setEditor(null); setError('') }} aria-label={'Open ' + (row.label || row.title || 'alarm')}><Time due={row.due} /><span className="alarm-label">{[row.label || row.title, row.agent_name].filter(Boolean).join(' · ')}</span></button>
          <span className="alarm-status" aria-label="Ringing"><Icon kind="alarm" /></span>
        </article>)}
        <h3 className="alarm-section">Next</h3>
        {next.map(row => rowView(row, true))}
        {!loading && items.length > 0 && !next.length ? <p className="tp-empty">No upcoming alarms.</p> : null}
      </section>
      <section className="alarm-earlier"><h2 className="alarm-title">Earlier</h2>
        {groups.map(group => <div key={group.key}><h3 className="alarm-section">{group.key}</h3>{group.rows.map(row => rowView(row, false))}</div>)}
      </section>
    </div>
    {selected ? <div className="alarm-scrim" onClick={close}>
      <section className="alarm-sheet" role="dialog" aria-modal="true" aria-label="Alarm" onClick={e => e.stopPropagation()}>
        <div className="alarm-grab" />
        <button className="alarm-close" type="button" aria-label="Close alarm" onClick={close}>×</button>
        <Time due={selected.due} />
        <p className="alarm-sheet-label">{selected.label || selected.title}<br />{selected.agent_name}{selected.due > now ? ' · ' + relative(selected.due, now) : ''}</p>
        <p className="alarm-sheet-state">{said(selected, now)}</p>
        {editor ? <form className="alarm-editor" onSubmit={e => { e.preventDefault(); act(selected, editor.action, new Date(editor.value).getTime() / 1000) }}>
          <label htmlFor="alarm-date">{editor.action === 'move' ? 'Change time' : 'Book again'}</label>
          <input id="alarm-date" type="datetime-local" required ref={focusPicker} min={editor.min} value={editor.value} onChange={e => setEditor({ ...editor, value: e.target.value })} />
          <div><button type="submit" disabled={!!busy}>Save</button><button type="button" disabled={!!busy} onClick={() => setEditor(null)}>Cancel</button></div>
        </form> : <div className="alarm-group">
          {selected.task && selected.task_open ? <button className="alarm-change" type="button" disabled={!!busy} onClick={() => pick(selected, selected.state === 'upcoming' ? 'move' : 'book')}>{selected.state === 'upcoming' ? 'Change time' : 'Book again'}</button> : null}
          {selected.state === 'upcoming' ? <button type="button" disabled={!!busy} onClick={() => act(selected, 'cancel')}>Cancel this alarm</button> : null}
          {selected.task && selected.task_open && !selected.alarms_off ? <button type="button" disabled={!!busy} onClick={() => act(selected, 'quiet')}>No alarms for this task</button> : null}
        </div>}
        {error ? <p className="alarm-error" role="alert">{error}</p> : null}
      </section>
    </div> : null}
  </div>
}
