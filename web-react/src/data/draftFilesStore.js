const STORE = 'files'
let opening

function database() {
  if (!opening) {
    opening = new Promise(function (resolve, reject) {
      const request = indexedDB.open('cc-drafts', 1)
      request.onupgradeneeded = function () { request.result.createObjectStore(STORE) }
      request.onsuccess = function () {
        const db = request.result
        db.onversionchange = function () { db.close(); opening = null }
        resolve(db)
      }
      request.onerror = function () { reject(request.error) }
    })
    opening.catch(function () { opening = null })
  }
  return opening
}

export async function draftFiles({ agent, rows }) {
  const db = await database()
  const reading = rows === undefined
  return new Promise(function (resolve, reject) {
    const transaction = db.transaction(STORE, reading ? 'readonly' : 'readwrite')
    const store = transaction.objectStore(STORE)
    let request
    if (reading) {
      request = store.get(agent)
    } else if (rows.length) {
      store.put(rows, agent)
    } else {
      store.delete(agent)
    }
    transaction.oncomplete = function () { resolve(request ? request.result || [] : undefined) }
    transaction.onabort = function () { reject(transaction.error || new Error('Draft storage stopped')) }
  })
}
