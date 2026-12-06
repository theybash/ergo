// A real React log in Chrome, with local history fixtures and no daemon requests.
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { mkdtemp, readFile, writeFile, truncate, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { createServer } from '../web-react/node_modules/vite/dist/node/index.js'

const root = fileURLToPath(new URL('../web-react/', import.meta.url))
const fixture = await mkdtemp(join(root, '.scroll-check-'))
const profile = await mkdtemp(join(tmpdir(), 'ergo-scroll-'))
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms))
let server, chrome, ws
try {
  await writeFile(join(fixture, 'index.html'), `<meta name="viewport" content="width=device-width, initial-scale=1"><style>
body{margin:0}.turn{min-height:120px;margin:16px}.turn:nth-child(3n){min-height:190px}
.recap{height:70px}.chat-scroll{overflow:visible;height:auto}
@media(min-width:720px){.chat-scroll{height:600px;overflow-y:auto}}
</style><div id="root"></div><script type="module" src="./fixture.jsx"></script>`)
  await writeFile(join(fixture, 'fixture.jsx'), `
import React, { useEffect, useLayoutEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import Log from '../src/screens/chat/Log.jsx'
import useScrollMemory from '../src/shell/scrollMemory'
import '../src/screens/chat/chat.css'
const row = n => ({ key: 'message-' + n, kind: 'text', who: n % 2 ? 'agent' : 'operator',
  text: 'Message ' + n, at: '2026-10-30T10:00:00Z' })
function Fixture() {
  const [rows, setRows] = useState(Array.from({length: 12}, (_, i) => row(100 + i)))
  // A later layout effect models new history content settling after Log measures it.
  useLayoutEffect(() => {
    document.querySelector('.log').style.paddingTop = (rows.length - 12) * 3.65 + 'px'
  }, [rows.length])
  window.requests = window.requests || 0
  return <Log id="fixture" active rows={rows} hasMore cards={[]} calls={[]} shownJobs={[]}
    recap={{kicker:'Recap',body:'A fixed introduction'}}
    loadOlder={() => {
      window.requests++
      window.releaseOlder = () => setRows(old => Array.from({length: 20}, (_, i) => row(Number(old[0].key.split('-')[1]) - 20 + i)).concat(old))
    }} />
}
// Deliver a queued detached observer callback after Fleet restores its position.
// This makes the real Back race deterministic instead of depending on frame timing.
const NativeObserver = window.ResizeObserver
window.ResizeObserver = class extends NativeObserver {
  constructor(callback) { super(callback); this.callback = callback }
  observe(node) {
    if (node.classList.contains('chat-scroll')) window.oldPin = () => this.callback([], this)
    super.observe(node)
  }
}
function Fleet() {
  useScrollMemory('screen:fleet', true)
  useLayoutEffect(() => { requestAnimationFrame(() => {
    if (window.oldPin) { window.oldPin(); window.pinDelivered = true }
  }) }, [])
  return <div id="fleet" style={{height:1520}}><button style={{marginTop:320}} onClick={() => {
    history.pushState({}, '', '#chat'); window.dispatchEvent(new PopStateEvent('popstate')); window.scrollTo(0,0)
  }}>Open chat</button></div>
}
function BackFixture() {
  const [chat, setChat] = useState(location.hash === '#chat')
  useEffect(() => {
    const route = () => setChat(location.hash === '#chat')
    window.addEventListener('popstate', route)
    return () => window.removeEventListener('popstate', route)
  }, [])
  return chat ? <Log id="back" active rows={Array.from({length:12}, (_, i) => row(i))}
    cards={[]} calls={[]} shownJobs={[]} /> : <Fleet />
}
const root = createRoot(document.getElementById('root'))
if (new URLSearchParams(location.search).has('features')) {
  import('./features.jsx').then(({default: mount}) => mount(root))
} else if (location.search === '?typing' || location.search === '?input') {
  const inputCheck = location.search === '?input'
  if (inputCheck) {
    const viewport = Object.assign(new EventTarget(), {height: innerHeight, offsetTop: 0, scale: 1})
    Object.defineProperty(window, 'visualViewport', {value: viewport})
    window.resizeKeyboard = (height) => { viewport.height = height; viewport.dispatchEvent(new Event('resize')) }
    Object.defineProperty(navigator.mediaDevices, 'getUserMedia', {
      value: async () => ({ getTracks: () => [{ stop() {} }] }),
    })
    window.AudioContext = class {
      state = 'running'
      async resume() {}
      async close() {}
      createMediaStreamSource() { return { connect() {} } }
      createAnalyser() { return { getByteTimeDomainData: wave => wave.fill(128) } }
    }
    window.MediaRecorder = class {
      static isTypeSupported() { return true }
      start() {}
      stop() {
        this.ondataavailable?.({ data: new Blob(['fixture audio']) })
        this.onstop?.()
      }
    }
  }
  const agent = { id: 'fixture', name: 'Fixture', state: 'green' }
  const messages = Array.from({length: inputCheck ? 40 : 1200}, (_, i) => ({ ...row(i), pos: String(i) }))
  window.fetch = async function (url) {
    const path = new URL(url, location.href).pathname
    if (path === '/api/dictate/session') {
      await new Promise(resolve => { window.finishDictateSession = resolve })
      return new Response('{"engine":"record"}')
    }
    if (path === '/api/voice/heard') {
      return new Response('{"text":"words for the draft"}')
    }
    if (path === '/api/agents/fixture/message') {
      window.sendCount = (window.sendCount || 0) + 1
      await new Promise(resolve => { window.finishSend = resolve })
      return new Response('{"ok":true}')
    }
    const data = path.endsWith('/messages') ? { messages, more: false } : {}
    return new Response(JSON.stringify(data), { headers: { 'Content-Type': 'application/json' } })
  }
  window.EventSource = class {
    addEventListener(name, fn) {
      if (name === 'full') setTimeout(() => fn({data: JSON.stringify({v: 1, agents: [agent]})}), 0)
    }
    close() {}
  }
  window.WebSocket = class { close() {} }
  Promise.all([
    import('../src/screens/chat/index.jsx'), import('../src/screens/feed/QACard.jsx'),
    import('../src/shell/nav.js'), inputCheck ? import('../src/styles/app.css') : null,
  ]).then(([{default: Chat}, {QAPage}, nav]) => {
    window.addEventListener('popstate', nav.popped)
    window.nestLayers = function () {
      window.closedLayers = []
      for (const layer of ['outer', 'middle', 'inner']) {
        nav.openLayer(nav.newLayer(), () => window.closedLayers.push(layer))
      }
    }
    window.typingSamples = []
    let last = ''
    function measure(id, phase, actual, base) {
      const value = document.getElementById('msg')?.value
      if (!window.measureTyping || value === last) return
      last = value
      window.typingSamples.push({actual, base})
    }
    const qa = {id:'test', title:'Test Q&A', state:'open',
      questions:[{id:'test-q', n:1, text:'Which option?', thread:[]}]}
    function InputFixture() {
      const [open, showQa] = useState(false)
      return <>
        <button id="open-qa" onClick={() => showQa(true)}>Open Q&A</button>
        <Chat />
        {open ? <QAPage qa={qa} onClose={() => showQa(false)} /> : null}
      </>
    }
    root.render(inputCheck ? <InputFixture /> :
      <React.Profiler id="chat" onRender={measure}><Chat /></React.Profiler>)
  })
} else {
  root.render(location.search ? <BackFixture /> : <Fixture />)
}
`)
  await writeFile(join(fixture, 'features.jsx'), await readFile(new URL('./web_features_fixture.jsx', import.meta.url)))
  const bigFile = join(profile, 'big.bin')
  const bigSize = 200 * 1024 * 1024
  await writeFile(bigFile, '')
  await truncate(bigFile, bigSize)
  const uploads = []
  const uploadFixture = {
    name: 'large-upload-fixture',
    configureServer(vite) {
      vite.middlewares.use((req, res, next) => {
        if (req.method !== 'PUT' || req.url !== '/api/agents/fixture/inbox/big.bin') return next()
        let bytes = 0
        req.on('data', chunk => { bytes += chunk.length })
        req.on('end', () => {
          uploads.push(bytes)
          setTimeout(() => {
            res.setHeader('Content-Type', 'application/json')
            res.end(JSON.stringify({ ok: true, path: '/fixture/inbox/big.bin', bytes }))
          }, 300)
        })
      })
    },
  }
  server = await createServer({ root, plugins: [uploadFixture],
    server: { host: '127.0.0.1', port: 0, hmr: { overlay: false } }, logLevel: 'error' })
  await server.listen()
  chrome = spawn(process.argv[2], ['--headless=new', '--no-sandbox', '--disable-gpu', '--password-store=basic',
    '--remote-debugging-port=0', `--user-data-dir=${profile}`, 'about:blank'], { stdio: 'ignore' })
  let port
  for (let i = 0; i < 100 && !port; i++) {
    try { port = (await readFile(join(profile, 'DevToolsActivePort'), 'utf8')).split('\n')[0] } catch { await sleep(50) }
  }
  const targets = await (await fetch(`http://127.0.0.1:${port}/json`)).json()
  ws = new WebSocket(targets.find(t => t.type === 'page').webSocketDebuggerUrl)
  await new Promise(resolve => ws.addEventListener('open', resolve))
  let sequence = 0
  const pending = new Map()
  ws.addEventListener('message', event => {
    const message = JSON.parse(event.data)
    if (pending.has(message.id)) { pending.get(message.id)(message); pending.delete(message.id) }
  })
  const send = (method, params = {}) => new Promise(resolve => {
    const id = ++sequence; pending.set(id, resolve); ws.send(JSON.stringify({id, method, params}))
  })
  const evaluate = async expression => {
    const response = await send('Runtime.evaluate', {expression, awaitPromise:true, returnByValue:true})
    assert.ok(!response.error && !response.result.exceptionDetails, JSON.stringify(response))
    return response.result.result.value
  }
  const url = `http://127.0.0.1:${server.httpServer.address().port}/${fixture.split('/').pop()}/index.html`
  for (const width of [400, 1000]) {
    await send('Emulation.setDeviceMetricsOverride', {width, height:900, deviceScaleFactor:1, mobile:width===400})
    await send('Page.navigate', {url})
    for (let i = 0; i < 100; i++) {
      if (await evaluate('!!document.querySelector(".turn")')) break
      await sleep(50)
    }
    await sleep(700)
    for (const y of [0, 280]) {
      const result = await evaluate(`(async () => {
        const pause=ms=>new Promise(r=>setTimeout(r,ms));
        const el=document.querySelector('.chat-scroll');const own=getComputedStyle(el).overflowY==='auto';
        const move=y=>own ? el.scrollTop=y : window.scrollTo(0,y);
        const start=window.requests;
        move(${y});document.body.dispatchEvent(new WheelEvent('wheel',{deltaY:-100,bubbles:true}));await pause(60);
        const requested=window.requests-start;
        // The hand keeps moving while the request is outstanding.
        move(${y ? 180 : 0});await pause(60);
        const top=own?el.getBoundingClientRect().top:0;
        const node=Array.from(el.querySelectorAll('.turn')).find(n=>n.getBoundingClientRect().bottom>top+1);
        const before=node.getBoundingClientRect().top;
        window.releaseOlder();await pause(150);
        return {requested,connected:node.isConnected,shift:node.getBoundingClientRect().top-before,
          text:node.textContent};
      })()`)
      assert.equal(result.requested, 1, JSON.stringify({width,y,result}))
      assert.equal(result.connected, true, JSON.stringify({width,y,result}))
      assert.ok(Math.abs(result.shift) <= 1, JSON.stringify({width,y,result}))
    }
  }
  console.log('Phone and desktop: date/recap skipped, message survives prepend, drift <= 1 px, prefetch at 280 px.')
  await send('Emulation.setDeviceMetricsOverride', {width:400, height:900, deviceScaleFactor:1, mobile:true})
  await send('Page.navigate', {url: url + '?back'})
  for (let i = 0; i < 100; i++) {
    if (await evaluate('!!document.querySelector("#fleet button")')) break
    await sleep(50)
  }
  const back = await evaluate(`(async () => {
    const pause=ms=>new Promise(r=>setTimeout(r,ms));
    scrollTo(0,300);await pause(100);const before=scrollY;
    document.querySelector('#fleet button').click();await pause(800);
    scrollTo(0,scrollY-100);await pause(700);scrollTo(0,document.documentElement.scrollHeight);await pause(100);
    const chat=scrollY;history.back();await pause(200);
    return {before,chat,after:scrollY,fleet:!!document.querySelector('#fleet'),delivered:window.pinDelivered};
  })()`)
  assert.equal(back.before, 300, JSON.stringify(back))
  assert.ok(back.chat > 300 && back.fleet && back.delivered, JSON.stringify(back))
  assert.equal(back.after, back.before, JSON.stringify(back))
  console.log('Phone Back: Fleet stays at 300 px even when the detached chat observer fires.')
  await send('Emulation.setDeviceMetricsOverride', {width:1000, height:900, deviceScaleFactor:1, mobile:false})
  await send('Page.navigate', {url: url + '?typing'})
  for (let i = 0; i < 100; i++) {
    if (await evaluate('document.querySelectorAll(".turn").length === 1200')) break
    await sleep(50)
  }
  assert.equal(await evaluate('document.querySelectorAll(".turn").length'), 1200)
  await sleep(700)
  await evaluate('document.querySelector("#msg").focus(); window.measureTyping = true')
  for (const ch of 'abcdefghij') await send('Input.insertText', {text: ch})
  const typing = await evaluate(`({ value: document.querySelector('#msg').value, samples: window.typingSamples })`)
  assert.equal(typing.value, 'abcdefghij')
  assert.equal(typing.samples.length, 10, JSON.stringify(typing))
  const actual = typing.samples.reduce((sum, sample) => sum + sample.actual, 0)
  const full = typing.samples.reduce((sum, sample) => sum + sample.base, 0)
  // Hard timing limits vary with the machine. Compare the typing work to a full chat render.
  assert.ok(actual < full / 4, JSON.stringify(typing))
  console.log('1,200 chat rows, 10 keystrokes. React spent ' + actual.toFixed(1) +
    ' ms rendering, versus ' + full.toFixed(1) + ' ms for 10 full chat renders.')
  await send('Emulation.setDeviceMetricsOverride', {width:390, height:844, deviceScaleFactor:1, mobile:true})
  await send('Emulation.setTouchEmulationEnabled', {enabled:true})
  await send('Page.navigate', {url: url + '?input'})
  for (let i = 0; i < 100; i++) {
    if (await evaluate('document.querySelectorAll(".turn").length === 40')) break
    await sleep(50)
  }
  assert.equal(await evaluate('document.querySelectorAll(".turn").length'), 40)
  await evaluate('document.querySelector("#msg").focus(); window.resizeKeyboard(530)')
  await send('Input.insertText', {text:'hello'})
  const tap = await evaluate(`(() => {
    const button = document.querySelector('.ch-send');
    const r = button.getBoundingClientRect();
    const x = r.left + r.width / 2, y = r.top + r.height / 2;
    return {x, y, bottom:r.bottom, reachable:document.elementFromPoint(x, y)?.closest('.ch-send') === button};
  })()`)
  assert.ok(tap.bottom <= 530 && tap.reachable, JSON.stringify(tap))
  await send('Input.dispatchTouchEvent', {type:'touchStart', touchPoints:[{x:tap.x, y:tap.y}]})
  await send('Input.dispatchTouchEvent', {type:'touchEnd', touchPoints:[]})
  await sleep(80)
  assert.equal(await evaluate('window.sendCount'), 1)
  assert.equal(await evaluate('document.activeElement.id'), 'msg')
  await evaluate('window.finishSend(); window.resizeKeyboard(innerHeight)')
  await sleep(100)
  assert.equal(await evaluate('document.activeElement.id'), 'msg')

  const escape = flag => evaluate(`window.dispatchEvent(new KeyboardEvent('keydown', {key:'Escape', repeat:${flag}, bubbles:true, cancelable:true}))`)
  await evaluate('document.querySelector("#tab-more").click()')
  await sleep(80)
  assert.equal(await evaluate('!!document.querySelector(".ch-more-menu")'), true)
  await escape(true)
  assert.equal(await evaluate('!!document.querySelector(".ch-more-menu")'), true)
  await escape(false)
  await sleep(120)
  assert.equal(await evaluate('!!document.querySelector(".ch-more-menu")'), false)
  assert.equal(await evaluate('document.activeElement.id'), 'tab-more')

  await evaluate('document.querySelector("#open-qa").focus(); document.querySelector("#open-qa").click()')
  await sleep(100)
  const qa = await evaluate(`(() => {
    const mic = document.querySelector('.qa-mic');
    const r = mic.getBoundingClientRect();
    const hit = document.elementFromPoint(r.left - 4, r.top - 5);
    return {focus:document.activeElement.getAttribute('aria-label'), mic:hit?.closest('.qa-mic') === mic};
  })()`)
  assert.deepEqual(qa, {focus:'Close', mic:true})
  await send('Input.dispatchKeyEvent', {type:'keyDown', key:'Tab', modifiers:8})
  assert.equal(await evaluate('document.activeElement.classList.contains("qa-mic")'), true)
  await evaluate('history.back()')
  await sleep(160)
  assert.equal(await evaluate('!!document.querySelector(".qa-page")'), false)
  assert.equal(await evaluate('document.activeElement.id'), 'open-qa')
  await evaluate('document.querySelector(".ch-plus-wrap button").click()')
  await sleep(100)
  await evaluate('document.querySelector("#open-qa").click()')
  await sleep(100)
  await escape(false)
  await sleep(120)
  assert.deepEqual(await evaluate('[!!document.querySelector(".qa-page"), !!document.querySelector(".ch-plus-menu")]'), [false, true])
  await escape(false)
  await sleep(120)
  assert.equal(await evaluate('!!document.querySelector(".ch-plus-menu")'), false)

  await evaluate('window.nestLayers(); history.back()')
  await sleep(120)
  assert.deepEqual(await evaluate('window.closedLayers'), ['inner'])
  await evaluate('history.back()')
  await sleep(120)
  assert.deepEqual(await evaluate('window.closedLayers'), ['inner', 'middle'])
  await evaluate('history.back()')
  await sleep(120)
  assert.deepEqual(await evaluate('window.closedLayers'), ['inner', 'middle', 'outer'])
  console.log('390 px: Send reached above the keyboard and kept focus. Escape closed More. Q&A kept focus and Back restored it.')

  async function until(expression) {
    for (let i = 0; i < 120; i++) {
      if (await evaluate(expression)) return
      await sleep(50)
    }
    assert.fail('Timed out: ' + expression)
  }
  const layoutSwitch = 'input[aria-labelledby="cf-task-card-split"]'
  const dotsSwitch = 'input[aria-labelledby="cf-thread-dots"]'
  const click = selector => evaluate('document.querySelector(' + JSON.stringify(selector) + ').click()')
  const selected = selector => 'document.querySelector(' + JSON.stringify(selector) + ')'
  const threadRow = width => width < 720 ? '.th-sheet .th-row:not(.th-general)' : '.th-col .th-row:not(.th-general)'
  async function openThreadList(width) {
    if (width < 720) {
      await until('!!document.querySelector(".th-fold-line")')
      await click('.th-fold-line')
    }
    await until('!!' + selected(threadRow(width)))
  }

  await click('[aria-label="Dictate"]')
  await until('!!window.finishDictateSession && !!document.querySelector("[aria-label=Send]:not(:disabled)")')
  await click('[aria-label="Stop and edit"]')
  await evaluate('window.finishDictateSession()')
  await until('document.querySelector("#msg")?.value === "words for the draft"')
  assert.equal(await evaluate('window.sendCount'), 1, 'Stop and edit must leave the words in the draft')
  await evaluate('document.querySelector("#msg").select()')
  await send('Input.dispatchKeyEvent', {type:'keyDown', key:'Backspace', windowsVirtualKeyCode:8})
  await send('Input.dispatchKeyEvent', {type:'keyUp', key:'Backspace', windowsVirtualKeyCode:8})
  await until('document.querySelector("#msg")?.value === ""')

  for (const width of [390, 1280]) {
    await evaluate('localStorage.removeItem("cc-task-card-split")')
    await send('Emulation.setDeviceMetricsOverride', {width, height:900, deviceScaleFactor:1, mobile:width < 720})
    await send('Emulation.setTouchEmulationEnabled', {enabled:width < 720})
    await send('Page.navigate', {url: url + '?features&screen=config'})
    await until('!!' + selected(layoutSwitch))
    assert.equal(await evaluate(selected(layoutSwitch) + '.checked'), true)
    await click(layoutSwitch)
    assert.equal(await evaluate('localStorage.getItem("cc-task-card-split")'), '0')
    await evaluate('window.goTest("insights")')
    await until('document.querySelectorAll(".yl-words").length === 45')
    assert.equal(await evaluate('document.querySelector("main").classList.contains("task-card-split")'), false)
    await evaluate('window.goTest("config")')
    await until('!!' + selected(layoutSwitch))
    assert.equal(await evaluate(selected(layoutSwitch) + '.checked'), false)
    await click(layoutSwitch)

    await until('!!document.querySelector(".cf-focus-settings")')
    await click('.cf-focus-settings summary')
    await until('!document.querySelector(".cf-focus-apps input").disabled')
    if (width < 720) await until('document.querySelector(".cf-focus-apps").textContent.includes("Reader")')
    await evaluate('Array.from(document.querySelectorAll(".cf-focus-apps label")).find(el => el.textContent.includes("YouTube")).querySelector("input").click()')
    await until('window.focusBodies.length === 1 && !document.querySelector(".cf-focus-apps input").disabled')
    assert.deepEqual(await evaluate('window.focusBodies[0].apps'), ['com.instagram.android', 'com.google.android.youtube'])
    assert.match(await evaluate('document.querySelector(".cf-focus-settings").textContent'), /after five minutes in a row/)
    await until('!' + selected(dotsSwitch) + '.disabled')
    assert.equal(await evaluate(selected(dotsSwitch) + '.checked'), false)
    await click(dotsSwitch)
    await until(selected(dotsSwitch) + '.checked')
    await evaluate('window.goTest("insights")')
    await until('document.querySelectorAll(".yl-words").length === 45')
    await evaluate('window.targetRow = document.querySelectorAll(".yl-words")[25]; window.targetRow.scrollIntoView({block:"center"})')
    const beforeY = await evaluate('window.targetRow.getBoundingClientRect().top')
    await evaluate('window.targetRow.click()')
    await until('!!document.querySelector(".bd-pg")')
    const card = await evaluate(`({
      left: document.querySelector('.bd-pg').getBoundingClientRect().left,
      row: window.targetRow.getBoundingClientRect().top,
      side: !!document.querySelector('.bd-pg-side')
    })`)
    if (width >= 900) {
      assert.ok(card.left > 380 && card.left < 430 && card.side, JSON.stringify(card))
      assert.ok(Math.abs(card.row - beforeY) <= 2, JSON.stringify({width, card, beforeY}))
    } else {
      assert.equal(card.left, 0)
      assert.equal(card.side, false)
    }
    await click('.bd-pg .toolview-x')
    await until('!document.querySelector(".bd-pg")')
    await sleep(80)
    const closedY = await evaluate('window.targetRow.getBoundingClientRect().top')
    assert.ok(Math.abs(closedY - beforeY) <= 2, JSON.stringify({width, card, beforeY, closedY}))

    await evaluate('window.goTest("chat")')
    await openThreadList(width)
    await until('!!' + selected(threadRow(width) + ' .th-new-reply'))
    await click(threadRow(width))
    await until('typeof window.finishThread === "function"')
    assert.deepEqual(await evaluate('window.readBodies'), [])
    await evaluate('window.finishThread()')
    await until('window.readBodies.length === 1')
    assert.equal(await evaluate('window.readBodies[0].read'), 't000001')
    await click('.th-back')
    await openThreadList(width)
    assert.equal(await evaluate('!!' + selected(threadRow(width) + ' .th-new-reply')), false)
    await evaluate('window.goTest("config")')
    await until('!!' + selected(dotsSwitch))
    await until('!' + selected(dotsSwitch) + '.disabled')
    assert.equal(await evaluate(selected(dotsSwitch) + '.checked'), true)
    await click(dotsSwitch)
    await until('!' + selected(dotsSwitch) + '.checked')
    await evaluate('window.holdDraftRead = true; window.goTest("chat")')
    await until('!!document.querySelector("#msg")')
    assert.equal(await evaluate('!!document.querySelector(".th-new-reply")'), false)

    await evaluate(`(() => {
      window.gaps = [];
      let prev = performance.now();
      function sample(time) {
        window.gaps.push(time - prev); prev = time;
        if (!window.stopSampling) requestAnimationFrame(sample);
      }
      requestAnimationFrame(sample);
    })()`)
    const dom = await send('DOM.getDocument')
    const input = await send('DOM.querySelector', {nodeId:dom.result.root.nodeId, selector:'.ch-card input[type=file][accept="*/*"]'})
    assert.ok(input.result.nodeId)
    const selection = await send('DOM.setFileInputFiles', { nodeId:input.result.nodeId, files:[bigFile] })
    assert.equal(selection.error, undefined, JSON.stringify(selection))
    await until('!!document.querySelector(".ch-attach .ch-name")')
    await until('typeof window.finishDraft === "function"')
    await evaluate('window.finishDraft()')
    await sleep(80)
    assert.equal(await evaluate('document.querySelector(".ch-attach .ch-name")?.textContent'), 'big.bin')
    await click('.ch-send')
    await until('window.requestLog.some(x => x.file)')
    await evaluate('document.querySelector("#msg").focus()')
    await send('Input.insertText', {text:'typed while uploading'})
    assert.equal(await evaluate('document.querySelector("#msg").value'), 'typed while uploading')
    await until('window.requestLog.some(x => x.message)')
    await until('!document.querySelector(".ch-attach")')
    await evaluate('window.stopSampling = true')
    assert.equal(uploads.at(-1), bigSize)
    assert.deepEqual(await evaluate('window.requestLog'), [{file:bigSize}, {message:'[Attached: /fixture/inbox/big.bin]'}])
    const gap = await evaluate('Math.max(...window.gaps)')
    assert.ok(gap < 500, JSON.stringify({width, gap}))
    console.log(width + ' px: task switch and scroll, Focus settings, reply dots, 200 MB attachment. Worst frame gap ' + gap.toFixed(0) + ' ms.')
    await evaluate('localStorage.removeItem("cc.draft.fixture")')
  }
  assert.deepEqual(uploads, [bigSize, bigSize])

} finally {
  if (ws) ws.close()
  if (chrome && chrome.exitCode === null && chrome.signalCode === null) {
    const exited = new Promise(resolve => chrome.once('exit', resolve))
    chrome.kill()
    await exited
  }
  if (server) await server.close()
  await rm(fixture, {recursive:true,force:true})
  await rm(profile, {recursive:true,force:true,maxRetries:5,retryDelay:50})
}
