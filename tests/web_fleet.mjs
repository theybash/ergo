import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { SourceTextModule, SyntheticModule } from 'node:vm'

let finishRead, stream
globalThis.EventSource = class {
  events = new Map()
  constructor() { stream = this }
  addEventListener(event, fn) { this.events.set(event, fn) }
  emit(event, data) { this.events.get(event)({ data: JSON.stringify(data) }) }
}

const source = await readFile(new URL('../web-react/src/data/fleetStore.js', import.meta.url), 'utf8')
const module = new SourceTextModule(source)
await module.link((name) => {
  if (name === './api') {
    return new SyntheticModule(['state', 'eventsUrl'], function () {
      this.setExport('state', () => new Promise((resolve) => { finishRead = resolve }))
      this.setExport('eventsUrl', () => '/api/events')
    })
  }
  return new SyntheticModule(['chime'], function () { this.setExport('chime', () => {}) })
})
await module.evaluate()

const fleet = module.namespace
fleet.subscribe(() => {})
stream.emit('full', { v: 1, agents: [{ id: 'box', working: false }] })
stream.onerror()
const pending = fleet.refresh()
stream.emit('full', { v: 2, agents: [{ id: 'box', working: true }] })
stream.onerror()
finishRead({ agents: [{ id: 'box', working: false }] })
await pending
assert.equal(fleet.snapshot().agents[0].working, true)

const frames = []
let updates = 0
fleet.subscribe(() => { updates += 1 })
globalThis.requestAnimationFrame = (callback) => { frames.push(callback) }
for (let i = 0; i < 80; i++) {
  stream.emit('state', { v: i + 3, agents: { box: { count: i } } })
}
assert.equal(fleet.snapshot().agents[0].count, 79)
assert.equal(frames.length, 1)
assert.equal(updates, 0)
frames.shift()()
assert.equal(updates, 1)
