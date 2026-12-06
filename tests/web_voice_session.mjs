import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { SourceTextModule, SyntheticModule } from 'node:vm'

let stopped = 0
let openDoor
let closed = 0
const ended = []
const track = { stop() { stopped += 1 } }
const mic = { getTracks: () => [track], getAudioTracks: () => [track] }
Object.defineProperty(globalThis, 'navigator', {
  value: { mediaDevices: { getUserMedia: async () => mic } },
})
globalThis.window = { isSecureContext: true }
const noop = () => {}
Object.assign(window, { addEventListener: noop, removeEventListener: noop })
globalThis.document = {
  createElement: () => ({}),
  addEventListener: noop,
  removeEventListener: noop,
}
globalThis.RTCPeerConnection = class {
  iceGatheringState = 'complete'
  addEventListener() {}
  addTrack() {}
  createDataChannel() { return { addEventListener: noop, close: noop } }
  async createOffer() { return { sdp: 'offer' } }
  async setLocalDescription(offer) { this.localDescription = offer }
  async setRemoteDescription() { throw new Error('Bad answer') }
  close() { closed += 1 }
}
const api = {
  voiceSession: () => new Promise((resolve) => { openDoor = resolve }),
  voiceOffer: async () => ({ session_id: 'test-session', sdp: 'answer' }),
  voiceTool: noop, saveAgentGreeting: noop, voiceJudge: noop,
  voiceLog: noop, voiceEnd: async (id) => { ended.push(id) }, voiceEndBeacon: noop, voiceImage: noop,
  voiceSmalltalk: noop, inboxJudge: noop, inboxAct: noop,
}
const mocked = {
  '../data/api': api,
  './diagnosis': { diagnosis: noop },
  './level': { setVoiceLevel: noop },
  './callRecorder': { startRecording: noop },
  './greeting': {
    loadGreeting: noop, greetingNow: noop, greetingSoon: noop,
    playGreeting: noop, captureGreeting: noop, gapRecorder: noop,
  },
}
const source = await readFile(new URL('../web-react/src/shell/voiceSession.js', import.meta.url), 'utf8')
const module = new SourceTextModule(source)
await module.link((name) => {
  const exports = mocked[name]
  return new SyntheticModule(Object.keys(exports), function () {
    for (const [key, value] of Object.entries(exports)) this.setExport(key, value)
  })
})
await module.evaluate()

const call = module.namespace.createVoiceSession({ agent: 'box' })
const pending = call.start()
await Promise.resolve()
if (process.argv[2] === 'hangup') {
  await call.stop('hangup')
  assert.equal(stopped, 1, 'the microphone stops before the daemon answers')
  openDoor({})
  await pending
} else {
  openDoor({})
  await assert.rejects(pending, /Bad answer/)
  assert.equal(call.state(), 'error')
  assert.equal(closed, 1)
  assert.deepEqual(ended, ['test-session'])
}
assert.equal(stopped, 1)
