/* A genui element in the chat: a file the agent wrote, drawn with the data it sent to show.

   i hope genui is like a folder, agents can make elems. The element
   is the agent's own code, so it gets exactly what a page gets (PageFrame): a frame sandboxed
   without allow-same-origin and a wrapper whose policy forbids the network. What differs is size
   and voice. The frame takes the height the element reports, so it reads as part of the chat, and
   platform.reply sends his tap back to the agent as one line. */

import { useEffect, useRef, useState } from 'react'
import cc from '../../data/api'
import { genuiUrl } from './urls'
import { tokens } from './frameTokens'

export default function ElementFrame({ agent, name, data }) {
  const frame = useRef(null)
  const [height, setHeight] = useState(48)
  const [sent, setSent] = useState('')

  useEffect(function () {
    const el = frame.current
    if (!el) { return undefined }

    async function answer(ask, args) {
      if (ask === 'platform.reply') {
        const text = String((args && args.text) || '').slice(0, 2000)
        await cc.send(agent, '[Element ' + name + '] the owner: ' + text, true)
        setSent(text)
        return true
      }
      if (ask === 'platform.data') { return cc.dataByName(agent, (args && args.name) || '') }
      if (ask === 'platform.available') { return cc.agentData(agent) }
      if (ask === 'platform.fetch') { return cc.api('/api/fetch', 'POST', { ...(args || {}), agent: agent }) }
      throw new Error(ask + ' is not something an element can ask the platform for')
    }

    async function heard(ev) {
      if (ev.source !== el.contentWindow) { return }
      const m = ev.data || {}
      if (typeof m.height === 'number' && !m.id) {
        setHeight(Math.max(24, Math.min(1600, m.height)))
        return
      }
      if (!m.id) { return }
      let reply
      try { reply = { id: m.id, ok: true, value: await answer(m.name, m.args) } } catch (e) { reply = { id: m.id, ok: false, error: e.message } }
      el.contentWindow.postMessage(reply, '*')
    }

    function boot() {
      el.contentWindow.postMessage({ boot: true, element: true, data: data, tokens: tokens() }, '*')
    }

    window.addEventListener('message', heard)
    el.addEventListener('load', boot)
    return function () {
      window.removeEventListener('message', heard)
      el.removeEventListener('load', boot)
    }
  }, [agent, name, data])

  return (
    <div className="el-genui">
      <iframe
        ref={frame}
        title={name}
        sandbox="allow-scripts"
        referrerPolicy="no-referrer"
        src={genuiUrl(agent, name)}
        style={{ height: height + 'px' }}
      ></iframe>
      {sent ? <p className="el-genui-sent">Sent: {sent}</p> : null}
    </div>
  )
}
