/* Filter by agent ("Give me a filter per agent. Checkboxes. Clear
   filters option", on Feed, Tasks and Alarms). One quiet "Filter" word in the screen's header;
   a tap opens a sheet of checkboxes, one per agent that has something on this screen. Nothing
   ticked shows everything. The ticks are kept per screen on this device. */

import { useState } from 'react'
import { createPortal } from 'react-dom'
import useBackClose from '../shell/useBackClose'
import './agentFilter.css'

function load(key) {
  try { const v = JSON.parse(localStorage.getItem('cc-filter:' + key) || '[]'); return Array.isArray(v) ? v : [] } catch { return [] }
}

/* [picked ids, set them, keep(id)]. keep is true for every id while nothing is picked. */
export function useAgentFilter(key) {
  const [picked, setPicked] = useState(function () { return load(key) })
  function set(next) {
    setPicked(next)
    try { localStorage.setItem('cc-filter:' + key, JSON.stringify(next)) } catch { /* private mode */ }
  }
  const keep = function (id) { return !picked.length || picked.includes(id) }
  return [picked, set, keep]
}

/* options: [{id, name}], one per agent on the screen. A picked agent with nothing on the screen
   stays listed, so it can be unticked. */
export default function AgentFilter({ options, picked, onChange, icon }) {
  const [open, setOpen] = useState(false)
  useBackClose(open, function () { setOpen(false) })
  const names = new Map(options.map(function (o) { return [o.id, o.name] }))
  const rows = [...options]
  for (const id of picked) { if (!names.has(id)) { rows.push({ id, name: id }) } }
  rows.sort(function (a, b) { return a.name.localeCompare(b.name) })
  const count = picked.length

  function flip(id) {
    onChange(picked.includes(id) ? picked.filter(function (x) { return x !== id }) : [...picked, id])
  }

  return (
    <>
      <button type="button" className={'af-open' + (icon ? ' af-icon' : '') + (count ? ' on' : '')} aria-haspopup="dialog"
        aria-label={count ? 'Filter, ' + count + ' agents picked' : 'Filter by agent'}
        onClick={function () { setOpen(true) }}>
        {icon ? (
          <svg viewBox="0 0 20 20" width="20" height="20" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round">
            <path d="M3 5.5h14M5.5 10h9M8 14.5h4" />
          </svg>
        ) : 'Filter'}{count ? <i>{count}</i> : null}
      </button>
      {open ? createPortal(
        <div className="af-scrim" onClick={function () { setOpen(false) }}>
          <section className="af-sheet" role="dialog" aria-modal="true" aria-label="Filter by agent"
            onClick={function (e) { e.stopPropagation() }}>
            <div className="af-grab" />
            <div className="af-top">
              <button type="button" className="af-clear" disabled={!count} onClick={function () { onChange([]) }}>Clear filters</button>
              <b>Agents</b>
              <button type="button" className="af-done" onClick={function () { setOpen(false) }}>Done</button>
            </div>
            <div className="af-scroll">
            {rows.length ? (
              <ul className="af-list">
                {rows.map(function (o) {
                  const on = picked.includes(o.id)
                  return (
                    <li key={o.id}>
                      <label className={on ? 'on' : ''}>
                        <input type="checkbox" checked={on} onChange={function () { flip(o.id) }} />
                        <span className="af-box" aria-hidden="true" />
                        <span className="af-name">{o.name}</span>
                      </label>
                    </li>
                  )
                })}
              </ul>
            ) : <p className="af-none">Nothing here to filter yet.</p>}
            </div>
          </section>
        </div>, document.body
      ) : null}
    </>
  )
}

/* The options for a list: one per agent id that appears, named from the fleet. */
export function agentOptions(ids, byId, names) {
  const seen = new Map()
  for (const id of ids) {
    if (!id || seen.has(id)) { continue }
    const a = byId && byId.get(id)
    seen.set(id, (names && names[id]) || (a && a.name) || id)
  }
  return [...seen].map(function ([id, name]) { return { id, name } })
}
