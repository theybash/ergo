/* The Tasks tab (rename insights to tasks, "split tasks into agents
   offer cards and everything and mine to do, i have to scroll v far to see my shii, the default
   tab is my to do"). Two pages behind one switch at the top:

   To do: his own list, and nothing above it.
   Offers: what the agents offer and have ready, the agents at work, and the drafts.

   The route id stays "insights", so old links still open it. The Feed is his newsfeed; offers
   never show there (the owner: "feed is for showcase and conveying info to me"). */

import { useEffect, useState } from 'react'
import { onRoute } from '../../shell/nav'
import AgentFilter, { agentOptions, useAgentFilter } from '../../primitives/AgentFilter'
import useFleet from '../../data/useFleet'
import useTasks from '../../data/tasksStore'
import Tasks from './Tasks'
import Alarms from './Alarms'
import Board from './Board'
import Drafts from './Drafts'
import CostMeter from './CostMeter'
import MailDrafts from '../mail/MailDrafts'
import { showsIn } from '../../shell/views'
import useScrollMemory from '../../shell/scrollMemory'
import './sections.css'

const KEY = 'cc-tasks-page'
const OPEN = ['offered', 'waiting_remind', 'talking']
// What the Offers page shows from the agents: offers, ones he said no to, and the board's doing and done.
const OFFER_PAGE = [...OPEN, 'no', 'yes', 'done']

export default function TasksScreen({ onScreen, view }) {
  const [page, setPage] = useState(function () {
    try { const saved = sessionStorage.getItem(KEY); return ['offers', 'alarms'].includes(saved) ? saved : 'todo' } catch { return 'todo' }
  })
  const [widget, setWidget] = useState(null)
  useEffect(function () {
    function read() {
      const match = /^#\/widget\/(todo|offers)\/([a-f0-9]{10})?$/.exec(window.location.hash)
      if (!match) { return }
      window.history.replaceState(window.history.state, '', window.location.pathname + window.location.search)
      setPage(match[1])
      setWidget(match[2] ? { page: match[1], id: match[2] } : null)
    }
    read()
    return onRoute(read)
  }, [])
  useScrollMemory('screen:insights:' + page, true)
  const fleet = useFleet()
  const store = useTasks()
  const byId = new Map((fleet.agents || []).map(function (a) { return [a.id, a] }))
  const seen = function (id) { const a = byId.get(id); return !view || view === 'all' || !a || showsIn(a, view) }
  // One filter per page, each remembered on its own.
  const todoF = useAgentFilter('tasks-todo')
  const offersF = useAgentFilter('tasks-offers')
  const alarmsF = useAgentFilter('tasks-alarms')
  const [alarmAgents, setAlarmAgents] = useState([])
  const offers = store.list.filter(function (t) { return t.agent !== 'owner' && OPEN.includes(t.state) && seen(t.agent) && offersF[2](t.agent) }).length
  const names = { 'personal-assistant': (byId.get('personal-assistant') || {}).name || 'Ada' }
  const filter = page === 'alarms' ? { f: alarmsF, options: alarmAgents }
    : page === 'todo' ? { f: todoF, options: agentOptions(store.list.filter(function (t) {
      return t.agent === 'owner' && (t.state === 'mine' || t.state === 'owed')
    }).map(function (t) { return t.owner || 'personal-assistant' }), byId, names) }
    : { f: offersF, options: agentOptions(store.list.filter(function (t) {
      return t.agent !== 'owner' && OFFER_PAGE.includes(t.state) && seen(t.agent)
    }).map(function (t) { return t.agent }), byId) }

  function go(p) {
    setWidget(null)
    setPage(p)
    try { sessionStorage.setItem(KEY, p) } catch { /* private mode */ }
  }

  return (
    <section className="screen" id="screen-insights" aria-label="Tasks">
      <div className="tp-bar">
      <nav className="tp-switch" role="tablist" aria-label="Tasks">
        <button type="button" role="tab" aria-selected={page === 'todo'} className={page === 'todo' ? 'on' : ''}
          onClick={function () { go('todo') }}>To do</button>
        <button type="button" role="tab" aria-selected={page === 'offers'} className={page === 'offers' ? 'on' : ''}
          onClick={function () { go('offers') }}>Offers{offers ? <i>{offers}</i> : null}</button>
        <button type="button" role="tab" aria-selected={page === 'alarms'} className={page === 'alarms' ? 'on' : ''}
          onClick={function () { go('alarms') }}>Alarms</button>
      </nav>
        <AgentFilter icon options={filter.options} picked={filter.f[0]} onChange={filter.f[1]} />
      </div>

      {fleet.error ? <p className="note">The daemon did not answer: {fleet.error}</p> : null}

      {page === 'alarms' ? <Alarms keep={alarmsF[2]} onAgents={setAlarmAgents} />
        : page === 'todo' ? <Board widget={widget} view={view} onScreen={onScreen} part="mine" keep={todoF[2]} filtered={todoF[0].length > 0} /> : (
        <>
          <Tasks widget={widget} view={view} onScreen={onScreen} keep={offersF[2]} />
          {!offers ? <p className="tp-empty">{offersF[0].length ? 'No offers from the agents you picked.' : 'No offers right now.'}</p> : null}
          <Board view={view} onScreen={onScreen} part="agents" keep={offersF[2]} />
          <MailDrafts framed label="Email drafts" keep={function (d) { return seen(d.agent) && offersF[2](d.agent) }} />
          <Drafts keep={offersF[2]} />
          <CostMeter view={view} />
        </>
      )}
    </section>
  )
}
