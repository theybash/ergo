import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { SourceTextModule, SyntheticModule } from 'node:vm'

const source = await readFile(new URL('../web-react/src/data/api.js', import.meta.url), 'utf8')
const api = new SourceTextModule(source)
await api.link(() => new SyntheticModule(['diagnosisRequest'], function () {
  this.setExport('diagnosisRequest', () => {})
}))
await api.evaluate()

let body
globalThis.fetch = async function (url, request) {
  assert.equal(url, '/api/agents/box/message')
  assert.equal(request.method, 'POST')
  assert.equal(JSON.parse(request.body).text, 'Fixture')
  return new Response(JSON.stringify(body), { status: 200 })
}

body = { ok: false, outcome: 'failed', error: 'Terminal is unavailable.' }
await assert.rejects(api.namespace.send('box', 'Fixture', true), /Terminal is unavailable/)
for (const outcome of ['held', 'sent']) {
  body = { ok: true, outcome }
  assert.equal((await api.namespace.send('box', 'Fixture', true)).outcome, outcome)
}
