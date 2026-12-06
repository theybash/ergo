import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { SourceTextModule, SyntheticModule } from 'node:vm'

async function loadStore(name, mocked) {
  const path = new URL('../web-react/src/data/' + name + 'Store.js', import.meta.url)
  const module = new SourceTextModule(await readFile(path, 'utf8'))
  await module.link((name) => {
    const exports = mocked[name]
    return new SyntheticModule(Object.keys(exports), function () {
      for (const [key, value] of Object.entries(exports)) this.setExport(key, value)
    })
  })
  await module.evaluate()
  return module.namespace
}

async function taskTickDuringRead() {
  let finishRead, change
  const refreshes = []
  const tasks = await loadStore('tasks', {
    react: { useSyncExternalStore() {} },
    './api': { tasks: () => new Promise((resolve) => { finishRead = resolve }) },
    '../shell/native': { tellApp(method) { refreshes.push(method) } },
    './fleetStore': {
      subscribe: () => () => {},
      onTasks(fn) { change = fn; return () => {} },
    },
  })
  const unsubscribe = tasks.subscribe(() => {})
  change({ id: 'closed', state: 'ticked' })
  change({ id: 'new', state: 'mine' })
  finishRead({ tasks: [{ id: 'closed', state: 'mine' }, { id: 'kept', state: 'mine' }] })
  await Promise.resolve()
  assert.deepEqual(tasks.snapshot().list.map((task) => task.id).sort(), ['kept', 'new'])
  assert.deepEqual(refreshes, ['widgetsChanged', 'widgetsChanged', 'widgetsChanged'])
  unsubscribe()
}

async function feedReconnect() {
  let finishRead, change
  globalThis.document = { addEventListener() {} }
  const feed = await loadStore('posts', {
    react: { useSyncExternalStore() {} },
    './api': { posts: () => new Promise((resolve) => { finishRead = resolve }) },
    './fleetStore': { onPosts(fn) { change = fn } },
  })
  feed.subscribe(() => {})
  const original = { id: 'old', at: 1 }
  finishRead({ posts: [original], next: 1 })
  await Promise.resolve()
  change(null)
  change({ ...original, state: 'hidden' })
  finishRead({ posts: [{ id: 'missed', at: 2 }, original], next: 1 })
  await Promise.resolve()
  assert.deepEqual(feed.snapshot().list.map((post) => [post.id, post.state]),
    [['missed', undefined], ['old', 'hidden']])
}

const checks = { tasks: taskTickDuringRead, posts: feedReconnect }
await checks[process.argv[2]]()
