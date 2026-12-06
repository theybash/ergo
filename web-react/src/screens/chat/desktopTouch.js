import { useEffect, useRef, useState } from 'react'

const HOME = { scale: 1, x: 0, y: 0 }
const SLOP = 7

function clamp(n, lo, hi) { return Math.max(lo, Math.min(n, hi)) }

function pair(points) {
  const [a, b] = [...points.values()]
  return { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2, span: Math.hypot(a.x - b.x, a.y - b.y) }
}

function bound(camera, canvas, view) {
  const dx = Math.max(0, (canvas.offsetWidth * camera.scale - view.clientWidth) / 2)
  const dy = Math.max(0, (canvas.offsetHeight * camera.scale - view.clientHeight) / 2)
  return { scale: camera.scale, x: clamp(camera.x, -dx, dx), y: clamp(camera.y, -dy, dy) }
}

function pixel(point, canvas) {
  const rect = canvas.getBoundingClientRect()
  return { x: clamp((point.x - rect.left) / rect.width, 0, 1),
    y: clamp((point.y - rect.top) / rect.height, 0, 1) }
}

function around(point, canvas, scale) {
  return { scale, x: (0.5 - point.x) * canvas.offsetWidth * scale,
    y: (0.5 - point.y) * canvas.offsetHeight * scale }
}

function sendPointer(conn, canvas, point, mask) {
  // noVNC has a public key API. Its own pointer path takes CSS coordinates before camera zoom.
  conn?._sendMouse(Math.round(point.x * (canvas.offsetWidth - 1)),
    Math.round(point.y * (canvas.offsetHeight - 1)), mask)
}

