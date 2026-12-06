/* The notes at the foot of the log.

   A note is a one-off sentence for the person: the daemon saying the chat engine took over from
   a terminal, or a refused answer saying why. It is drawn at the bottom of the log rather than
   above the composer, because the composer is for typing and a sentence over it was read as a
   warning about the composer itself.

   The socket keeps a short list of recent notes. This shows the last three and forgets each
   after nine seconds, because a note is worth one read. It also gives
   the screen a way to say something of its own, which the hook has no room for: a send that
   failed, an answer the daemon refused, a file that landed. */

import { useCallback, useEffect, useRef, useState } from 'react'

// Long enough to read twice, short enough that the log is not carrying yesterday's news.
const LIFE = 9000
const KEEP = 3

export function useNotes(id, fromSocket) {
  const [notes, setNotes] = useState([])
  // Keep the last note read, since the socket can drop older notes from the list.
  const seen = useRef(null)
  const seq = useRef(0)

  const say = useCallback(function (text) {
    if (!text) { return }
    seq.current += 1
    const row = { id: seq.current, text: String(text), at: Date.now() }
    setNotes(function (rows) { return rows.concat([row]).slice(-KEEP) })
  }, [])

  // Another agent, another conversation. Its notes are not yours.
  useEffect(function () {
    seen.current = null
    /* oxlint-disable-next-line react/set-state-in-effect -- the agent on screen changed, and a
     * note about the last one must not survive the change. */
    setNotes([])
  }, [id])

  useEffect(function () {
    const all = fromSocket || []
    const fresh = all.slice(all.indexOf(seen.current) + 1).map(function (n) {
      seq.current += 1
      return { id: seq.current, text: n.text, at: n.at || Date.now() }
    })
    seen.current = all[all.length - 1] || null
    if (!fresh.length) { return }
    /* oxlint-disable-next-line react/set-state-in-effect -- the socket is an external system
     * and a frame from it is the only thing that can start a note. */
    setNotes(function (rows) { return rows.concat(fresh).slice(-KEEP) })
  }, [id, fromSocket])

  useEffect(function () {
    if (!notes.length) { return undefined }
    const t = setInterval(function () {
      setNotes(function (rows) {
        const live = rows.filter(function (r) { return Date.now() - r.at < LIFE })
        return live.length === rows.length ? rows : live
      })
    }, 1000)
    return function () { clearInterval(t) }
  }, [notes.length])

  return { notes, say }
}

export default useNotes
