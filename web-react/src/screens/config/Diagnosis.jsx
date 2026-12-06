/* Phone diagnosis, inside Config. What the phone and the page saw: each return to the app with its
   measured delays, each native call with its steps, and every raw event. Fixed event names and
   numbers only; a missing step stays Unknown. See docs/diagnosis.md.

   Opened from its folded heading in Config, so nothing is fetched until he asks. */

import { useEffect, useState } from 'react'
import { api } from '../../data/api'
import { captureDiagnosis } from '../../shell/diagnosis'
import './diagnosis.css'

const NAMES = {
  ncall_ring_ready: 'Ring prepared', ncall_answer: 'Answer tapped', ncall_offer_sent: 'Offer sent',
  ncall_answer_set: 'Answer set', ncall_connected: 'Connected', ncall_first_speech: 'First words',
  ncall_hangup: 'Hung up', ncall_failed: 'Failed', ncall_drop: 'Dropped',
}
const STAGES = ['', 'door', 'peer connection', 'offer', 'offer to daemon', 'answer set', 'connection', 'data channel', 'nothing prepared']
const REASONS = ['hang up', 'failed', 'channel closed', 'other']

function ms(value) { return Math.round(value) + ' ms' }
function label(event) { return NAMES[event] || event.replaceAll('_', ' ') }

function NativeCall({ call }) {
  return <li>
    <strong>{new Date(call.at * 1000).toLocaleString()}</strong>
    <span className="dg-dim">{call.failed_stage != null ? ' failed at ' + (STAGES[call.failed_stage] || call.failed_stage) : call.answered ? '' : ' not answered'}</span>
    <ol className="dg-steps">{call.steps.map(function (step, i) {
      return <li key={i}>
        <span className="dg-offset">{step.offset_ms >= 0 ? '+' : ''}{ms(step.offset_ms)}</span>
        <span>{label(step.event)}</span>
        {step.fields.duration_ms !== undefined ? <span className="dg-dim">{ms(step.fields.duration_ms)}</span> : null}
        {step.event === 'ncall_hangup' && step.fields.reason !== undefined ? <span className="dg-dim">{REASONS[step.fields.reason] || 'other'}</span> : null}
        {step.event === 'ncall_failed' && step.fields.stage !== undefined ? <span className="dg-dim">{STAGES[step.fields.stage] || step.fields.stage}</span> : null}
      </li>
    })}</ol>
  </li>
}

export default function Diagnosis() {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)

  async function load() {
    try { setData(await api('/api/diagnosis')); setError('') }
    catch (e) { setError(e.message) }
  }
  useEffect(function () {
    let live = true
    api('/api/diagnosis').then(function (result) { if (live) { setData(result); setError('') } })
      .catch(function (e) { if (live) { setError(e.message) } })
    return function () { live = false }
  }, [])

  async function capture(phone) {
    setBusy(true); setMessage('')
    try {
      if (phone) {
        await api('/api/diagnosis/request', 'POST', {})
        setMessage('Asked the phone. An offline phone misses the ask.')
      } else {
        await captureDiagnosis()
        setMessage('This device sent its events.')
      }
      await load()
    } catch (e) { setError(e.message) }
    finally { setBusy(false) }
  }

  return <div className="dg">
    <div className="dg-buttons">
      <button type="button" className="btn sm quiet" disabled={busy} onClick={function () { capture(false) }}>Capture this device</button>
      <button type="button" className="btn sm quiet" disabled={busy} onClick={function () { capture(true) }}>Ask the phone</button>
      <button type="button" className="btn sm quiet" disabled={busy} onClick={load}>Refresh</button>
    </div>
    {error ? <p className="cf-note" role="alert">{error}</p> : null}
    {message ? <p className="cf-note" role="status">{message}</p> : null}
    {data ? <>
      {!data.events.length ? <p className="cf-note">No phone events yet. The next Android build sends them.</p> : null}

      {(data.native_calls || []).length ? <>
        <h3 className="dg-head">Native calls</h3>
        <ol className="dg-list">{data.native_calls.map(function (call) { return <NativeCall key={call.id} call={call} /> })}</ol>
      </> : null}

      {(data.episodes || []).length ? <>
        <h3 className="dg-head">Returns to the app</h3>
        <ol className="dg-list">{data.episodes.map(function (item) {
          return <li key={item.id}>
            <strong>{item.summary}</strong>
            <dl>
              <div><dt>Phone time</dt><dd>{new Date(item.at * 1000).toLocaleString()}</dd></div>
              <div><dt>Page drawn</dt><dd>{item.ready ? ms(item.ready.offset_ms) + (item.ready.uncertainty_ms != null ? ' ±' + Math.round(item.ready.uncertainty_ms) : '') : 'Unknown'}</dd></div>
              <div><dt>Daemon reply</dt><dd>{item.daemon_reply ? 'Received' : 'Unknown'}</dd></div>
            </dl>
            <details><summary>Timeline</summary><ol className="dg-steps">{item.timeline.map(function (row) {
              return <li key={row.seq}>
                <span className="dg-offset">+{ms(row.offset_ms)}</span>
                <span>{label(row.event)}</span>
                {row.fields.duration_ms !== undefined ? <span className="dg-dim">{ms(row.fields.duration_ms)}</span> : null}
                {row.fields.daemon_ms !== undefined ? <span className="dg-dim">daemon {ms(row.fields.daemon_ms)}</span> : null}
                {row.fields.status !== undefined ? <span className="dg-dim">{row.fields.status || 'no reply'}</span> : null}
              </li>
            })}</ol></details>
          </li>
        })}</ol>
      </> : null}

      {data.events.length ? <details className="dg-all"><summary>All events</summary>
        <ol className="dg-steps">{data.events.slice(0, 150).map(function (row) {
          return <li key={row.install + row.process + row.seq}>
            <span className="dg-offset">{new Date(row.at * 1000).toLocaleTimeString()}</span>
            <span>{label(row.event)}</span>
            {Object.entries(row.fields).filter(function (kv) { return kv[0] !== 'resume_id' }).map(function (kv) {
              return <span key={kv[0]} className="dg-dim">{kv[0].replaceAll('_', ' ')} {Math.round(kv[1] * 100) / 100}</span>
            })}
          </li>
        })}</ol>
      </details> : null}
      {data.events.length ? <p className="cf-note">{data.note} Kept {data.retention_days} days.</p> : null}
    </> : null}
  </div>
}