export function useDesktopTouch({ active, trackpad, mount, view, rfb, screenSize }) {
  const [camera, setCamera] = useState(HOME)
  const [cursor, setCursor] = useState(null)
  const cameraRef = useRef(HOME)
  const keyboardFocus = useRef(null)
  const gesture = useRef(null)
  const pointer = useRef({ x: 0.5, y: 0.5 })

  // Trackpad mode: the dot is the only cursor a phone has, so it always shows, from the moment
  // he takes over, and follows zoom, pan and resize.
  function placeCursor() {
    const canvas = mount.current?.querySelector('canvas')
    const box = view.current
    if (!active || !trackpad || !canvas?.offsetWidth || !box) { setCursor(null); return }
    const rect = canvas.getBoundingClientRect()
    const bounds = box.getBoundingClientRect()
    setCursor({ x: rect.left - bounds.left + rect.width * pointer.current.x,
      y: rect.top - bounds.top + rect.height * pointer.current.y })
  }

  useEffect(function () {
    placeCursor()
    // The canvas can size itself a frame after the camera or screen changes.
    const frame = requestAnimationFrame(placeCursor)
    return function () { cancelAnimationFrame(frame) }
  }, [active, trackpad, camera, screenSize])

  function moveCamera(next) {
    cameraRef.current = next
    setCamera(next)
  }

  useEffect(function () {
    const canvas = mount.current?.querySelector('canvas')
    if (!canvas) { return undefined }
    if (camera.scale > 1) {
      canvas.style.transform = `translate(${camera.x}px, ${camera.y}px) scale(${camera.scale})`
    } else {
      canvas.style.removeProperty('transform')
    }
    return function () { canvas.style.removeProperty('transform') }
  }, [camera, mount, screenSize])

  useEffect(function () {
    if (!active) {
      gesture.current = null
      keyboardFocus.current = null
      pointer.current = { x: 0.5, y: 0.5 }
      moveCamera(HOME)
      setCursor(null)
      return undefined
    }
    const container = view.current
    const observer = new ResizeObserver(function () {
      const canvas = mount.current?.querySelector('canvas')
      const camera = cameraRef.current
      if (canvas && camera.scale > 1) {
        const focus = keyboardFocus.current
        moveCamera(bound(focus ? around(focus, canvas, camera.scale) : camera, canvas, container))
      }
      placeCursor()
    })
    observer.observe(container)
    return function () { observer.disconnect() }
  }, [active, view, mount])

  function down(event) {
    if (event.pointerType !== 'touch') { return }
    const canvas = mount.current.querySelector('canvas')
    if (!canvas?.offsetWidth) { return }
    if (gesture.current?.points.size >= 2) { return }
    event.currentTarget.setPointerCapture(event.pointerId)
    const hit = { x: event.clientX, y: event.clientY }
    const g = gesture.current || { points: new Map(), at: Date.now(), first: hit,
      dragged: false, moved: false, two: null }
    gesture.current = g
    g.points.set(event.pointerId, hit)
    if (g.points.size === 2) {
      if (g.dragged) { sendPointer(rfb.current, canvas, pointer.current, 0) }
      g.two = { start: pair(g.points), camera: cameraRef.current, wheelX: 0, wheelY: 0 }
    } else if (g.points.size === 1 && !trackpad) {
      pointer.current = pixel(hit, canvas)
    }
  }

  function movePair(g, canvas) {
    const next = pair(g.points)
    const { start, camera } = g.two
    const ratio = next.span / Math.max(1, start.span)
    const dx = next.x - start.x
    const dy = next.y - start.y
    if (Math.abs(next.span - start.span) > SLOP || Math.hypot(dx, dy) > SLOP) {
      g.moved = true
      keyboardFocus.current = null
    }
    if (Math.abs(ratio - 1) > 0.06) { g.two.pinching = true }
    if (g.two.pinching || camera.scale > 1) {
      const scale = clamp(camera.scale * ratio, 1, 4)
      const zoom = scale / camera.scale
      const rect = view.current.getBoundingClientRect()
      const anchorX = start.x - rect.left - rect.width / 2
      const anchorY = start.y - rect.top - rect.height / 2
      moveCamera(bound({ scale, x: anchorX + dx - (anchorX - camera.x) * zoom,
        y: anchorY + dy - (anchorY - camera.y) * zoom }, canvas, view.current))
      return
    }
    if (!trackpad || !g.moved) { return }
    const wheelX = Math.round(dx / 22)
    const wheelY = Math.round(dy / 22)
    const steps = [[wheelX - g.two.wheelX, 32, 64], [wheelY - g.two.wheelY, 8, 16]]
    for (const [step, up, down] of steps) {
      for (let i = 0; i < Math.min(6, Math.abs(step)); i += 1) {
        sendPointer(rfb.current, canvas, pointer.current, step > 0 ? up : down)
        sendPointer(rfb.current, canvas, pointer.current, 0)
      }
    }
    g.two.wheelX = wheelX
    g.two.wheelY = wheelY
  }

  function move(event) {
    const g = gesture.current
    if (!g?.points.has(event.pointerId)) { return }
    const canvas = mount.current.querySelector('canvas')
    if (!canvas?.offsetWidth) { return }
    const last = g.points.get(event.pointerId)
    const hit = { x: event.clientX, y: event.clientY }
    g.points.set(event.pointerId, hit)
    if (g.two) {
      if (g.points.size === 2) { movePair(g, canvas) }
      return
    }
    if (Math.hypot(hit.x - g.first.x, hit.y - g.first.y) > SLOP) { g.moved = true }
    if (trackpad) {
      const rect = canvas.getBoundingClientRect()
      pointer.current = { x: clamp(pointer.current.x + (hit.x - last.x) / rect.width, 0, 1),
        y: clamp(pointer.current.y + (hit.y - last.y) / rect.height, 0, 1) }
      placeCursor()
      sendPointer(rfb.current, canvas, pointer.current, 0)
    } else {
      if (!g.dragged && g.moved) {
        sendPointer(rfb.current, canvas, pointer.current, 1)
        g.dragged = true
      }
      pointer.current = pixel(hit, canvas)
      if (g.dragged) { sendPointer(rfb.current, canvas, pointer.current, 1) }
    }
  }

  function end(event) {
    const g = gesture.current
    if (!g?.points.delete(event.pointerId) || g.points.size) { return }
    gesture.current = null
    const canvas = mount.current.querySelector('canvas')
    if (!canvas?.offsetWidth) { return }
    const tap = event.type === 'pointerup' && !g.moved && Date.now() - g.at < 350
    if (tap && (!g.two || trackpad)) {
      sendPointer(rfb.current, canvas, pointer.current, g.two ? 4 : 1)
      sendPointer(rfb.current, canvas, pointer.current, 0)
    } else if (g.dragged && !g.two) {
      sendPointer(rfb.current, canvas, pointer.current, 0)
    }
  }

  function reset() {
    keyboardFocus.current = null
    moveCamera(HOME)
  }

  function openKeyboard() {
    const canvas = mount.current?.querySelector('canvas')
    if (cameraRef.current.scale > 1 || !canvas?.offsetWidth) { return }
    keyboardFocus.current = pointer.current
    moveCamera(bound(around(keyboardFocus.current, canvas, 2.3), canvas, view.current))
  }

  return { camera, cursor: trackpad ? cursor : null, reset, openKeyboard,
    closeKeyboard: function () { if (keyboardFocus.current) { reset() } },
    handlers: { onPointerDown: down, onPointerMove: move, onPointerUp: end, onPointerCancel: end } }
}

export function useDesktopMap({ scale, view, mount, map }) {
  useEffect(function () {
    if (scale <= 1.01) { return undefined }
    function draw() {
      const canvas = mount.current?.querySelector('canvas')
      const mini = map.current
      if (!canvas?.width || !mini) { return }
      const ctx = mini.getContext('2d')
      const region = view.current.getBoundingClientRect()
      const page = canvas.getBoundingClientRect()
      const centreX = (region.left + region.width / 2 - page.left) / page.width
      const centreY = (region.top + region.height / 2 - page.top) / page.height
      ctx.drawImage(canvas, 0, 0, mini.width, mini.height)
      ctx.strokeStyle = '#5ad4a8'
      ctx.fillStyle = '#5ad4a833'
      ctx.lineWidth = 1
      const w = mini.width / scale - 1
      const h = mini.height / scale - 1
      const x = clamp(centreX * mini.width - w / 2, 0.5, mini.width - w - 0.5)
      const y = clamp(centreY * mini.height - h / 2, 0.5, mini.height - h - 0.5)
      ctx.fillRect(x, y, w, h)
      ctx.strokeRect(x, y, w, h)
    }
    draw()
    const timer = window.setInterval(draw, 140)
    return function () { window.clearInterval(timer) }
  }, [scale, mount, view, map])
}
