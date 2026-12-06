import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { SourceTextModule, SyntheticModule } from 'node:vm'

let socket, tap, stopped = 0, closed = 0, revoked = 0
let finishSession
const track = { stop() { stopped += 1 } }
Object.defineProperty(globalThis, 'navigator', {
  value: { mediaDevices: { getUserMedia: async () => ({ getTracks: () => [track] }) } },
})
globalThis.window = {
  AudioContext: class {
    state = 'running'
    audioWorklet = { addModule: async () => {} }
    async resume() {}
    async close() { closed += 1 }
    createAnalyser() { return {} }
    createMediaStreamSource() { return { connect() {}, disconnect() {} } }
  },
  setInterval() {},
  clearInterval() {},
}
globalThis.AudioWorkletNode = class {
  port = { close() {} }
  constructor() { tap = this }
}
globalThis.WebSocket = class {
  readyState = 0
  constructor() { socket = this }
  addEventListener() {}
  close() { this.readyState = 3 }
}
URL.createObjectURL = () => 'blob:worklet'
URL.revokeObjectURL = () => { revoked += 1 }

const source = await readFile(new URL('../web-react/src/shell/dictation.js', import.meta.url), 'utf8')
const module = new SourceTextModule(source)
await module.link(() => new SyntheticModule(['dictateSession', 'openaiUsed', 'voiceHeard'], function () {
  this.setExport('dictateSession', () => new Promise((resolve) => { finishSession = resolve }))
  this.setExport('openaiUsed', async () => {})
  this.setExport('voiceHeard', async () => {})
}))
await module.evaluate()

const controller = new AbortController()
let tellReady
const ready = new Promise((resolve) => { tellReady = resolve })
const opening = module.namespace.start({
  ready: tellReady,
  text() {},
  level() {},
}, controller.signal)
await ready
const session = { engine: 'openai', url: 'wss://test.invalid' }
if (process.argv[2] === 'cancel') {
  controller.abort()
  assert.equal(stopped, 1, 'the microphone stops before the session reply')
  finishSession(session)
  await assert.rejects(opening, { name: 'AbortError' })
  assert.equal(socket, undefined)
} else {
  finishSession(session)
  const handle = await opening
  assert.equal(socket.readyState, 0)
  await handle.done()
  assert.equal(socket.readyState, 3)
}
assert.equal(tap.port.onmessage, null)
assert.equal(stopped, 1)
assert.equal(closed, 1)
assert.equal(revoked, 1)
