import { draftFiles } from './draftFilesStore.js'

self.onmessage = async function ({ data }) {
  const { id, agent, rows } = data
  try {
    const result = await draftFiles({ agent, rows })
    self.postMessage({ id, result })
  } catch {
    self.postMessage({ id, failed: true })
  }
}
