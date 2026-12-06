/* Threads: which turn of the chat belongs to which thread (commandcenter/threads.py).
 *
 * one chat (General) with threads stacked above it while work is open,
 * "when all of the open shit ends, it is again one chat". The daemon keeps only the threads. Which
 * messages go where is read here, from the chat itself, one turn at a time. A turn is his message
 * and everything after it until his next one. It goes to a thread when:
 *
 *   his message carries "[Thread <id>]" at the start of a line (sent inside a thread, his tap on a
 *     thread's question, or a tagged job's result), or
 *   the agent called thread_open or thread_use in it.
 *
 * Anything else stays in General. Where a turn left General, General keeps one line that says so.
 */

import { useEffect, useMemo, useState } from 'react'
import cc from '../../data/api'
import { onThreads } from '../../data/fleetStore'
import { keyed } from '../../data/useHistory'

/* "[Thread t1a2b3c]", or with the title after a dot so the agent knows the topic at once. */
const TAG = /(^|\n)\[Thread (t[0-9a-f]{6})(?: · [^\]\n]*)?\][ \t]*\n?/
const HELD = /^\[(A message that arrived before this one|\d+ messages arrived for you, oldest first)\]/
const NOW = '\n\n[Now]\n\n'
const OPENED = /"thread":\s*"(t[0-9a-f]{6})"/
const tool = (r, name) => r.kind === 'tool' && new RegExp('(^|__)' + name + '$').test(r.tool || '')

/* His words without the mark, for drawing. The record keeps the mark, so the echo still matches. */
export function untag(text) {
  return String(text || '').replace(TAG, '$1')
}

export function threadMark(t) {
  const clean = function (x) { return String(x).replace(/[\]\n]/g, ' ') }
  // Where it stands rides along, so the agent has it even with no context: " · Your pick 3/5".
  const steps = t.steps || []
  const at = Math.min(t.step || 0, steps.length)
  const where = t.state !== 'open' ? ' · closed'
    : steps.length ? ' · ' + clean(at < steps.length ? steps[at] : 'done') + ' ' + Math.min(at + 1, steps.length) + '/' + steps.length : ''
  return '[Thread ' + t.id + ' · ' + clean(t.title) + where + ']'
}

export function tagOf(text) {
  const m = TAG.exec(String(text || ''))
  return m ? m[2] : null
}

/* The one thread a turn belongs to, or null. A turn that opens or names two or more threads is
   bookkeeping, like setting up several at once, and stays in General: filing it under one of
   them showed that thread the wrong content (design review, 13 November 2026). */
function threadOf(turn) {
  const first = turn[0]
  if (first && first.kind === 'text' && first.who === 'operator') {
    const t = tagOf(first.text)
    if (t) { return t }
  }
  const named = new Set()
  for (const r of turn) {
    if (tool(r, 'thread_use')) {
      try { const t = JSON.parse(r.inputRaw || '{}').thread; if (t) { named.add(t) } } catch { /* not JSON */ }
    }
    if (tool(r, 'thread_open')) {
      const res = turn.find(function (x) { return x.kind === 'result' && x.id && x.id === r.id })
      const m = res && OPENED.exec(res.text || '')
      if (m) { named.add(m[1]) }
    }
  }
  return named.size === 1 ? [...named][0] : null
}

/* {general, by, last}: last is where the newest turn went, a thread id or null for General, so
   the live work (typing dots, streaming words) shows only there. The rows General draws, with a {kind: 'thread'} line where a turn left it, and
   each thread's own rows. A turn naming a thread the list does not have stays in General. */
export function assign(rows, threads) {
  const known = new Set((threads || []).map(function (t) { return t.id }))
  const general = []
  const by = {}
  if (!known.size) { return { general: rows, by, last: null } }
  let turn = []
  let last = null
  function close() {
    if (!turn.length) { return }
    const t = threadOf(turn)
    last = t && known.has(t) ? t : null
    if (t && known.has(t)) {
      // Messages that waited for his next one ride in front of it, before "[Now]": a task report,
      // a job's result, another agent. They are not the thread's, so they stay in General and
      // only his own words go to the thread ("when some agent put shit
      // in the agent, it also comes in thread").
      const first = turn[0]
      const cut = first.kind === 'text' && HELD.test(first.text || '') ? first.text.lastIndexOf(NOW) : -1
      if (cut >= 0) {
        general.push({ ...first, key: first.key + '-held', text: first.text.slice(0, cut) })
        turn[0] = { ...first, text: first.text.slice(cut + NOW.length) }
      }
      (by[t] = by[t] || []).push(...turn)
      const last = general[general.length - 1]
      if (!(last && last.kind === 'thread' && last.tid === t)) {
        general.push({ kind: 'thread', key: 'thr-' + turn[0].key, tid: t, at: turn[0].at })
      }
    } else {
      general.push(...turn)
    }
    turn = []
  }
  for (const r of rows) {
    // A compaction summary is written by Claude Code mid-turn, not by him: the turn goes on.
    if (r.kind === 'text' && r.who === 'operator' && !r.compacted) { close() }
    turn.push(r)
  }
  close()
  return { general, by, last }
}

