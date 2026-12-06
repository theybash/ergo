import { useEffect, useState } from 'react'
import cc from '../../data/api'
import useTasks, { merge } from '../../data/tasksStore'
import { onTasks, subscribe, lastInboxChange } from '../../data/fleetStore'
import './taskReminders.css'

const MODES = [['ring', 'Alarm'], ['note', 'Notify'], ['off', 'Silent']]
function localTime(seconds) {
  const d = new Date(seconds * 1000)
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
}
function pickerValue(row, task) {
  const now = Date.now() / 1000
  return { id: row?.id || null, value: localTime(row?.due || (task.due > now ? task.due : now + 3600)), min: localTime(now + 60) }
}
function openPicker(input) {
  if (!input) return
  input.focus()
  // WebViews without showPicker still display the editable date and time field.
  try { input.showPicker?.() } catch { /* The browser may require another tap. */ }
}
function showTime(seconds) {
  return new Date(seconds * 1000).toLocaleString([], { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
}
function Icon({ mode }) {
  return <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    {mode === 'ring' ? <><circle cx="12" cy="13" r="8" /><path d="M12 9v4l2 2M5 3 2 6M19 3l3 3" /></>
      : mode === 'note' ? <><path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9" /><path d="M10 21h4" /></>
        : <path d="M6 8a6 6 0 0 1 9-5M18 11c.3 4 3 6 3 6H8M10 21h4M3 3l18 18" />}
  </svg>
}

export default function TaskReminders({ task, history }) {
  const store = useTasks()
  const current = store.list.find(t => t.id === task.id) || task
  const mode = current.reminder_mode || current.reminder_kind || (current.alarms_off ? 'note' : /notify_owner|quiet task|\bno alarms?\b|\bnever (?:an? )?alarm|\bnot an? alarm/i.test(current.brief || '') ? 'note' : /\b(?:set_)?alarms?\b/i.test(current.brief || '') ? 'ring' : 'note')
  const [rows, setRows] = useState(null)
  const [editor, setEditor] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [revision, setRevision] = useState(0)
  useEffect(() => {
    let alive = true, request = 0, inbox = lastInboxChange()
    async function load() {
      const version = ++request
      try {
        const result = await cc.api('/api/phone/alarms')
        if (alive && version === request) setRows(result.items.filter(r => r.task === task.id))
      } catch (e) { if (alive && version === request) setError(e.message) }
    }
    load()
    const stopTasks = onTasks(load)
    const stopInbox = subscribe(() => { const next = lastInboxChange(); if (next !== inbox) { inbox = next; load() } })
    window.addEventListener('focus', load)
    return () => { alive = false; stopTasks(); stopInbox(); window.removeEventListener('focus', load) }
  }, [task.id, revision])

  function edit(row) {
    setEditor(pickerValue(row, current))
    setError('')
  }
  async function choose(value) {
    if (busy || value === mode) return
    setBusy(true); setError('')
    try {
      merge(await cc.api('/api/tasks/' + task.id + '/reminder', 'POST', { mode: value }))
      setRevision(n => n + 1)
      if (value === 'ring') edit(null)
      else setEditor(null)
    } catch (e) { setError(e.message) }
    finally { setBusy(false) }
  }
  async function save(e) {
    e.preventDefault()
    setBusy(true); setError('')
    try {
      await cc.api('/api/tasks/' + task.id + (editor.id ? '/alarm_move' : '/alarm'), 'POST',
        { alarm_id: editor.id, due: new Date(editor.value).getTime() / 1000 })
      setEditor(null); setRevision(n => n + 1)
    } catch (err) { setError(err.message) }
    finally { setBusy(false) }
  }
  async function remove(row) {
    setBusy(true); setError('')
    try {
      await cc.api('/api/tasks/' + task.id + '/alarm_remove', 'POST', { alarm_id: row.id })
      if (editor?.id === row.id) setEditor(null)
      setRevision(n => n + 1)
    } catch (e) { setError(e.message) }
    finally { setBusy(false) }
  }
  const upcoming = (rows || []).filter(r => r.kind === 'alarm' && r.state === 'upcoming')
  return <section className="tr-reminders" aria-label="Task reminders">
    <div className="tr-segment" role="group" aria-label="Reminder mode">
      {MODES.map(([value, label]) => <button key={value} type="button" aria-pressed={mode === value}
        className={mode === value ? 'on tr-' + value : ''} disabled={busy} onClick={() => choose(value)}>
        <Icon mode={value} />{label}</button>)}
    </div>
    {rows && mode === 'ring' && !upcoming.length ? <p className="tr-empty">No alarm booked yet</p> : null}
    {rows && mode !== 'ring' && !rows.length && !history ? <p className="tr-empty">No reminders</p> : null}
    {/* With the history on the card, past reminders show there; only alarms still to ring stay here. */}
    {(rows || []).filter(row => !history || (row.kind === 'alarm' && row.state === 'upcoming')).map(row => <div key={row.kind + row.id} className={'tr-row' + (row.state === 'upcoming' ? '' : ' tr-past')}>
      {row.kind === 'alarm' && row.state === 'upcoming'
        ? <button type="button" className="tr-time" disabled={busy} onClick={() => edit(row)} aria-label={'Edit alarm ' + showTime(row.due)}>{showTime(row.due)}</button>
        : <span>{showTime(row.due)}</span>}
      <span className="tr-state">{row.kind === 'note' ? 'Notification · ' : ''}{row.state}</span>
      {row.kind === 'alarm' && row.state === 'upcoming' ? <button type="button" className="tr-remove" disabled={busy}
        aria-label={'Remove alarm ' + showTime(row.due)} onClick={() => remove(row)}>×</button> : null}
    </div>)}
    {editor ? <form className="tr-editor" onSubmit={save}>
      <label htmlFor={'alarm-time-' + task.id}>{editor.id ? 'Move alarm' : 'Alarm time'}</label>
      <input id={'alarm-time-' + task.id} type="datetime-local" required ref={openPicker} value={editor.value}
        min={editor.min} onChange={e => setEditor({ ...editor, value: e.target.value })} />
      <div><button type="submit" disabled={busy}>Save</button><button type="button" disabled={busy} onClick={() => setEditor(null)}>Cancel</button></div>
    </form> : mode === 'ring' ? <button type="button" className="tr-add" disabled={busy} onClick={() => edit(null)}>Add alarm</button> : null}
    {error ? <p className="tr-error" role="alert">{error}</p> : null}
  </section>
}
