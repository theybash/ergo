/* What he was writing to each agent, kept until he sends it: the text and the attached files.

   He leaves the chat to take a screenshot or look something up, and Android may close the page
   behind him. The draft must be there when he comes back. So it lives in the browser, per agent:
   the text in localStorage, the files in IndexedDB, which can hold a picture whole. Both are this
   browser's only, which is right for a draft: it is his convenience, not a record.

   Every read and write is wrapped. A private window, a full disk or blocked storage loses the draft
   and nothing else. */

import { draftFiles } from './draftFilesStore.js'

const TEXT = 'cc.draft.'
const DICTATED = 'cc.dictated.'

export function loadText(agent) {
  try { return window.localStorage.getItem(TEXT + agent) || '' } catch { return '' }
}

export function saveText(agent, text) {
  try {
    if (text) { window.localStorage.setItem(TEXT + agent, text) } else {
      window.localStorage.removeItem(TEXT + agent)
      window.localStorage.removeItem(DICTATED + agent)
    }
  } catch { /* storage is off */ }
}

export function loadDictated(agent) {
  try { return window.localStorage.getItem(DICTATED + agent) === '1' } catch { return false }
}

export function saveDictated(agent, dictated) {
  try {
    if (dictated) { window.localStorage.setItem(DICTATED + agent, '1') }
    else { window.localStorage.removeItem(DICTATED + agent) }
  } catch { /* storage is off */ }
}

const FALLBACK_BYTES = 16 * 1024 * 1024
let worker
let workerFailed = false
let requestId = 0
const pending = new Map()

function stopWorker() {
  workerFailed = true
  worker?.terminate()
  worker = null
  for (const request of pending.values()) { request.reject(new Error('Draft worker stopped')) }
  pending.clear()
}

function workerRequest(data) {
  if (workerFailed) { return null }
  try {
    if (!worker) {
      worker = new Worker(new URL('./draftFilesWorker.js', import.meta.url), { type: 'module' })
      worker.onerror = function (event) { event.preventDefault(); stopWorker() }
      worker.onmessageerror = stopWorker
      worker.onmessage = function ({ data: reply }) {
        const request = pending.get(reply.id)
        if (!request) { return }
        pending.delete(reply.id)
        if (reply.failed) { request.reject(new Error('Draft files are unavailable')) }
        else { request.resolve(reply.result) }
      }
    }
  } catch {
    stopWorker()
    return null
  }
  const id = ++requestId
  return new Promise(function (resolve, reject) {
    pending.set(id, { resolve, reject })
    try { worker.postMessage({ id, ...data }) } catch (error) { pending.delete(id); reject(error) }
  })
}

function work({ agent, rows }) {
  const request = workerRequest({ agent, rows })
  if (request) {
    return request.catch(function (error) {
      if (!workerFailed) { throw error }
      return fallback({ agent, rows })
    })
  }
  return fallback({ agent, rows })
}

function fallback({ agent, rows }) {
  // Older browsers can keep small attachments without risking the large-file copy on this thread.
  if (rows) {
    let left = FALLBACK_BYTES
    rows = rows.filter(function (row) {
      if (row.blob.size > left) { return false }
      left -= row.blob.size
      return true
    })
  }
  return draftFiles({ agent, rows })
}

export async function loadFiles(agent) {
  try {
    const rows = await work({ agent })
    return rows.map(function (row) {
      return new File([row.blob], row.name, { type: row.type, lastModified: row.lastModified })
    })
  } catch { return [] }
}

export async function saveFiles(agent, files) {
  try {
    const rows = files.map(function (file) {
      return { name: file.name, type: file.type, lastModified: file.lastModified, blob: file }
    })
    await work({ agent, rows })
  } catch { /* storage is off */ }
}
