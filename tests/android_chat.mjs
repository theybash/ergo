// One Android WebView check. Stream frames are synthetic; history and navigation are live.
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { mkdir, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
const adb = process.env.ADB || 'adb'
const serial = process.env.ANDROID_SERIAL || 'emulator-5554'
assert.ok(serial.startsWith('emulator-'), 'This test is only for an emulator')
const pkg = process.env.ERGO_ANDROID_PACKAGE
const expectedBase = process.env.ERGO_ANDROID_BASE
assert.ok(pkg && pkg !== 'dev.ergo.app', 'Set an explicit staging package, never the production package')
assert.ok(expectedBase && expectedBase !== process.env.ERGO_PRODUCTION_ORIGIN, 'Set an explicit staging origin, never production')
const out = process.argv[2] || '/tmp/ergo-android-chat-check'
await mkdir(out, {recursive:true})
const shell = (...args) => execFileSync(adb, ['-s', serial, ...args], {encoding:'utf8', timeout:15000})
const sleep = ms => new Promise(r => setTimeout(r, ms))
async function until(fn, label, ms=20000) {
  const end=Date.now()+ms
  while(Date.now()<end) { if(await fn()) return; await sleep(150) }
  throw new Error('Timed out: '+label)
}
shell('shell','am','force-stop',pkg)
const launcher = shell('shell','cmd','package','resolve-activity','--brief','-a','android.intent.action.MAIN',
  '-c','android.intent.category.LAUNCHER','-p',pkg).trim().split('\n').at(-1)
assert.ok(launcher.startsWith(pkg+'/'), 'The stage app must have a launcher activity')
shell('shell','am','start','-a','android.intent.action.MAIN','-c','android.intent.category.LAUNCHER','-n',launcher)
await until(()=>{try{return shell('shell','pidof',pkg).trim()}catch{return false}},'app process')
const pid=shell('shell','pidof',pkg).trim()
assert.match(pid,/^\d+$/)
shell('forward','tcp:9230','localabstract:webview_devtools_remote_'+pid)
const pages=async()=>await(await fetch('http://127.0.0.1:9230/json/list')).json()
await until(async()=>{try{return (await pages()).some(p=>p.url.startsWith(expectedBase))}catch{return false}},'WebView debug socket')
const page=(await pages()).find(p=>!p.url.includes('embed=1') && p.url.startsWith(expectedBase))
assert.ok(page,'Open the staging app first; its WebView must allow debugging')
const base=new URL(page.url).origin
assert.equal(base,expectedBase)
const clients=[]
async function attach(page) {
 const ws=new WebSocket(page.webSocketDebuggerUrl); await new Promise(r=>ws.addEventListener('open',r))
 let id=0;const pending=new Map()
 ws.addEventListener('message',e=>{const x=JSON.parse(e.data);if(x.id){pending.get(x.id)?.(x);pending.delete(x.id)}})
 const send=(method,params={})=>new Promise((resolve,reject)=>{const n=++id;const t=setTimeout(()=>{pending.delete(n);reject(new Error(method+' timed out'))},15000);pending.set(n,x=>{clearTimeout(t);if(x.error)reject(new Error(JSON.stringify(x.error)));else resolve(x.result)});ws.send(JSON.stringify({id:n,method,params}))})
 const read=async expression=>{const r=await send('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true});assert.ok(!r.exceptionDetails,JSON.stringify(r.exceptionDetails));return r.result.value}
 const client={send,read,close:()=>ws.close(),id:page.id};clients.push(client);return client
}
const main=await attach(page)
const result={device:serial,package:pkg,base,stream:'synthetic frames, no model or message send',checks:{}}
const shot=async name=>{const bytes=execFileSync(adb,['-s',serial,'exec-out','screencap','-p'],{timeout:15000});await writeFile(join(out,'proactive-wave10-'+name+'.png'),bytes)}
const hook=`(()=>{
 const original=window.fetch;window.__older=[];window.__gate=false;
 window.fetch=async function(input,...args){const u=new URL(typeof input==='string'?input:input.url,location.href);if(window.__gate&&u.pathname.endsWith('/messages')&&Number(u.searchParams.get('n'))>30){await new Promise(r=>window.__older.push(r))}return original.call(this,input,...args)};
 const Native=window.WebSocket;window.__sockets=[];window.WebSocket=class extends Native{constructor(...args){super(...args);window.__sockets.push(this)}};
 window.__emit=frame=>window.__sockets.filter(s=>s.url.includes('/ws/agent/creator')).forEach(s=>s.dispatchEvent(new MessageEvent('message',{data:JSON.stringify(frame)})));
})()`
 const tap=async(c,selector)=>{
  const box=await c.read(`(()=>{const r=document.querySelector(${JSON.stringify(selector)}).getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2,dpr:devicePixelRatio}})()`)
  const p=(await pages()).find(p=>p.id===c.id);const d=JSON.parse(p.description)
  shell('shell','input','tap',String(Math.round(d.screenX+box.x*box.dpr)),String(Math.round(d.screenY+box.y*box.dpr)))
 }

try {
 await main.send('Page.enable');await main.send('Page.addScriptToEvaluateOnNewDocument',{source:hook})
 await main.send('Page.navigate',{url:base+'/?screen=fleet'})
 await until(()=>main.read("!!document.querySelector('#fleet-grid article')"),'fleet')
 await main.read('window.scrollTo(0,300)');await sleep(350)
 const before=await main.read('scrollY')
 await main.read("(()=>{const card=[...document.querySelectorAll('article[role=link]')].find(e=>['Nova','Ada','Scout','Research'].includes(e.querySelector('h3')?.textContent)&&e.getBoundingClientRect().top>80&&e.getBoundingClientRect().bottom<innerHeight-100);if(!card)throw Error('No visible personal card at Fleet 300');card.dataset.androidCheck='open'})()")
 await tap(main,'[data-android-check=open]')
 await until(()=>main.read("!!document.querySelector('#msg')&&document.querySelectorAll('.log>*').length>3"),'chat history')
 await sleep(500)
 shell('shell','input','keyevent','4')
 await until(()=>main.read("!!document.querySelector('#fleet-grid')"),'native Back to Fleet')
 await sleep(500)
 const after=await main.read('scrollY');assert.ok(Math.abs(before-after)<=2,`Fleet ${before} -> ${after}`)
 result.checks.back={before,after}
 await main.read("[...document.querySelectorAll('article[role=link]')].find(e=>e.querySelector('h3')?.textContent==='Nova').click()")
 await until(()=>main.read("!!document.querySelector('#msg')&&document.querySelectorAll('.log>*').length>3"),'chat return')
 await sleep(700)
 // A real tap must open Android's keyboard and leave the composer visible.
 await tap(main,'#msg')
 await until(()=>/mInputShown=true/.test(shell('shell','dumpsys','input_method')),'keyboard shown')
 await sleep(700)
 const keyboard=await main.read("({bottom:document.querySelector('#msg').getBoundingClientRect().bottom,viewport:visualViewport.height+visualViewport.offsetTop,focused:document.activeElement.id})")
 assert.equal(keyboard.focused,'msg');assert.ok(keyboard.bottom<=keyboard.viewport+3,JSON.stringify(keyboard))
 result.checks.keyboard=keyboard;await shot('keyboard')
 shell('shell','input','keyevent','4');await sleep(500)
 // Keep the exact visible node while the real older page is delayed, then released.
 await main.read("window.__gate=true;document.querySelector('.chat-scroll').dispatchEvent(new WheelEvent('wheel',{deltaY:-1,bubbles:true}));window.scrollTo(0,100)")
 await until(()=>main.read('window.__older.length>0'),'older request')
 const anchored=await main.read("(()=>{window.__anchor=[...document.querySelector('.log').children].find(n=>n.matches('.turn')&&n.getBoundingClientRect().bottom>1);return {top:__anchor.getBoundingClientRect().top,count:document.querySelector('.log').children.length}})()")
 await shot('older-before')
 await main.read('window.__gate=false;window.__older.splice(0).forEach(r=>r())')
 await until(()=>main.read(`document.querySelector('.log').children.length>${anchored.count}`),'older rows drawn')
 await sleep(800)
 const restored=await main.read('({connected:__anchor.isConnected,top:__anchor.getBoundingClientRect().top})')
 assert.ok(restored.connected&&Math.abs(restored.top-anchored.top)<=3,JSON.stringify({anchored,restored}))
 result.checks.older={before:anchored.top,after:restored.top};await shot('older-after')
 // Streaming while reading history must not pull that same node away.
 await main.read("__emit({t:'mode',mode:'chat'});__emit({t:'state',state:'thinking'});__emit({t:'live',phase:'start'})")
 for(let n=1;n<=8;n++){await main.read(`__emit({t:'live',phase:'delta',text:${JSON.stringify('Synthetic Android scroll check.\n'.repeat(n))}})`);await sleep(90)}
 const streamed=await main.read('__anchor.getBoundingClientRect().top')
 assert.ok(Math.abs(streamed-restored.top)<=3,`stream shifted ${restored.top} -> ${streamed}`)
 result.checks.streaming={before:restored.top,after:streamed}
 await main.read("__emit({t:'state',state:'idle'});__emit({t:'mode',mode:'off'})")
 // Two actual native float faces share one WebView and switch between personal agents.
 shell('shell','appops','set',pkg,'SYSTEM_ALERT_WINDOW','allow')
 for(const [agent,name] of [['creator','Nova'],['personal-assistant','Ada']]){
  const got=await main.read(`window.Capacitor.nativePromise('CCNative','float',{agent:${JSON.stringify(agent)},name:${JSON.stringify(name)}})`);assert.ok(got.ok,JSON.stringify(got))
 }
 await until(async()=> (await pages()).some(p=>p.url.includes('embed=1')),'float WebView')
 const windows=()=>shell('shell','dumpsys','window','windows')
 function frame(title){const all=windows();const blocks=all.split(/\n  Window #/);const block=blocks.find(b=>b.includes(title));assert.ok(block,'Window '+title);const m=block.match(/mFrame=\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]/)||block.match(/frame=\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]/);assert.ok(m,'Bounds for '+title);return m.slice(1).map(Number)}
 const bubble=frame('ergo float bubble');shell('shell','input','tap',String(Math.round((bubble[0]+bubble[2])/2)),String(Math.round((bubble[1]+bubble[3])/2)))
 await sleep(500)
 const floating=await attach((await pages()).find(p=>p.url.includes('embed=1')))
 await until(()=>floating.read("!!document.querySelector('#msg')"),'float chat')
 assert.ok(await floating.read("!!document.querySelector('.ch-grip')"),'composer grip missing')
 const first=await floating.read('location.hash')
 const panel=frame('ergo float chat');const dpr=await floating.read('devicePixelRatio')
 // Portrait row: first face centre at 37 dp, second at 93 dp; row follows the 24 dp grip.
 shell('shell','input','tap',String(Math.round(panel[0]+(first.includes('creator')?37:93)*dpr)),String(Math.round(panel[1]+(24+29)*dpr)))
 await until(()=>floating.read(`location.hash!==${JSON.stringify(first)}`),'native float face switch')
 const second=await floating.read('location.hash')
 result.checks.float={first,second,grip:true}
 await until(()=>floating.read("!!document.querySelector('#msg')&&document.querySelectorAll('.log>*').length>1"),'switched float history')
 const draft=await floating.read("document.querySelector('#msg').value")
 const oldMax=await floating.read("localStorage.getItem('cc-input-max')")
 const setDraft=async text=>floating.read(`(()=>{const el=document.querySelector('#msg');Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(el,${JSON.stringify(text)});el.dispatchEvent(new Event('input',{bubbles:true}));el.blur();window.ErgoFloat.postMessage('hide')})()`)
 try {
  await setDraft(Array.from({length:35},(_,i)=>'Android test draft line '+i).join('\n'));await sleep(350)
  async function swipe(selector,dy){const b=await floating.read(`(()=>{const r=document.querySelector(${JSON.stringify(selector)}).getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2,dpr:devicePixelRatio}})()`);const p=(await pages()).find(p=>p.id===floating.id);const d=JSON.parse(p.description);const x=Math.round(d.screenX+b.x*b.dpr),y=Math.round(d.screenY+b.y*b.dpr);shell('shell','input','swipe',String(x),String(y),String(x),String(y+dy*b.dpr),'400')}
  await swipe('.ch-grip',35);await sleep(350)
  const max=await floating.read("localStorage.getItem('cc-input-max')")
  assert.notEqual(max,oldMax,'grip must change the saved composer height')
  await floating.read("document.querySelector('#msg').scrollTop=0;document.querySelector('#msg').blur();window.ErgoFloat.postMessage('hide')");await sleep(250)
  await until(()=>!/mInputShown=true/.test(shell('shell','dumpsys','input_method')),'keyboard hidden before scroll',5000)
  await floating.read("window.__gesture=[];['pointerdown','pointerup','pointercancel','focusin','focusout','click'].forEach(t=>document.addEventListener(t,e=>__gesture.push({event:t,readOnly:e.target.readOnly,active:document.activeElement.id,scroll:e.target.scrollTop}),true))")
  await swipe('#msg',-25);await sleep(350)
  const scrolled=await floating.read("document.querySelector('#msg').scrollTop")
  assert.ok(scrolled>0,'long float draft must scroll')
  assert.ok(!/mInputShown=true/.test(shell('shell','dumpsys','input_method')),'scroll must not open keyboard: '+JSON.stringify(await floating.read('window.__gesture')))
  result.checks.float.gripMax=max;result.checks.float.draftScroll=scrolled
  await tap(floating,'#msg');await until(()=>/mInputShown=true/.test(shell('shell','dumpsys','input_method')),'float keyboard')
  result.checks.float.tapOpenedKeyboard=true;await shot('float')
 } finally {
  await setDraft(draft)
  await floating.read(oldMax===null?"localStorage.removeItem('cc-input-max')":`localStorage.setItem('cc-input-max',${JSON.stringify(oldMax)})`)
 }

 await writeFile(join(out,'ergo-android-chat.json'),JSON.stringify(result,null,2)+'\n')
 console.log(JSON.stringify(result))
} finally {for(const c of clients)c.close()}
