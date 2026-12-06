export function canDecodeDesktopVideo() {
  return typeof VideoDecoder === 'function' && typeof EncodedVideoChunk === 'function'
}

function pictureInfo(data) {
  let codec
  // A three-byte start code also matches the end of a four-byte start code.
  for (let i = 0; i + 3 < data.length; i += 1) {
    if (data[i] !== 0 || data[i + 1] !== 0 || data[i + 2] !== 1) { continue }
    const type = data[i + 3] & 31
    if (type === 7 && i + 6 < data.length) {
      const profile = Array.from(data.subarray(i + 4, i + 7), byte => byte.toString(16).padStart(2, '0'))
      codec = 'avc1.' + profile.join('')
    }
    if (type === 5 || type === 1) { return { key: type === 5, codec } }
  }
  return null
}

export function startDesktopVideo(url, display, onReady, onFailure) {
  let stopped = false
  let ready = false
  let timestamp = 0
  let watchdog
  const decoder = new VideoDecoder({
    output(frame) {
      try {
        if (stopped) { return }
        const { displayWidth: width, displayHeight: height } = frame
        if (width !== display.width || height !== display.height) { fail(); return }
        // Use the same canvas and back buffer as the VNC input connection.
        display.drawImage(frame, 0, 0, width, height, 0, 0, width, height)
        display.flip()
        window.clearTimeout(watchdog)
        watchdog = window.setTimeout(fail, 12000)
        if (!ready) {
          ready = true
          onReady()
        }
      } catch {
        fail()
      } finally {
        frame.close()
      }
    },
    error: fail,
  })
  const socket = new WebSocket(url)
  socket.binaryType = 'arraybuffer'
  const heartbeat = window.setInterval(function () {
    if (socket.readyState === WebSocket.OPEN) { socket.send('keepalive') }
  }, 5000)

  function stop() {
    if (stopped) { return }
    stopped = true
    window.clearInterval(heartbeat)
    window.clearTimeout(watchdog)
    if (decoder.state !== 'closed') { decoder.close() }
    socket.close()
  }

  function fail() {
    if (stopped) { return }
    stop()
    onFailure()
  }

  socket.addEventListener('error', fail)
  socket.addEventListener('close', fail)
  socket.addEventListener('message', function (event) {
    if (stopped || !(event.data instanceof ArrayBuffer)) { return }
    const data = new Uint8Array(event.data)
    const picture = pictureInfo(data)
    if (!picture) { return }
    try {
      if (decoder.state === 'unconfigured') {
        if (!picture.key || !picture.codec) { return }
        decoder.configure({ codec: picture.codec, optimizeForLatency: true })
      }
      if (decoder.decodeQueueSize > 10) { fail(); return }
      timestamp += 41667
      decoder.decode(new EncodedVideoChunk({
        timestamp, type: picture.key ? 'key' : 'delta', data,
      }))
    } catch {
      fail()
    }
  })
  return stop
}
