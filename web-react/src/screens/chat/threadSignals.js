import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import cc from '../../data/api'
import { onThreadSignals } from '../../data/fleetStore'
import { closedLately } from './threadRows'

const EMPTY = {}

function timeOf(at) {
  if (typeof at === 'number') { return at < 1e12 ? at : at / 1000 }
  return (Date.parse(at) || 0) / 1000
}

export function useDaemonThreadSignals(id, tick = 0, activity = false) {
  const [got, setGot] = useState({ id: '', value: null })
  const current = useRef(id)
  current.current = id
  const receive = useCallback(function (next) {
    if (current.current !== id) { return }
    setGot(function (prev) {
      if (prev.id !== id) { return { id, value: next } }
      if (prev.value.rev > next.rev) { return prev }
      return { id, value: { ...prev.value, ...next } }
    })
  }, [id])

  useEffect(function () {
    if (id === undefined) { return undefined }
    let latest = 0
    let live = true
    function load() {
      const request = ++latest
      cc.threadSignals(id, activity).then(function (next) {
        if (live && latest === request) { receive(next) }
      }).catch(function () {})
    }
    const off = onThreadSignals(function (agent) { if (!agent || agent === id) { load() } })
    load()
    return function () { live = false; off() }
  }, [id, tick, activity, receive])

  const change = useCallback(async function (body) {
    const next = await cc.setThreadSignals(id, body)
    receive(next)
    return next
  }, [id, receive])

  return { settings: got.id === id ? got.value : null, change }
}

export function useThreadSignals({ id, threads, rows, tick, current, displayed, active }) {
  const { settings, change } = useDaemonThreadSignals(id, tick, threads.length > 0)
  const [visible, setVisible] = useState(document.visibilityState === 'visible')
  const pending = useRef('')
  const enabledAt = settings?.enabled_at || 0

  useEffect(function () {
    function visibility() { setVisible(document.visibilityState === 'visible') }
    document.addEventListener('visibilitychange', visibility)
    return function () { document.removeEventListener('visibilitychange', visibility) }
  }, [])

  const latest = useMemo(function () {
    if (!enabledAt) { return EMPTY }
    const values = {}
    for (const thread of threads) {
      let last = timeOf(settings.replies?.[thread.id])
      for (const row of rows[thread.id] || []) {
        if (row.kind === 'text' && row.who === 'agent') { last = Math.max(last, timeOf(row.at)) }
      }
      if (last) { values[thread.id] = last }
    }
    return values
  }, [enabledAt, settings?.replies, threads, rows])

  const at = useMemo(function () {
    // A reply can be announced before its history arrives. Read only what this thread displays.
    if (!enabledAt || !current) { return 0 }
    let shown = 0
    for (const row of displayed) {
      if (row.kind === 'text' && row.who === 'agent') { shown = Math.max(shown, timeOf(row.at)) }
    }
    return shown
  }, [enabledAt, current, displayed])
  const seen = settings?.seen || EMPTY
  useEffect(function () {
    if (!active || !visible || at <= Math.max(enabledAt, seen[current] || 0) || !enabledAt) { return }
    const key = id + '/' + current + '/' + at
    if (pending.current === key) { return }
    pending.current = key
    change({ read: current, at }).catch(function () {}).finally(function () {
      if (pending.current === key) { pending.current = '' }
    })
  }, [active, visible, current, at, enabledAt, seen, id, change])

  if (!enabledAt) { return { enabled: false, unread: EMPTY, count: 0 } }
  const unread = {}
  const recent = new Set(closedLately(threads).map(function (thread) { return thread.id }))
  for (const thread of threads) {
    if (thread.state !== 'open' && !recent.has(thread.id)) { continue }
    if (current === thread.id && active && visible) { continue }
    const sent = latest[thread.id]
    if (sent > Math.max(enabledAt, seen[thread.id] || 0)) { unread[thread.id] = sent }
  }
  return { enabled: true, unread, count: Object.keys(unread).length }
}
