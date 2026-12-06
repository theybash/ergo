/* One page an agent wrote, given the whole screen.

   "Open full" used to be a plain link to /view/<id>/<slug>/, the wrapper page on its own. That
   page draws nothing when it is opened by itself, and it cannot: the wrapper waits for the
   console to boot it, and its policy is connect-src 'none', so with no console around it there
   is nobody to ask for data and no way to ask anybody else. On the phone that was a white page.

   So full screen is a screen of the console, the same as Chat or Fleet. The page stays in its
   sandboxed frame with the same policy, and PageFrame answers its questions exactly as it does
   inside the chat. Only the size changed.

   The address is ?screen=page#/a/<id>/<slug>. It is one history entry, so the phone's back
   gesture returns to the chat, on the same page tab. */

import useFleet from '../../data/useFleet'
import PageFrame from '../chat/PageFrame'
import { leave } from './open'

const FRAGMENT = /^#\/a\/([a-z0-9-]+)\/([a-z0-9-]+)/

function named() {
  const m = window.location.hash.match(FRAGMENT)
  return m ? { id: m[1], slug: m[2] } : { id: '', slug: '' }
}

/* oxlint-disable-next-line no-unused-vars -- onScreen is the shell's contract with every screen. */
export default function FullPage({ onScreen }) {
  const fleet = useFleet()
  const want = named()
  const agent = fleet.agents.find(function (a) { return a.id === want.id }) || null
  const page = agent ? (agent.pages || []).find(function (p) { return p.slug === want.slug }) : null

  if (!page) {
    return (
      <section className="screen pf-full-missing" id="screen-page">
        <p>
          {fleet.loading
            ? 'Loading the page.'
            : 'No page called ' + (want.slug || 'that') + ' for ' + (want.id || 'this agent') + '.'}
        </p>
        <button type="button" className="btn sm" onClick={function () { leave(want.id, want.slug) }}>
          Back to the chat
        </button>
      </section>
    )
  }

  return (
    <section className="screen" id="screen-page" aria-label={page.title || page.slug}>
      <PageFrame
        id={agent.id}
        page={page}
        fleet={fleet}
        full
        agentName={agent.name}
        onBack={function () { leave(agent.id, page.slug) }}
      />
    </section>
  )
}
