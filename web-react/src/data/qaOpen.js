/* Which Q&A page is open, for the whole app.
   The page used to live inside the card that opened it. A chat card folds when the agent adds a
   newer row, and the fold threw the page away under his typing. Now one host draws the page. */
import { useSyncExternalStore } from 'react'

let open = null           // { id, name, qa } or null
const listeners = new Set()

export function openQa(qa, name) {
  open = { id: qa.id, name, qa }
  for (const fn of listeners) fn()
}

export function closeQa() {
  open = null
  for (const fn of listeners) fn()
}

function subscribe(fn) {
  listeners.add(fn)
  return function () { listeners.delete(fn) }
}

export default function useOpenQa() {
  return useSyncExternalStore(subscribe, function () { return open })
}
