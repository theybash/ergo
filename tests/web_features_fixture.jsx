import React from 'react'
import App from '../src/App'
import { go } from '../src/shell/nav'
import '../src/styles/app.css'

const now = Math.floor(Date.now() / 1000)
const reply = { kind: 'text', who: 'agent', pos: '2', at: new Date((now - 2) * 1000).toISOString(),
  text: 'The unread thread reply' }
const agent = { id: 'fixture', name: 'Fixture', state: 'green', side: 'personal', views: ['personal'] }
const tasks = Array.from({ length: 45 }, (_, i) => ({
  id: 'task-' + i, title: 'Task ' + i + ': a long title that wraps in the side-by-side list',
  agent: 'owner', state: 'mine', side: 'personal', owner: agent.id, due: now + i + 60,
}))
const thread = { id: 't000001', title: 'Test thread', state: 'open', touched: now, opened: now - 60 }
let rules = { apps: ['com.instagram.android'], minutes: 5, look: 'A', place: { radius: 450 } }
let signals = { enabled_at: null, rev: 0, seen: {} }
const originalFetch = window.fetch.bind(window)

window.goTest = screen => go(screen, screen === 'chat' ? '#/a/fixture' : '')
window.focusBodies = []
window.readBodies = []
window.requestLog = []
if (innerWidth < 720) {
  window.Capacitor = {
    isNativePlatform: () => true,
    PluginHeaders: [{ name: 'CCNative' }],
    nativePromise(_plugin, method) {
      switch (method) {
        case 'focusStatus': return Promise.resolve({ on: true, usage: true, overlay: true })
        case 'focusApps': return Promise.resolve({ apps: [{ package: 'net.example.reader', label: 'Reader' }] })
        case 'focusRules': return new Promise(() => {})
        default: return Promise.resolve(null)
      }
    },
  }
}

window.EventSource = class {
  addEventListener(name, fn) {
    if (name === 'full') setTimeout(() => fn({ data: JSON.stringify({ v: 1, agents: [agent] }) }), 0)
  }
  close() {}
}
window.WebSocket = class { close() {} }

window.Worker = class extends window.Worker {
  set onmessage(callback) {
    super.onmessage = event => {
      if (window.holdDraftRead && Array.isArray(event.data.result)) {
        window.holdDraftRead = false
        window.finishDraft = () => callback(event)
      } else {
        callback(event)
      }
    }
  }
}

window.fetch = async function (url, options = {}) {
  const { pathname: path } = new URL(url, location.href)
  if (path === '/api/agents/fixture/inbox/big.bin') {
    window.requestLog.push({ file: options.body.size })
    return originalFetch(url, options)
  }
  const body = options.body && JSON.parse(options.body)
  let data = {}
  if (path === '/api/focus') {
    if (body) {
      window.focusBodies.push(body)
      rules = { ...rules, ...body }
    }
    data = rules
  } else if (path === '/api/tasks') {
    data = { tasks }
  } else if (path.endsWith('/history')) {
    data = { agent: agent.id, rows: [] }
  } else if (path === '/api/agents/fixture/threads') {
    data = { threads: [thread] }
  } else if (path === '/api/agents/fixture/threads/t000001/messages') {
    await new Promise(resolve => { window.finishThread = resolve })
    data = { messages: [reply] }
  } else if (path.endsWith('/threads/signals')) {
    if (body && 'on' in body) signals = { ...signals, enabled_at: body.on ? now - 30 : null, rev: signals.rev + 1 }
    if (body?.read) {
      window.readBodies.push(body)
      signals = { ...signals, seen: { [body.read]: body.at }, rev: signals.rev + 1 }
    }
    data = { ...signals, replies: { [thread.id]: now - 2 } }
  } else if (path.endsWith('/messages')) {
    data = { messages: [], more: false }
  } else if (path === '/api/agents/fixture/message') {
    window.requestLog.push({ message: body.text })
    data = { ok: true, outcome: 'sent' }
  }
  return new Response(JSON.stringify(data), { headers: { 'Content-Type': 'application/json' } })
}

export default function mount(root) { root.render(<App />) }
