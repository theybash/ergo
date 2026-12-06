import { useEffect, useState } from 'react'
import { api, updateJob } from '../../data/api'
import './costmeter.css'

const count = (n) => Number(n || 0).toLocaleString()
const money = (n) => n == null ? 'Unknown' : '$' + Number(n).toFixed(2)
function Amount({ value }) {
  return <><strong>{money(value.estimated_usd)}</strong>{value.unpriced_records ? <span>+ unpriced usage</span> : null}
    <span>{count(value.input_tokens)} in · {count(value.output_tokens)} out</span></>
}
function Job({ job, onPause, pausing, pauseError, undo }) {
  return <li><div className="cost-row"><strong>{job.agent_name || job.agent || 'Unknown agent'}: {job.title}</strong><span>{money(job.estimated_usd)}{job.unpriced_records || job.unknown_runs ? ' + unknown' : ''}</span></div>
    <p>{job.runs} runs · {money(job.cost_per_run)} per run · {count(job.input_tokens)} input tokens</p>
    {job.expensive_runs.length ? <p className="cost-flag">{job.expensive_runs.length} {job.expensive_runs.length === 1 ? 'run' : 'runs'} above 300k input tokens or $1</p> : null}
    {job.unknown_runs ? <p>{job.unknown_runs} runs have no measured usage.</p> : null}
    {job.repeating && job.enabled === false ? <p>Paused{undo?.id === job.id ? <> · <button className="cost-action" type="button" disabled={!!pausing} onClick={() => onPause(job, undo.token)}>Undo</button></> : null}</p> : null}
    {job.repeating && job.enabled === true ? job.task_id ? <p>Managed with its task</p> :
      <button className="cost-action" type="button" disabled={!!pausing} onClick={() => onPause(job)}>{pausing === job.id ? 'Pausing…' : 'Pause future runs'}</button> : null}
    {pauseError?.id === job.id ? <p role="alert">{pauseError.text}</p> : null}
    {job.run_details.length ? <details><summary>Run costs</summary><ul>{job.run_details.map((run) => <li key={run.ts}>
      <div className="cost-row"><time>{new Date(run.ts * 1000).toLocaleString()}</time><span>{run.unknown ? 'Unknown' : money(run.estimated_usd) + (run.unpriced_records ? ' + unknown' : '')}</span></div>
      <p>{count(run.input_tokens)} input tokens{run.expensive ? ' · High cost' : ''}</p>
    </li>)}</ul></details> : null}
  </li>
}
export default function CostMeter({ view = 'personal' }) {
  const side = ['personal', 'work', 'all', 'demo'].includes(view) ? view : 'personal'
  const [loaded, setLoaded] = useState(null)
  const data = loaded?.side === side ? loaded.data : null
  const [error, setError] = useState('')
  const [revision, setRevision] = useState(0)
  const [pausing, setPausing] = useState(null)
  const [pauseError, setPauseError] = useState(null)
  const [undo, setUndo] = useState(null)
  useEffect(() => {
    if (!undo) { return }
    const timer = setTimeout(() => setUndo(null), 30000)
    return () => clearTimeout(timer)
  }, [undo])
  async function pause(job, token = null) {
    if (pausing) { return }
    setPausing(job.id)
    setPauseError(null)
    try {
      const saved = await updateJob(job.id, token ? { undo_pause: token } : { pause_future: true })
      if (saved.enabled !== !!token) { throw new Error('The job did not change. Try again.') }
      setUndo(saved.undo_pause_token ? { id: job.id, token: saved.undo_pause_token } : null)
      setLoaded(current => {
        if (current?.side !== side) { return current }
        const paused = rows => rows.map(row => row.id === job.id ? { ...row, enabled: saved.enabled } : row)
        return { ...current, data: { ...current.data, top_jobs: paused(current.data.top_jobs), repeating_jobs: paused(current.data.repeating_jobs) } }
      })
      setRevision(value => value + 1)
    } catch (err) {
      setPauseError({ id: job.id, text: err.message })
      if (err.status === 409 || err.status === 404) { setUndo(null); setRevision(value => value + 1) }
    }
    finally { setPausing(null) }
  }
  useEffect(() => {
    if (side === 'demo') { return }
    let live = true
    api('/api/costs?side=' + side).then((got) => { if (live) { setLoaded({ side, data: got }); setError('') } }).catch((err) => { if (live) { setError(err.message) } })
    return () => { live = false }
  }, [revision, side])
  if (side === 'demo') { return <section className="cost-meter" aria-label="Agent costs"><h2>Agent costs</h2><p>No real usage is shown in Demo.</p></section> }
  return <section className="cost-meter" aria-label="Agent costs">
    <div className="cost-row"><h2>Agent costs</h2><button type="button" onClick={() => setRevision(revision + 1)}>Refresh</button></div>
    <p className="cost-note">API-equivalent estimates. These are not subscription payments.</p>
    {error ? <p role="alert">Costs could not load: {error}</p> : null}
    {!data && !error ? <p>Reading local usage…</p> : null}
    {data ? <>
      <div className="cost-totals"><div><h3>Today</h3><Amount value={data.today} /></div><div><h3>This week</h3><Amount value={data.week} /></div></div>
      <details><summary>By day</summary><ul>{data.days.map((day) => <li key={day.day}><h3>{day.day}</h3><Amount value={day} /></li>)}</ul></details>
      <details><summary>By agent this week</summary><ul>{data.agents.map((agent) => <li key={agent.id}><h3>{agent.name}</h3><Amount value={agent} /></li>)}</ul></details>
      <h3>Top 10 costly jobs this week</h3>
      {data.top_jobs.length ? <ul>{data.top_jobs.map((job) => <Job key={job.id} job={job} onPause={pause} pausing={pausing} pauseError={pauseError} undo={undo} />)}</ul> : <p>No job runs recorded this week.</p>}
      <h3>Repeating jobs</h3>
      {data.repeating_jobs.length ? <ul>{data.repeating_jobs.map((job) => <Job key={job.id} job={job} onPause={pause} pausing={pausing} pauseError={pauseError} undo={undo} />)}</ul> : <p>No repeating jobs.</p>}
      <p className="cost-note">{data.note}</p>
    </> : null}
  </section>
}
