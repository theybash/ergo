import { useCallback, useEffect, useRef, useState } from 'react'
import cc from '../../data/api'
import { onHandoff } from '../../data/fleetStore'
import BrowserView from './BrowserView'
import { useDesktopMap, useDesktopTouch } from './desktopTouch'
import { canDecodeDesktopVideo, startDesktopVideo } from './desktopVideo'
import './desktop.css'

const BASE = (import.meta.env && import.meta.env.VITE_CC_API) || ''
const KEYS = {
  Enter: 0xff0d, Backspace: 0xff08, Tab: 0xff09, Escape: 0xff1b,
  ArrowLeft: 0xff51, ArrowRight: 0xff53, ControlLeft: 0xffe3, AltLeft: 0xffe9,
}

function wsUrl(id, stream, view) {
  const url = new URL(`/ws/desktop/${id}`, BASE || window.location.origin)
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
  if (stream) { url.searchParams.set('stream', stream) }
  if (view) { url.searchParams.set('view', view) }
  return url.toString()
}

const paths = {
  back: 'M15 18l-6-6 6-6',
  keyboard: 'M2 6h20v13H2zM6 10h.01M10 10h.01M14 10h.01M18 10h.01M6 14h.01M9 15h6M18 14h.01',
  trackpad: 'M6 2h12a3 3 0 0 1 3 3v14a3 3 0 0 1-3 3H6a3 3 0 0 1-3-3V5a3 3 0 0 1 3-3zM3 15h18m-9 0v7',
  touch: 'M9 13V4a1.5 1.5 0 0 1 3 0v7-1a1.5 1.5 0 0 1 3 0v1a1.5 1.5 0 0 1 3 0v2a1.5 1.5 0 0 1 3 0v2a7 7 0 0 1-7 7h-1a6 6 0 0 1-5-2l-4-5a1.6 1.6 0 0 1 2-2l3 3',
  hand: 'M7 12V7a1.5 1.5 0 0 1 3 0v4-6a1.5 1.5 0 0 1 3 0v5-6a1.5 1.5 0 0 1 3 0v7-5a1.5 1.5 0 0 1 3 0v8a7 7 0 0 1-13 4l-3-4a1.6 1.6 0 0 1 2-2l2 2',
  expand: 'M9 3H3v6m12-6h6v6M3 15v6h6m12-6v6h-6',
  shrink: 'M3 9h6V3m12 6h-6V3M9 21v-6H3m12 6v-6h6',
}

function Icon({ name }) {
  return (
    <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={paths[name]} />
    </svg>
  )
}

function IconButton({ icon, label, className, pressed, onClick }) {
  return (
    <button type="button" className={className} aria-label={label} aria-pressed={pressed}
      title={label} onClick={onClick}>
      <Icon name={icon} />
    </button>
  )
}

