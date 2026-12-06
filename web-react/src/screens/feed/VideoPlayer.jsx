/* The feed's video player ("Can you get a better video player where I
   can go double tap back, double tap forward full screen, naturally goes in the horizontal mode
   And it has a thumbnail").

   thumbnail     a frame from a second in, drawn once and kept for the session; the phone's web
                 view shows a black box for a video that has not played
   double tap    left third back 10 s, right third forward 10 s; a single tap shows or hides the
                 controls, or starts a video that has not played yet
   full screen   in the app, the player covers the page and the app turns the phone sideways for a
                 wide video (CCNative videoMode); the app's web view refuses the browser's own full
                 screen. In a browser, the browser's full screen and a landscape lock where allowed. */

import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { inApp, tellApp } from '../../shell/native'
import './video.css'

const SKIP = 10
const TAP_MS = 280
const HIDE_MS = 2500
const thumbs = new Map()

export function thumbnail(src) {
  if (thumbs.has(src)) { return thumbs.get(src) }
  const made = new Promise(function (done) {
    const v = document.createElement('video')
    v.muted = true
    v.preload = 'auto'
    v.playsInline = true
    v.src = src
    const give = function (url) { v.removeAttribute('src'); v.load(); done(url) }
    const timer = window.setTimeout(function () { give('') }, 15000)
    v.addEventListener('loadedmetadata', function () {
      v.currentTime = Math.min(1, (v.duration || 2) / 10)
    }, { once: true })
    v.addEventListener('seeked', function () {
      window.clearTimeout(timer)
      try {
        const c = document.createElement('canvas')
        const w = v.videoWidth || 640
        c.width = Math.min(w, 960)
        c.height = Math.round(c.width * (v.videoHeight || 360) / w)
        c.getContext('2d').drawImage(v, 0, 0, c.width, c.height)
        give(c.toDataURL('image/jpeg', 0.8))
      } catch { give('') }
    }, { once: true })
    v.addEventListener('error', function () { window.clearTimeout(timer); give('') }, { once: true })
  })
  thumbs.set(src, made)
  return made
}

function clock(s) {
  if (!isFinite(s) || s < 0) { s = 0 }
  const m = Math.floor(s / 60)
  const r = Math.floor(s % 60)
  return m + ':' + (r < 10 ? '0' : '') + r
}

const ICON = {
  play: <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M8 5.5v13l11-6.5z" /></svg>,
  pause: <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><rect x="6.5" y="5" width="4" height="14" rx="1" /><rect x="13.5" y="5" width="4" height="14" rx="1" /></svg>,
  full: <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true"><path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5" /></svg>,
  exit: <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true"><path d="M9 4v5H4M15 4v5h5M9 20v-5H4M15 20v-5h5" /></svg>,
  sound: <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M4 9.5h3.5L12 6v12l-4.5-3.5H4z" /><path d="M16 9a4 4 0 0 1 0 6" /></svg>,
  muted: <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M4 9.5h3.5L12 6v12l-4.5-3.5H4z" /><path d="M16 10l4 4M20 10l-4 4" /></svg>,
}

