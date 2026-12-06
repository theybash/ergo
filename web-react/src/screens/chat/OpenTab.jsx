/* Agents keep their open items in OPEN.md. The owner can read, discuss, complete or drop each item here. */

import { useEffect, useState } from 'react'
import cc, { send } from '../../data/api'
import { pinOpen } from '../../data/taskPin'
import useScrollMemory from '../../shell/scrollMemory'
import './open.css'

// The list line as he reads it: markdown marks off, the line itself kept.
function plain(text) {
  return text.replace(/\*\*([^*]+)\*\*/g, '$1').replace(/\*([^*]+)\*/g, '$1').replace(/`([^`]+)`/g, '$1')
}

function up(s) { return s ? s[0].toUpperCase() + s.slice(1) : s }

/* A short title and the rest. An agent that writes "**Title**: rest" gets its own title. Else the
   first clause, up to a colon or a full stop, when that is short enough to be a title. */
function split(text) {
  const bold = text.match(/^\*\*([^*]+)\*\*[:.]?\s*(.*)$/)
  if (bold) { return { title: plain(bold[1]), rest: plain(bold[2]) } }
  const p = plain(text)
  // A colon after one short word is a name ("Research: the daemon sets..."), not the end of a title.
  const m = p.match(/^(.{6,90}?)(?::\s|\.\s|\.$)(.*)$/)
  if (m && /\s/.test(m[1])) { return { title: m[1], rest: up(m[2].trim()) } }
  return { title: p, rest: '' }
}

export default function OpenTab({ id, name, active, onPick, onEmpty }) {
  // Its own place on the page, not the one the last screen left (shell/scrollMemory.js).
  useScrollMemory('open:' + id, active)
  const [got, setGot] = useState(null)
  const [error, setError] = useState('')
  const [folded, setFolded] = useState({})
  const [open, setOpen] = useState(null)       // the item shown whole, by line number
  const [told, setTold] = useState({})         // line number: 'done' or 'drop', sent this visit

  useEffect(function () {
    if (!active || !id) { return undefined }
    let live = true
    cc.agentOpen(id).then(
      function (d) {
        if (!live) { return }
        setGot(d); setError('')
        if (!d.items.length && onEmpty) { onEmpty() }
      },
      function (e) { if (live) { setError(e.message) } },
    )
    return function () { live = false }
  }, [active, id]) // eslint-disable-line react-hooks/exhaustive-deps

  if (error) { return <div className="ol"><p className="ol-empty">{error}</p></div> }
  if (!got) { return <div className="ol"><p className="ol-empty">Loading...</p></div> }
  if (!got.items.length) {
    return (
      <div className="ol">
        <h2 className="ol-title">Open</h2>
        <p className="ol-empty">
          {got.exists ? 'Nothing open.' : 'No open list yet.'} {name} keeps it in OPEN.md in its folder.
        </p>
      </div>
    )
  }

  const items = got.items.filter(function (it) { return !told[it.n] })
  const groups = []
  items.forEach(function (it) {
    const last = groups[groups.length - 1]
    if (last && last.section === it.section) { last.items.push(it) } else { groups.push({ section: it.section, items: [it] }) }
  })
  const shown = items.find(function (it) { return it.n === open }) || null

  function talk(it) { pinOpen(id, name, it); onPick() }

  function tell(it, how) {
    const s = split(it.text)
    const said = how === 'done'
      ? 'Done: "' + s.title + '" (OPEN.md line ' + it.n + '). Take it off the open list.'
      : 'Drop "' + s.title + '" (OPEN.md line ' + it.n + ') from the open list. It no longer matters.'
    setTold(function (t) { return { ...t, [it.n]: how } })
    setOpen(null)
    send(id, said, true).catch(function () {
      setTold(function (t) { const n = { ...t }; delete n[it.n]; return n })
    })
  }

  return (
    <div className={'ol' + (shown ? ' has-pane' : '')}>
      <div className="ol-list">
        <h2 className="ol-title">Open<span>{items.length}</span></h2>
        {groups.map(function (g, gi) {
          const key = g.section || '_' + gi
          const shut = folded[key]
          return (
            <section className="ol-sec" key={key + gi}>
              {g.section ? (
                <button type="button" className="ol-head" aria-expanded={!shut}
                  onClick={function () { setFolded(function (f) { return { ...f, [key]: !f[key] } }) }}>
                  <span>{g.section}</span>
                  <em>{g.items.length}<i className={shut ? 'shut' : ''} aria-hidden="true">⌄</i></em>
                </button>
              ) : null}
              {shut ? null : g.items.map(function (it) {
                const s = split(it.text)
                return (
                  <div className={'ol-row' + (open === it.n ? ' on' : '')} key={it.n}>
                    <button type="button" className="ol-tick" aria-label={'Done: ' + s.title}
                      onClick={function () { tell(it, 'done') }} />
                    <button type="button" className="ol-item" onClick={function () { setOpen(it.n) }}>
                      <span className="ol-t">{s.title}</span>
                      {s.rest ? <span className="ol-s">{s.rest}</span> : null}
                    </button>
                  </div>
                )
              })}
            </section>
          )
        })}
      </div>

      {shown ? (
        <Detail item={shown} name={name}
          onClose={function () { setOpen(null) }}
          onTalk={function () { talk(shown) }}
          onDone={function () { tell(shown, 'done') }}
          onDrop={function () { tell(shown, 'drop') }} />
      ) : null}
    </div>
  )
}

function Detail({ item, name, onClose, onTalk, onDone, onDrop }) {
  const s = split(item.text)
  useEffect(function () {
    function key(e) { if (e.key === 'Escape') { onClose() } }
    window.addEventListener('keydown', key)
    return function () { window.removeEventListener('keydown', key) }
  }, [onClose])
  return (
    <>
      <div className="ol-scrim" onClick={onClose} aria-hidden="true" />
      <div className="ol-pane" role="dialog" aria-modal="true" aria-label={s.title}>
        <button type="button" className="ol-x" aria-label="Close" onClick={onClose}>×</button>
        {item.section ? <div className="ol-k">{item.section}</div> : null}
        <h3 className={s.title.length > 80 ? 'long' : ''}>{s.title}</h3>
        {s.rest ? <p>{s.rest}</p> : null}
        <div className="ol-acts">
          <button type="button" className="mint" onClick={onTalk}>Talk about this with {name}</button>
          <button type="button" onClick={onDone}>Done</button>
          <button type="button" className="rose" onClick={onDrop}>Drop</button>
        </div>
      </div>
    </>
  )
}
