import { useSyncExternalStore } from 'react'

/* Replies to parts of an agent's message ("when I select text, give me
   an option to reply to that text, like ChatGPT has it. And let me stack multiple replies in one
   answer"). He selects words, taps Reply, and the words stack above the message box, each with
   its own answer. One send carries them all, in order, then the stack goes.

   Kept per agent in the tab's session storage, so a reload in the middle keeps what he wrote.

   reply   {id, quote, answer} */

const KEY = 'cc-replies'
const listeners = new Set()
let all = {}
try { all = JSON.parse(window.sessionStorage.getItem(KEY) || '{}') || {} } catch { all = {} }

function save() {
  try { window.sessionStorage.setItem(KEY, JSON.stringify(all)) } catch { /* no storage */ }
  for (const fn of listeners) { fn() }
}

const EMPTY = []
export function repliesOf(agent) { return all[agent] || EMPTY }

export function addReply(agent, quote) {
  const q = quote.replace(/\s+\n/g, '\n').trim()
  if (!q) { return null }
  const r = { id: Date.now().toString(36) + Math.random().toString(36).slice(2, 6), quote: q, answer: '' }
  all = { ...all, [agent]: repliesOf(agent).concat([r]) }
  save()
  return r.id
}

export function answerReply(agent, id, answer) {
  all = { ...all, [agent]: repliesOf(agent).map(function (r) { return r.id === id ? { ...r, answer } : r }) }
  save()
}

export function dropReply(agent, id) {
  all = { ...all, [agent]: repliesOf(agent).filter(function (r) { return r.id !== id }) }
  save()
}

export function clearReplies(agent, sent) {
  all = { ...all, [agent]: repliesOf(agent).filter(function (reply) { return !sent.includes(reply) }) }
  save()
}

/* The stack as the agent reads it: each quote, then his answer to it. Empty when there is none.
   A quote with no answer still goes: he may mean "this", with the message below saying why. */
export function repliesText(list) {
  if (!list.length) { return '' }
  return '[He replies to parts of your messages, quote then his answer:]\n\n' + list.map(function (r) {
    const q = r.quote.split('\n').map(function (l) { return '> ' + l }).join('\n')
    return q + '\n' + (r.answer.trim() || '(no answer, see below)')
  }).join('\n\n')
}

function subscribe(fn) { listeners.add(fn); return function () { listeners.delete(fn) } }

export default function useReplies(agent) {
  return useSyncExternalStore(subscribe, function () { return repliesOf(agent) })
}

/* Only how many replies there are. The chat screen needs no more than that, and a number does
   not change while he types, so the whole conversation is not drawn again on every letter. */
export function useReplyCount(agent) {
  return useSyncExternalStore(subscribe, function () { return repliesOf(agent).length })
}
