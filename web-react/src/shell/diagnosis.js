/* Fixed event names and numbers only. Never record a URL, body, error message or typed text. */
import { inApp, askApp, tellApp } from './native.js'

const instance = Math.floor(Math.random() * 2147483647)
const process = crypto.randomUUID().replaceAll('-', '')
const rows = []
let seq = 0
let installed = false
let mounted = false
const allowed = new Set('page_ready call_pickup call_media_ready call_first_audio call_play_failed call_signal_ready page_start page_clock page_frame page_visible page_hidden page_hide page_show page_reload page_reload_hold page_navigation page_long_task page_frame_gap page_error page_request page_call'.split(' '))
const fields = new Set('resume_id daemon_ms page_anchor_ms call_key attempt bridge_rtt_ms native_ms duration_ms status bytes page_ms origin_ms page_instance dns_ms connect_ms tls_ms response_ms dom_ms route stage'.split(' '))

export function diagnosis(event, values = {}) {
  if (!allowed.has(event)) { return }
  const safe = { page_ms: performance.now(), origin_ms: performance.timeOrigin, page_instance: instance }
  for (const [key, value] of Object.entries(values)) {
    if (fields.has(key) && typeof value === 'number' && Number.isFinite(value) && value >= 0 && value <= 1e15) { safe[key] = value }
  }
  if (inApp()) {
    if (event === 'page_start' || event === 'page_visible') {
      const sent = performance.now()
      askApp('diagnosis', { event, fields: safe }).then(reply => {
        if (reply && Number.isFinite(reply.elapsed_ms)) { diagnosis('page_clock', { native_ms: reply.elapsed_ms, page_anchor_ms: (sent + performance.now()) / 2, bridge_rtt_ms: performance.now() - sent }) }
      })
    } else { tellApp('diagnosis', { event, fields: safe }) }
    return
  }
  rows.push({ seq: ++seq, process, at: Date.now() / 1000, elapsed_ms: performance.now(), event, fields: safe })
  if (rows.length > 500) { rows.shift() }
}

export function diagnosisRequest(path, status, duration, serverTiming) {
  if (path.startsWith('/api/diagnosis')) { return }
  if (duration < 1000 && status >= 200 && status < 400 && path !== '/api/state') { return }
  const route = path === '/api/state' ? 1 : path.startsWith('/api/agents/') ? 2 : path.startsWith('/api/voice/') ? 3 : 4
  const timing = /^ergo;dur=(\d+(?:\.\d+)?)$/.exec(serverTiming || '')
  diagnosis('page_request', { route, status, duration_ms: duration, ...(timing ? { daemon_ms: Number(timing[1]) } : {}) })
}

export async function captureDiagnosis() {
  if (inApp()) {
    const reply = await askApp('diagnosisCapture')
    if (!reply) { throw new Error('This app build does not record diagnosis yet.') }
    return reply
  }
  if (!rows.length || !window.CompressionStream) { throw new Error('No local page capture is available.') }
  const install = process
  const batch = crypto.randomUUID().replaceAll('-', '')
  const blob = new Blob([JSON.stringify({ install, batch, events: rows })])
  const packed = await new Response(blob.stream().pipeThrough(new CompressionStream('gzip'))).blob()
  const reply = await fetch('/api/diagnosis/upload', { method: 'POST', redirect: 'error',
    headers: { 'Content-Type': 'application/json', 'Content-Encoding': 'gzip' }, body: packed })
  if (!reply.ok) { throw new Error('The page capture was refused.') }
  return reply.json()
}

export function installDiagnosis() {
  if (installed) { return }
  installed = true
  diagnosis('page_start')
  const drawn = () => requestAnimationFrame(() => requestAnimationFrame(() => diagnosis('page_frame')))
  drawn()
  const nav = () => {
    const n = performance.getEntriesByType('navigation')[0]
    if (n) { diagnosis('page_navigation', { dns_ms: n.domainLookupEnd - n.domainLookupStart,
      connect_ms: n.connectEnd - n.connectStart, tls_ms: n.secureConnectionStart ? n.connectEnd - n.secureConnectionStart : 0,
      response_ms: n.responseEnd - n.requestStart, dom_ms: n.domContentLoadedEventEnd }) }
  }
  if (document.readyState === 'complete') { nav() } else { window.addEventListener('load', nav, { once: true }) }
  document.addEventListener('visibilitychange', () => {
    diagnosis(document.hidden ? 'page_hidden' : 'page_visible')
    if (!document.hidden) { if (mounted) { diagnosisReady() } else { drawn() }; frames() }
  })
  window.addEventListener('pagehide', () => diagnosis('page_hide'))
  window.addEventListener('pageshow', () => diagnosis('page_show'))
  window.addEventListener('error', () => diagnosis('page_error', { stage: 1 }))
  window.addEventListener('unhandledrejection', () => diagnosis('page_error', { stage: 2 }))
  try {
    new PerformanceObserver(list => {
      for (const item of list.getEntries()) { if (item.duration >= 250) { diagnosis('page_long_task', { duration_ms: item.duration }) } }
    }).observe({ type: 'longtask', buffered: true })
  } catch { /* Unsupported WebViews leave this scouttone unknown. */ }
  let generation = 0
  function frames() {
    const current = ++generation
    const end = performance.now() + 20000
    let previous = performance.now()
    function frame(now) {
      if (current !== generation || document.hidden || now > end) { return }
      if (now - previous > 250) { diagnosis('page_frame_gap', { duration_ms: now - previous }) }
      previous = now
      requestAnimationFrame(frame)
    }
    requestAnimationFrame(frame)
  }
  frames()
}

// A mounted tree plus a rendered frame, not a claim that every input is responsive.
export function diagnosisReady() {
  mounted = true
  requestAnimationFrame(() => requestAnimationFrame(() => diagnosis('page_ready')))
}