export default function VideoPlayer({ src, alt }) {
  const video = useRef(null)
  const box = useRef(null)
  const taps = useRef({ at: 0, timer: 0 })
  const hide = useRef(0)
  const [poster, setPoster] = useState('')
  const [playing, setPlaying] = useState(false)
  const [started, setStarted] = useState(false)
  const [shown, setShown] = useState(true)
  const [time, setTime] = useState(0)
  const [length, setLength] = useState(0)
  const [muted, setMuted] = useState(true)
  const [full, setFull] = useState(false)
  const [skip, setSkip] = useState(null)

  useEffect(function () {
    let live = true
    thumbnail(src).then(function (url) { if (live && url) { setPoster(url) } })
    return function () { live = false }
  }, [src])

  function wake() {
    setShown(true)
    window.clearTimeout(hide.current)
    hide.current = window.setTimeout(function () {
      if (video.current && !video.current.paused) { setShown(false) }
    }, HIDE_MS)
  }

  function toggle() {
    const v = video.current
    if (!v) { return }
    if (v.paused) { setStarted(true); v.play().catch(function () {}) } else { v.pause() }
    wake()
  }

  function jump(by) {
    const v = video.current
    if (!v) { return }
    v.currentTime = Math.max(0, Math.min((v.duration || 0) - 0.1, v.currentTime + by))
    setSkip({ side: by < 0 ? 'back' : 'fwd', n: Date.now() })
  }

  function tap(e) {
    if (e.target.closest('.vp-bar, .vp-big')) { return }
    const r = box.current.getBoundingClientRect()
    const x = (e.clientX - r.left) / r.width
    const now = Date.now()
    const t = taps.current
    if (now - t.at < TAP_MS && started && (x < 1 / 3 || x > 2 / 3)) {
      window.clearTimeout(t.timer)
      t.at = 0
      jump(x < 1 / 3 ? -SKIP : SKIP)
      return
    }
    t.at = now
    window.clearTimeout(t.timer)
    t.timer = window.setTimeout(function () {
      if (!started) { toggle(); return }
      if (shown && !video.current.paused) { setShown(false) } else { wake() }
    }, TAP_MS)
  }

  useEffect(function () {
    if (!skip) { return undefined }
    const t = window.setTimeout(function () { setSkip(null) }, 600)
    return function () { window.clearTimeout(t) }
  }, [skip])

  function wide() {
    const v = video.current
    return !!v && v.videoWidth > v.videoHeight
  }

  function goFull() {
    if (inApp()) {
      setFull(true)
      tellApp('videoMode', { on: true, landscape: wide() })
    } else if (box.current && box.current.requestFullscreen) {
      box.current.requestFullscreen().then(function () {
        setFull(true)
        if (wide() && screen.orientation && screen.orientation.lock) {
          screen.orientation.lock('landscape').catch(function () {})
        }
      }).catch(function () { setFull(true) })
    } else { setFull(true) }
    wake()
  }

  function leaveFull() {
    setFull(false)
    if (inApp()) { tellApp('videoMode', { on: false }) }
    if (document.fullscreenElement) { document.exitFullscreen().catch(function () {}) }
  }

  useEffect(function () {
    function out() { if (!document.fullscreenElement && !inApp()) { setFull(false) } }
    document.addEventListener('fullscreenchange', out)
    return function () { document.removeEventListener('fullscreenchange', out) }
  }, [])

  // Back closes full screen, and leaving the page never leaves the phone sideways.
  useEffect(function () {
    if (!full || !inApp()) { return undefined }
    function back() { leaveFull() }
    window.history.pushState({ vp: 1 }, '')
    window.addEventListener('popstate', back)
    return function () {
      window.removeEventListener('popstate', back)
      tellApp('videoMode', { on: false })
    }
  }, [full])

  const player = (
    <div ref={box} className={'vp' + (full ? ' vp-full' : '') + (shown ? '' : ' vp-quiet')}
      onClick={function (e) { e.stopPropagation(); tap(e) }}
      onPointerDown={function (e) { e.stopPropagation() }} onPointerMove={function (e) { e.stopPropagation() }}
      onPointerUp={function (e) { e.stopPropagation() }}>
      <video ref={video} src={src} poster={poster || undefined} muted={muted} playsInline preload="metadata"
        aria-label={alt || 'video'}
        onPlay={function () { setPlaying(true); wake() }}
        onPause={function () { setPlaying(false); setShown(true) }}
        onEnded={function () { setPlaying(false); setShown(true) }}
        onTimeUpdate={function (e) { setTime(e.currentTarget.currentTime) }}
        onLoadedMetadata={function (e) { setLength(e.currentTarget.duration) }}></video>
      {skip ? <div key={skip.n} className={'vp-skip ' + skip.side}>{skip.side === 'back' ? '−' : '+'}{SKIP} s</div> : null}
      {!playing ? (
        <button type="button" className="vp-big" aria-label="Play" onClick={function (e) { e.stopPropagation(); toggle() }}>{ICON.play}</button>
      ) : null}
      <div className="vp-bar" onClick={function (e) { e.stopPropagation(); wake() }}>
        <button type="button" aria-label={playing ? 'Pause' : 'Play'} onClick={toggle}>{playing ? ICON.pause : ICON.play}</button>
        <span className="vp-time">{clock(time)} / {clock(length)}</span>
        <input type="range" min="0" max={length || 0} step="0.1" value={Math.min(time, length || 0)} aria-label="Seek"
          onChange={function (e) { const v = video.current; if (v) { v.currentTime = Number(e.target.value); setTime(v.currentTime) } wake() }} />
        <button type="button" aria-label={muted ? 'Sound on' : 'Sound off'} onClick={function () { setMuted(!muted); wake() }}>{muted ? ICON.muted : ICON.sound}</button>
        {/* Download: the phone's own controls had it, and this player replaced them (14 Nov). */}
        <a className="vp-dl" href={src} download={decodeURIComponent(String(src).split('/').pop().split('?')[0])} aria-label="Download"
          onClick={function (e) { e.stopPropagation() }}>
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12 4v11M7 10l5 5 5-5M5 20h14"></path></svg>
        </a>
        <button type="button" aria-label={full ? 'Leave full screen' : 'Full screen'} onClick={full ? leaveFull : goFull}>{full ? ICON.exit : ICON.full}</button>
      </div>
    </div>
  )
  // In the app the full screen player sits on the body, above every bar and card.
  return full && inApp() ? <>{createPortal(player, document.body)}<div className="vp-hold"></div></> : player
}