/* The daemon's order: open first, waiting on him first, newest first; then the closed. */
function order(list) {
  const live = list.filter(function (t) { return t.state === 'open' })
  const shut = list.filter(function (t) { return t.state !== 'open' })
  live.sort(function (a, b) { return (!a.waiting - !b.waiting) || (b.touched - a.touched) })
  shut.sort(function (a, b) { return (b.closed || 0) - (a.closed || 0) })
  return live.concat(shut)
}

const NONE = []

/* One agent's threads, kept current by the fleet stream. No polling. */
export function useThreads(id) {
  // Kept with the agent it belongs to, so another agent's list never shows for a moment.
  const [got, setGot] = useState({ id: null, list: [] })
  useEffect(function () {
    let alive = true
    function load() {
      cc.threads(id).then(function (r) { if (alive) { setGot({ id: id, list: order(r.threads || []) }) } }, function () {})
    }
    if (id) { load() }
    const off = onThreads(function (d) {
      if (!d) { load(); return }
      if (d.agent !== id) { return }
      setGot(function (was) {
        const rest = was.id === id ? was.list.filter(function (t) { return t.id !== d.thread.id }) : []
        return { id: id, list: order([d.thread].concat(rest)) }
      })
    })
    return function () { alive = false; off() }
  }, [id])
  return got.id === id ? got.list : NONE
}

/* "now", "4m", "3h", "2d": the age of a thread's last move. */
export function age(sec) {
  const s = Math.max(0, Date.now() / 1000 - (sec || 0))
  if (s < 60) { return 'now' }
  if (s < 3600) { return Math.floor(s / 60) + 'm' }
  if (s < 86400) { return Math.floor(s / 3600) + 'h' }
  return Math.floor(s / 86400) + 'd'
}

/* A tool row that hands work to another agent: a subagent, a call, or a delegate. */
const HANDOFF = /(^|__)(Agent|Task|call_agent|tell_delegate|transfer_to)$/

export function handoff(row) {
  if (row.kind !== 'tool' || !HANDOFF.test(row.tool || '')) { return null }
  let input = {}
  try { input = JSON.parse(row.inputRaw || '{}') || {} } catch { input = {} }
  const to = input.name || input.agent || input.delegate || input.to || input.subagent_type || 'an agent'
  const what = input.description || input.instruction || input.text || input.task || input.prompt || ''
  return { to: String(to), what: String(what).split('\n')[0].slice(0, 140) }
}

/* Threads closed in the last day, newest first, four at most. */
export function closedLately(threads) {
  const now = Date.now() / 1000
  return threads.filter(function (t) { return t.state !== 'open' && now - (t.closed || 0) < 86400 }).slice(0, 4)
}

/* His row without the messages that waited in front of it: those belong to General. */
function ownWords(r) {
  const cut = r.kind === 'text' && HELD.test(r.text || '') ? r.text.lastIndexOf(NOW) : -1
  return cut >= 0 ? { ...r, text: r.text.slice(cut + NOW.length) } : r
}

/* "812.3" sorts as line 812, row 3: where a row sits in the file. */
function place(r) {
  const [a, b] = String(r.pos || '').split('.')
  return [Number(a) || 0, Number(b) || 0]
}

/* One thread's rows, read from the daemon's list of its turns (an old
   thread paged through the whole chat and said "Loading this thread..." for ever). Read again when
   a turn settles. `live` is what the loaded chat already files under it, so a new message shows
   at once, before the daemon is asked. {rows, ready}: ready is false until the first answer, and
   null when the daemon has no list for this chat (a Codex agent), so the caller pages instead. */
export function useThreadRows(id, tid, tick, live) {
  const [got, setGot] = useState({ at: null, rows: [], ready: false })
  const at = id + '/' + tid
  useEffect(function () {
    if (!tid) { return }
    let alive = true
    cc.threadMessages(id, tid).then(function (r) {
      if (!alive) { return }
      const rows = r.messages || []
      const keys = keyed(rows)
      setGot({ at: at, rows: rows.map(function (x, i) { return { ...ownWords(x), key: keys[i] } }), ready: true })
    }, function () { if (alive) { setGot({ at: at, rows: [], ready: null }) } })
    return function () { alive = false }
  }, [id, tid, tick, at])
  return useMemo(function () {
    if (got.at !== at) { return { rows: live || [], ready: false } }
    if (got.ready === null) { return { rows: live || [], ready: null } }
    const byPos = new Map(got.rows.map(function (r) { return [r.pos, r] }))
    // The loaded chat's copy wins: it is the one the screen already holds.
    for (const r of live || []) { if (r.pos) { byPos.set(r.pos, r) } }
    const rows = [...byPos.values()].concat((live || []).filter(function (r) { return !r.pos }))
    rows.sort(function (a, b) { const x = place(a); const y = place(b); return (x[0] - y[0]) || (x[1] - y[1]) })
    return { rows: rows, ready: true }
  }, [got, at, live])
}
