import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { SourceTextModule, SyntheticModule } from 'node:vm'

const source = await readFile(new URL('../web-react/src/data/useAgentSocket.js', import.meta.url), 'utf8')
const socketModule = new SourceTextModule(source)
let read, unsubscribe
const hooks = {
  useCallback: (fn) => fn,
  useEffect: () => {},
  useMemo: (fn) => fn(),
  useRef: (current) => ({ current }),
  useSyncExternalStore(subscribe, snapshot) {
    unsubscribe = subscribe(() => {})
    read = snapshot
    return read()
  },
}
await socketModule.link((name) => {
  const exports = name === 'react' ? hooks : { socketUrl: (id) => id }
  return new SyntheticModule(Object.keys(exports), function () {
    for (const [key, value] of Object.entries(exports)) this.setExport(key, value)
  })
})
await socketModule.evaluate()

const sockets = []
const timers = new Map()
globalThis.WebSocket = class {
  constructor() { sockets.push(this) }
  close() {}
}
globalThis.requestAnimationFrame = (fn) => fn()
globalThis.setTimeout = (fn, delay) => {
  const timer = Symbol()
  timers.set(timer, { fn, delay })
  return timer
}
globalThis.clearTimeout = (timer) => timers.delete(timer)

socketModule.namespace.useAgentSocket('box')
sockets[0].onopen()
assert.equal(read().settledTick, 0)
assert.equal(read().reconnectTick, 0)
sockets[0].onmessage({ data: '{"t":"live","phase":"end"}' })
assert.equal(timers.size, 1)
sockets[0].onclose()
const [retry, { fn }] = [...timers].find(([, timer]) => timer.delay === 1500)
timers.delete(retry)
fn()
sockets[1].onopen()
assert.equal(read().settledTick, 0)
assert.equal(read().reconnectTick, 1)
assert.equal(timers.size, 0)
for (let i = 0; i <= 100; i++) {
  sockets[1].onmessage({ data: JSON.stringify({ t: 'note', text: String(i) }) })
}
assert.deepEqual(read().notes.map((note) => note.text),
  Array.from({ length: 20 }, (_, i) => String(i + 81)))
unsubscribe()