function Screen({ id, name, active, onControl, onExit, onNote, view: fleetView }) {
  const root = useRef(null)
  const box = useRef(null)
  const view = useRef(null)
  const map = useRef(null)
  const rfb = useRef(null)
  const input = useRef(null)
  const modifiers = useRef(new Set())
  const escapeAt = useRef(0)
  const lastReveal = useRef(0)
  const revealTimer = useRef(0)
  const [state, setState] = useState('off')
  const [control, setControl] = useState(false)
  const [reason, setReason] = useState('')
  const [keyboard, setKeyboard] = useState(false)
  const [trackpad, setTrackpad] = useState(true)
  const [selectedKeys, setSelectedKeys] = useState([])
  const [full, setFull] = useState(false)
  const [showBar, setShowBar] = useState(true)
  const [screenSize, setScreenSize] = useState(null)
  // Finger control follows the last real touch, not the screen size: a phone in landscape or a
  // WebView that reports a fine pointer froze the cursor.
  const [fingers, setFingers] = useState(function () {
    return typeof matchMedia === 'function' && matchMedia('(pointer: coarse)').matches
  })
  const controlRef = useRef(control)
  controlRef.current = control
  const taking = state === 'on' && control
  const touch = useDesktopTouch({ active: taking, trackpad, mount: box, view, rfb, screenSize })
  const zoomed = touch.camera.scale > 1.01
  useDesktopMap({ scale: touch.camera.scale, view, mount: box, map })

  useEffect(function () {
    function seen(event) { setFingers(event.pointerType === 'touch' || event.pointerType === 'pen') }
    function touched() { setFingers(true) }
    window.addEventListener('pointerdown', seen, true)
    window.addEventListener('touchstart', touched, { capture: true, passive: true })
    return function () {
      window.removeEventListener('pointerdown', seen, true)
      window.removeEventListener('touchstart', touched, { capture: true, passive: true })
    }
  }, [])

  useEffect(function () {
    if (!active || !box.current) { return undefined }
    let gone = false
    let conn = null
    let stopVideo = null
    let pageHidden = false
    let startup
    let open
    const mount = box.current
    const dimensions = new MutationObserver(function () {
      const canvas = mount.querySelector('canvas')
      if (canvas?.width && canvas.height) {
        setScreenSize({ width: canvas.width, height: canvas.height })
      }
    })
    setState('connecting')
    setReason('')
    let latest = 0
    function refreshReason() {
      const request = ++latest
      cc.handoff(id).then(function (result) {
        if (!gone && request === latest) { setReason(result.handoff?.reason || '') }
      }).catch(function () {})
    }
    const offHandoff = onHandoff(function (agent) {
      if (!agent || agent === id) { refreshReason() }
    })
    refreshReason()
    function disconnect() {
      window.clearTimeout(startup)
      stopVideo?.()
      stopVideo = null
      const previous = conn
      conn = null
      rfb.current = null
      previous?.disconnect()
    }
    function syncVisibility() {
      if (pageHidden || document.visibilityState === 'hidden') { disconnect() }
      else if (!gone && !conn) { open?.() }
    }
    function hidePage() { pageHidden = true; syncVisibility() }
    function showPage() { pageHidden = false; syncVisibility() }
    document.addEventListener('visibilitychange', syncVisibility)
    window.addEventListener('pagehide', hidePage)
    window.addEventListener('pageshow', showPage)
    import('@novnc/novnc').then(function (mod) {
      if (gone) { return }
      dimensions.observe(mount, { subtree: true, attributes: true, attributeFilter: ['width', 'height'] })
      function connect(video) {
        disconnect()
        const next = new mod.default(mount, wsUrl(id, video ? 'input' : '', fleetView), { wsProtocols: [] })
        conn = next
        rfb.current = next
        next.viewOnly = !controlRef.current
        next.scaleViewport = true
        next.resizeSession = false
        next.background = 'var(--bg)'
        function current() { return !gone && conn === next }
        function fallback() { if (current()) { connect(false) } }
        if (video) { startup = window.setTimeout(fallback, 5000) }
        next.addEventListener('connect', function () {
          if (!current()) { return }
          if (!video) { setState('on'); return }
          try {
            stopVideo = startDesktopVideo(wsUrl(id, 'h264', fleetView), next._display, function () {
              window.clearTimeout(startup)
              setState('on')
            }, fallback)
          } catch { fallback() }
        })
        next.addEventListener('disconnect', function () {
          if (!current()) { return }
          if (video) { fallback(); return }
          setState('lost')
          setControl(false)
          setKeyboard(false)
          void exitFull()
        })
      }
      open = function () {
        setState('connecting')
        connect(canDecodeDesktopVideo())
      }
      syncVisibility()
    }).catch(function () { if (!gone) { setState('lost') } })
    return function () {
      gone = true
      document.removeEventListener('visibilitychange', syncVisibility)
      window.removeEventListener('pagehide', hidePage)
      window.removeEventListener('pageshow', showPage)
      disconnect()
      dimensions.disconnect()
      offHandoff()
      setControl(false)
      setKeyboard(false)
      setScreenSize(null)
    }
  }, [id, active, fleetView])

  useEffect(function () {
    if (rfb.current) { rfb.current.viewOnly = !control }
    onControl(control)
    return function () { onControl(false) }
  }, [control, onControl])

  useEffect(function () {
    if (!keyboard) { return undefined }
    const visual = window.visualViewport
    if (!visual) { return undefined }
    const page = root.current
    function resize() { page.style.setProperty('--dk-viewport', visual.height + 'px') }
    resize()
    visual.addEventListener('resize', resize)
    return function () {
      visual.removeEventListener('resize', resize)
      page.style.removeProperty('--dk-viewport')
    }
  }, [keyboard])

  useEffect(function () {
    function changed() {
      if (document.fullscreenElement !== root.current) { setFull(false) }
    }
    document.addEventListener('fullscreenchange', changed)
    return function () {
      window.clearTimeout(revealTimer.current)
      document.removeEventListener('fullscreenchange', changed)
    }
  }, [])

  function revealBar() {
    if (Date.now() - lastReveal.current < 180) { return }
    lastReveal.current = Date.now()
    setShowBar(true)
    window.clearTimeout(revealTimer.current)
    revealTimer.current = window.setTimeout(function () { setShowBar(false) }, 2000)
  }

  async function toggleFull() {
    if (full) { await exitFull(); return }
    setFull(true)
    revealBar()
    try {
      await root.current.requestFullscreen()
      try { await navigator.keyboard?.lock(['Escape']) } catch { /* Browser shortcut */ }
    } catch { /* The app can still fill its window. */ }
  }

  async function exitFull() {
    setFull(false)
    navigator.keyboard?.unlock()
    if (document.fullscreenElement === root.current) { await document.exitFullscreen().catch(function () {}) }
  }

  async function giveBack() {
    input.current?.blur()
    rfb.current?.blur()
    modifiers.current.clear()
    setSelectedKeys([])
    setControl(false)
    setKeyboard(false)
    void exitFull()
    try {
      await cc.giveBack(id)
      setReason('')
    } catch (error) {
      onNote('Could not clear the handoff. ' + error.message)
    }
  }

  useEffect(function () {
    if (!control || !active) { return undefined }
    function onKey(event) {
      if (event.key !== 'Escape' || event.repeat) { return }
      const now = Date.now()
      if (now - escapeAt.current < 650) {
        event.preventDefault()
        event.stopPropagation()
        escapeAt.current = 0
        void giveBack()
      } else {
        escapeAt.current = now
      }
    }
    window.addEventListener('keydown', onKey, true)
    return function () { window.removeEventListener('keydown', onKey, true) }
  }, [id, control, active, onNote])

  function send(key) {
    const conn = rfb.current
    if (!conn) { return }
    const held = [...modifiers.current]
    for (const modifier of held) { conn.sendKey(KEYS[modifier], modifier, true) }
    if (KEYS[key]) {
      conn.sendKey(KEYS[key], key)
    } else {
      for (const ch of key) {
        const code = ch.codePointAt(0)
        conn.sendKey(code <= 0xff ? code : 0x01000000 | code, null)
      }
    }
    for (const modifier of held.reverse()) { conn.sendKey(KEYS[modifier], modifier, false) }
    if (held.length) {
      modifiers.current.clear()
      setSelectedKeys([])
    }
  }

  function selectModifier(key) {
    if (modifiers.current.has(key)) { modifiers.current.delete(key) } else { modifiers.current.add(key) }
    setSelectedKeys([...modifiers.current])
  }

  function toggleKeyboard() {
    if (keyboard) {
      input.current?.blur()
      setKeyboard(false)
      touch.closeKeyboard()
      return
    }
    touch.openKeyboard()
    setKeyboard(true)
    input.current?.focus({ preventScroll: true })
  }

  function inputChange(event) {
    const field = event.target
    const entry = event.nativeEvent
    if (entry.isComposing || entry.inputType === 'insertCompositionText') { return }
    if (entry.inputType === 'deleteContentBackward') { send('Backspace') }
    else if (field.value) { send(field.value) }
    field.value = ''
  }

  function keepKeyboard(event) { event.preventDefault() }

  const status = state === 'on' ? 'Watching' : state === 'connecting' ? 'Connecting' : 'Not connected'
  const size = {
    '--dk-zoom': touch.camera.scale,
    ...(screenSize ? { '--dk-native-width': screenSize.width + 'px',
      '--dk-native-height': screenSize.height + 'px', '--dk-native-ratio': screenSize.width / screenSize.height } : {}),
  }

  return (
    <div ref={root} className={`dk${full ? ' dk-full' : ''}${taking ? ' dk-controlled' : ''}${keyboard ? ' dk-key-open' : ''}${fingers ? ' dk-fingers' : ''}`}
      style={size} onPointerMove={function (event) { if (full && event.clientY < 65) { revealBar() } }}
      onPointerDown={function () { if (full) { revealBar() } }}>
      {taking ? (
        <header className="dk-phone-head">
          <IconButton icon="back" label="Back to chat" onClick={onExit} />
          <span>{name}</span>
          <span className="dk-title">Desktop</span>
        </header>
      ) : null}
      {!taking ? (
        <div className="dk-watch" aria-live="polite">
          <span>{status}</span>
          {state === 'on' ? (
            <button type="button" onClick={function () { setControl(true) }}>Take over</button>
          ) : null}
        </div>
      ) : null}
      <div className="dk-view" ref={view} onMouseDown={keyboard ? keepKeyboard : undefined}>
        <div className="dk-screen" ref={box} />
        {taking ? <div className="dk-touch-layer" {...touch.handlers} aria-hidden="true" /> : null}
        {touch.cursor ? <span className="dk-pointer" aria-hidden="true"
          style={{ left: touch.cursor.x, top: touch.cursor.y }} /> : null}
        {zoomed ? (
          <>
            {!keyboard ? <button type="button" className="dk-zoom" aria-label="Reset desktop zoom" onClick={touch.reset}>
              Zoomed {touch.camera.scale.toFixed(1)}x · pan with two fingers
            </button> : null}
            <canvas ref={map} className="dk-map" width="76"
              height={Math.round(screenSize ? 76 * screenSize.height / screenSize.width : 50)}
              aria-label="Desktop mini-map" />
          </>
        ) : null}
      </div>
      {taking ? (
        <div className={`dk-controls${full && !showBar ? ' dk-controls-quiet' : ''}`}
          onFocus={function () { if (full) { revealBar() } }}>
          <div className="dk-bar" aria-label="Desktop controls" onMouseDown={keyboard ? keepKeyboard : undefined}>
            <span className="dk-state"><i aria-hidden="true"></i><span className="dk-mobile-label">You</span>
              <span className="dk-wide-label">You have it · {name} waits</span></span>
            <IconButton className="dk-phone-control dk-key-toggle" icon="keyboard" label="Keyboard"
              pressed={keyboard} onClick={toggleKeyboard} />
            <IconButton className="dk-phone-control" icon="trackpad" label="Trackpad"
              pressed={trackpad} onClick={function () { setTrackpad(true) }} />
            <IconButton className="dk-phone-control" icon="touch" label="Direct touch"
              pressed={!trackpad} onClick={function () { setTrackpad(false) }} />
            <IconButton icon="hand" label="Give back" onClick={giveBack} />
            <IconButton icon={full ? 'shrink' : 'expand'} label={full ? 'Exit full screen' : 'Full screen'}
              onClick={toggleFull} />
          </div>
        </div>
      ) : null}
      {taking && reason && !full && !keyboard ? <p className="dk-reason">{name} is waiting for you to {reason.replace(/^[A-Z]/, function (ch) { return ch.toLowerCase() }).replace(/[.!?]$/, '')}. Tap the hand when you are done.</p> : null}
      {taking ? (
        <div className={`dk-keyboard${keyboard ? ' dk-typing' : ''}`}>
          {keyboard ? (
            <div className="dk-keys" onMouseDown={keepKeyboard}>
              {[['Esc', 'Escape'], ['Tab', 'Tab'], ['Ctrl', 'ControlLeft'], ['Alt', 'AltLeft'],
                ['←', 'ArrowLeft'], ['→', 'ArrowRight']].map(function ([label, key]) {
                const modifier = key === 'ControlLeft' || key === 'AltLeft'
                return (
                  <button key={key} type="button" aria-pressed={modifier ? selectedKeys.includes(key) : undefined}
                    onClick={function () { if (modifier) { selectModifier(key) } else { send(key) } }}>{label}</button>
                )
              })}
              <button type="button" onClick={async function () {
                try { send(await navigator.clipboard.readText()) } catch { input.current?.focus() }
              }}>Paste</button>
            </div>
          ) : null}
          <input ref={input} className="dk-key-input" aria-label="Type to the desktop"
            tabIndex={-1} autoCapitalize="none" inputMode="text" onChange={inputChange}
            onCompositionEnd={function (event) { send(event.data); event.currentTarget.value = '' }}
            onKeyDown={function (event) {
              if (event.key === 'Enter' || event.key === 'Backspace') {
                event.preventDefault()
                send(event.key)
              }
            }} />
        </div>
      ) : null}
    </div>
  )
}

export default function DesktopView(props) {
  const { id, active, view, onControl: reportControl } = props
  const streamKey = `${id}:${view}`
  const [mode, setMode] = useState('screen')
  const [control, setControl] = useState(false)
  const onControl = useCallback(function (value) {
    setControl(value)
    reportControl(value)
  }, [reportControl])

  return (
    <div className="dk-wrap">
      {control ? null : (
        <div className="dk-modes" role="tablist" aria-label="Desktop mode">
          <button type="button" role="tab" aria-selected={mode === 'screen'}
            onClick={function () { setMode('screen') }}>Screen</button>
          <button type="button" role="tab" aria-selected={mode === 'page'}
            onClick={function () { setMode('page') }}>Page</button>
        </div>
      )}
      {mode === 'screen' ? <Screen key={streamKey} {...props} onControl={onControl} />
        : <BrowserView key={streamKey} id={id} active={active} view={view} />}
    </div>
  )
}
